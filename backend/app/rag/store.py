"""ChromaDB wrapper. Chroma is used purely as local vector storage: embeddings are computed
by our own Embedder and passed in, so the collection has no embedding function attached and
Chroma never downloads anything.

With a Chroma server (CHROMA_HOST, as in Docker Compose) the store connects on first use, not
when it is created, and a failed connection or transfer raises VectorStoreUnavailableError. The
next use after RECONNECT_AFTER_SECONDS connects again, so the knowledge base recovers by itself
when the server is back, and requests that do not need it never wait for it."""

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import chromadb
import httpx
import numpy as np
from chromadb.api import ClientAPI
from chromadb.config import Settings as ChromaSettings

from app.core.config import get_settings
from app.rag.chunking import Chunk
from app.rag.embeddings import Embedder, get_embedder
from app.rag.lexical import LexicalIndex

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    doc_id: int
    title: str
    source: str
    section: str
    text: str
    score: float  # cosine similarity, 1.0 = identical (the only score the evidence gate uses)
    bm25: float | None = None  # lexical score, set only by the bm25 and hybrid modes
    rrf: float | None = None  # reciprocal-rank-fusion score, set only by the hybrid mode


def chroma_settings() -> ChromaSettings:
    return ChromaSettings(anonymized_telemetry=False, allow_reset=True)


SHORT_CACHE_MAX = 1024
# After a failed connection, calls fail at once for this long instead of each waiting for the
# server; the first call after it tries again.
RECONNECT_AFTER_SECONDS = 10.0


class VectorStoreUnavailableError(RuntimeError):
    """The Chroma server cannot be reached. Raised instead of returning no chunks, so an outage
    is never mistaken for "no matching documents"."""


def _unreachable(exc: BaseException) -> bool:
    """True when exc, or an error it was raised from, is a failed HTTP connection or transfer.
    (chromadb.HttpClient reports a refused connection as a ValueError raised from it.)"""
    seen: BaseException | None = exc
    for _ in range(8):
        if seen is None:
            return False
        if isinstance(seen, httpx.TransportError):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


class KnowledgeStore:
    def __init__(
        self,
        client: ClientAPI | None,
        embedder: Embedder,
        collection_name: str,
        *,
        connect: Callable[[], ClientAPI] | None = None,
    ) -> None:
        """Pass `client` to open the collection now (embedded Chroma, tests), or `connect` to
        create the client on first use (a Chroma server)."""
        if client is None and connect is None:
            raise ValueError("KnowledgeStore needs a client or a connect function")
        self.embedder = embedder
        self._client = client
        self._connect = connect
        self._name = collection_name
        self._connect_lock = threading.Lock()
        self._failed_at: float | None = None
        self._handle: Any = self._open() if client is not None else None
        # The BM25 index is rebuilt from the collection whenever this counter moves.
        self._generation = 0
        self._lexical: LexicalIndex | None = None
        self._lexical_lock = threading.Lock()
        self._generation_lock = threading.Lock()
        # Embeddings of short texts that recur across requests (section headings).
        self._short_vectors: dict[str, list[float]] = {}
        self._short_lock = threading.Lock()

    def _changed(self) -> None:
        with self._generation_lock:
            self._generation += 1

    @contextmanager
    def _writing(self) -> Iterator[None]:
        """Mark the BM25 index stale before and after a write (also when the write fails), so a
        rebuild that ran during the write is never mistaken for an up-to-date one."""
        self._changed()
        try:
            yield
        finally:
            self._changed()

    def _ready_client(self) -> ClientAPI:
        if self._client is None and self._connect is not None:
            self._client = self._connect()
        if self._client is None:
            raise RuntimeError("KnowledgeStore has no client")
        return self._client

    def _open(self) -> Any:
        return self._ready_client().get_or_create_collection(
            name=self._name,
            embedding_function=None,
            metadata={"hnsw:space": "cosine"},
        )

    # ---------- connection ----------

    @property
    def _collection(self) -> Any:
        handle = self._handle
        return handle if handle is not None else self._reopen()

    def _reopen(self) -> Any:
        with self._connect_lock:
            if self._handle is not None:
                return self._handle
            failed_at = self._failed_at
            if failed_at is not None and time.monotonic() - failed_at < RECONNECT_AFTER_SECONDS:
                raise VectorStoreUnavailableError("Vector store unreachable")
            try:
                self._handle = self._open()
            except Exception as exc:
                if not _unreachable(exc):
                    raise
                self._failed_at = time.monotonic()
                logger.warning("Vector store unreachable (%s)", type(exc).__name__)
                raise VectorStoreUnavailableError("Vector store unreachable") from exc
            if failed_at is not None:
                logger.info("Vector store reachable again")
            self._failed_at = None
            return self._handle

    @contextmanager
    def _reachable(self) -> Iterator[None]:
        """Report a lost Chroma server as VectorStoreUnavailableError; the collection is opened
        again (by name) on a later call. Other errors pass through unchanged. The embedded
        store has no connection, so this never triggers there."""
        try:
            yield
        except VectorStoreUnavailableError:
            raise
        except Exception as exc:
            if not _unreachable(exc):
                raise
            with self._connect_lock:
                self._handle = None
                self._failed_at = time.monotonic()
            logger.warning("Vector store connection lost (%s)", type(exc).__name__)
            raise VectorStoreUnavailableError("Vector store unreachable") from exc

    def add_document_chunks(
        self, *, doc_id: int, source: str, title: str, category: str, chunks: list[Chunk]
    ) -> None:
        if not chunks:
            return
        texts = [c.text for c in chunks]
        embeddings = self.embedder.embed(texts)
        with self._writing(), self._reachable():
            self._collection.add(
                ids=[f"{doc_id}:{c.index}" for c in chunks],
                documents=texts,
                embeddings=embeddings,
                metadatas=[
                    {
                        "doc_id": doc_id,
                        "source": source,
                        "title": title,
                        "category": category,
                        "section": c.section,
                        "chunk_index": c.index,
                    }
                    for c in chunks
                ],
            )

    def delete_document(self, doc_id: int) -> None:
        with self._writing(), self._reachable():
            self._collection.delete(where={"doc_id": doc_id})

    def count(self) -> int:
        with self._reachable():
            return int(self._collection.count())

    def reset(self) -> None:
        with self._writing(), self._reachable():
            if self._handle is None:
                self._reopen()  # a Chroma server: connect first
            self._ready_client().delete_collection(self._name)
            self._handle = None
            self._handle = self._open()

    def embed_query(self, text: str) -> list[float]:
        return self.embedder.embed([text])[0]

    def embed_cached(self, text: str) -> list[float]:
        """embed_query for short texts that recur, such as section headings. Bounded: the cache
        is emptied when it reaches SHORT_CACHE_MAX entries (384 floats each)."""
        with self._short_lock:
            vector = self._short_vectors.get(text)
        if vector is None:
            vector = self.embed_query(text)
            with self._short_lock:
                if len(self._short_vectors) >= SHORT_CACHE_MAX:
                    self._short_vectors.clear()
                self._short_vectors[text] = vector
        return vector

    def query(
        self, text: str, k: int, *, embedding: list[float] | None = None
    ) -> list[RetrievedChunk]:
        if self.count() == 0:
            return []
        vector = embedding if embedding is not None else self.embed_query(text)
        with self._reachable():
            result = self._collection.query(
                query_embeddings=[vector],
                n_results=min(k, self.count()),
                include=["documents", "metadatas", "distances"],
            )
        chunks: list[RetrievedChunk] = []
        for chunk_id, doc, meta, dist in zip(
            result["ids"][0],
            result["documents"][0],
            result["metadatas"][0],
            result["distances"][0],
            strict=True,
        ):
            chunks.append(
                RetrievedChunk(
                    chunk_id=chunk_id,
                    doc_id=int(meta["doc_id"]),
                    title=str(meta["title"]),
                    source=str(meta["source"]),
                    section=str(meta.get("section", "")),
                    text=doc,
                    score=round(1.0 - float(dist), 4),
                )
            )
        return chunks

    # ---------- lexical (BM25) side ----------

    def lexical_index(self) -> LexicalIndex:
        """The current BM25 index, rebuilt first if the collection changed.

        A rebuild reads every chunk from Chroma, builds a new index and swaps it in with one
        assignment, so a query sees either the old or the new index, never a half-built one.
        If the rebuild fails the error propagates and the stale index is never returned.
        Changes made by another process (several workers sharing a Chroma server) are noticed
        through the chunk count only; results are re-read from Chroma, so a chunk deleted
        elsewhere is still never served (see docs/ARCHITECTURE.md, "Hybrid retrieval").
        """
        current = self._lexical
        if current is not None and current.generation == self._generation:
            if current.size == self.count():
                return current
        with self._lexical_lock:
            current = self._lexical
            generation = self._generation  # read before the snapshot: a later write rebuilds
            if current is not None and current.generation == generation:
                if current.size == self.count():
                    return current
            with self._reachable():
                data = self._collection.get(include=["documents"])
            index = LexicalIndex.build(
                list(data["ids"]), list(data["documents"] or []), generation=generation
            )
            self._lexical = index
            logger.info("Rebuilt the BM25 index: %d chunks", index.size)
            return index

    def lexical_search(self, text: str, n: int) -> list[tuple[str, float]]:
        return self.lexical_index().search(text, n)

    def get_chunks(self, ids: list[str], embedding: list[float]) -> dict[str, RetrievedChunk]:
        """Chunks by id with their cosine similarity to `embedding`; unknown ids are skipped."""
        if not ids:
            return {}
        with self._reachable():
            result = self._collection.get(
                ids=list(ids), include=["documents", "metadatas", "embeddings"]
            )
        query = np.asarray(embedding, dtype=float)
        query_norm = float(np.linalg.norm(query)) or 1.0
        found: dict[str, RetrievedChunk] = {}
        for chunk_id, doc, meta, vector in zip(
            result["ids"],
            result["documents"],
            result["metadatas"],
            result["embeddings"],
            strict=True,
        ):
            v = np.asarray(vector, dtype=float)
            cosine = float(v @ query) / ((float(np.linalg.norm(v)) or 1.0) * query_norm)
            found[chunk_id] = RetrievedChunk(
                chunk_id=chunk_id,
                doc_id=int(meta["doc_id"]),
                title=str(meta["title"]),
                source=str(meta["source"]),
                section=str(meta.get("section", "")),
                text=doc,
                score=round(cosine, 4),
            )
        return found


@lru_cache
def get_store() -> KnowledgeStore:
    s = get_settings()
    if s.chroma_host:
        host, port, ssl = s.chroma_host, s.chroma_port, s.chroma_ssl

        def connect() -> ClientAPI:
            return chromadb.HttpClient(host=host, port=port, ssl=ssl, settings=chroma_settings())

        return KnowledgeStore(None, get_embedder(), s.kb_collection, connect=connect)
    s.chroma_dir.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(s.chroma_dir), settings=chroma_settings())
    return KnowledgeStore(client, get_embedder(), s.kb_collection)
