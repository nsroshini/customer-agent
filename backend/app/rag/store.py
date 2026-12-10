"""ChromaDB wrapper. Chroma is used purely as local vector storage: embeddings are computed
by our own Embedder and passed in, so the collection has no embedding function attached and
Chroma never downloads anything."""

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import chromadb
from chromadb.api import ClientAPI
from chromadb.config import Settings as ChromaSettings

from app.core.config import get_settings
from app.rag.chunking import Chunk
from app.rag.embeddings import Embedder, get_embedder


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    doc_id: int
    title: str
    source: str
    section: str
    text: str
    score: float  # cosine similarity, 1.0 = identical


def chroma_settings() -> ChromaSettings:
    return ChromaSettings(anonymized_telemetry=False, allow_reset=True)


class KnowledgeStore:
    def __init__(self, client: ClientAPI, embedder: Embedder, collection_name: str) -> None:
        self.embedder = embedder
        self._client = client
        self._name = collection_name
        self._collection = self._open()

    def _open(self) -> Any:
        return self._client.get_or_create_collection(
            name=self._name,
            embedding_function=None,
            metadata={"hnsw:space": "cosine"},
        )

    def add_document_chunks(
        self, *, doc_id: int, source: str, title: str, category: str, chunks: list[Chunk]
    ) -> None:
        if not chunks:
            return
        texts = [c.text for c in chunks]
        self._collection.add(
            ids=[f"{doc_id}:{c.index}" for c in chunks],
            documents=texts,
            embeddings=self.embedder.embed(texts),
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
        self._collection.delete(where={"doc_id": doc_id})

    def count(self) -> int:
        return self._collection.count()

    def reset(self) -> None:
        self._client.delete_collection(self._name)
        self._collection = self._open()

    def query(self, text: str, k: int) -> list[RetrievedChunk]:
        if self.count() == 0:
            return []
        result = self._collection.query(
            query_embeddings=self.embedder.embed([text]),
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


@lru_cache
def get_store() -> KnowledgeStore:
    s = get_settings()
    client: ClientAPI
    if s.chroma_host:
        client = chromadb.HttpClient(
            host=s.chroma_host, port=s.chroma_port, ssl=s.chroma_ssl, settings=chroma_settings()
        )
    else:
        s.chroma_dir.mkdir(parents=True, exist_ok=True)
        client = chromadb.PersistentClient(path=str(s.chroma_dir), settings=chroma_settings())
    return KnowledgeStore(client, get_embedder(), s.kb_collection)
