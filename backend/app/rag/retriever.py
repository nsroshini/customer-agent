"""Retrieval: rank candidate chunks, then keep only those that pass the evidence gate.

Ranking modes (RAG_RETRIEVAL_MODE):
- semantic (default, the control): Chroma cosine top-k, exactly as before hybrid retrieval.
- bm25: BM25 top-`pool` from the lexical index.
- hybrid: reciprocal rank fusion (RRF) of the semantic and BM25 top-`pool` lists.

Scores are kept apart: `score` is always the cosine similarity, `bm25` and `rrf` are only for
ordering. The evidence gate (`min_score` floor and `margin`) reads cosine only, so a chunk that
BM25 ranks first still has to look semantically related to the question. That means the bm25
mode is not an independent lexical pipeline: what it may pass on is decided by the embedding.
"""

import logging
import math
from dataclasses import replace
from typing import Literal

from app.rag.lexical import chunk_sort_key
from app.rag.safety import scan_text_patterns
from app.rag.store import KnowledgeStore, RetrievedChunk, VectorStoreUnavailableError

logger = logging.getLogger(__name__)

RetrievalMode = Literal["semantic", "bm25", "hybrid"]


def _dedupe_key(text: str) -> str:
    return " ".join(text.lower().split())


def rank_candidates(
    store: KnowledgeStore,
    question: str,
    *,
    mode: RetrievalMode,
    pool: int,
    rrf_k: int = 60,
) -> list[RetrievedChunk]:
    """All candidates for `question`, best first, each carrying its cosine `score`.

    Ties are broken deterministically (semantic rank, then chunk id). A chunk whose text
    duplicates a better-ranked one is dropped. Ids that Chroma no longer holds are skipped.
    """
    if mode == "semantic":
        return store.query(question, pool)
    embedding = store.embed_query(question)
    lexical = store.lexical_search(question, pool)
    bm25 = dict(lexical)
    semantic = store.query(question, pool, embedding=embedding) if mode == "hybrid" else []
    semantic_rank = {c.chunk_id: r for r, c in enumerate(semantic, start=1)}

    rrf: dict[str, float] = {}
    if mode == "hybrid":
        for ranked in ([c.chunk_id for c in semantic], [cid for cid, _ in lexical]):
            for r, cid in enumerate(ranked, start=1):
                rrf[cid] = rrf.get(cid, 0.0) + 1.0 / (rrf_k + r)
        order = sorted(
            rrf,
            key=lambda cid: (-rrf[cid], semantic_rank.get(cid, math.inf), chunk_sort_key(cid)),
        )
    else:
        order = [cid for cid, _ in lexical]  # already sorted by score, ties by chunk id

    chunks = {c.chunk_id: c for c in semantic}
    chunks.update(store.get_chunks([cid for cid in order if cid not in chunks], embedding))
    ranked_chunks: list[RetrievedChunk] = []
    seen: set[str] = set()
    for cid in order:
        chunk = chunks.get(cid)
        if chunk is None:
            continue  # deleted since the BM25 index was built
        key = _dedupe_key(chunk.text)
        if key in seen:
            continue
        seen.add(key)
        ranked_chunks.append(
            replace(
                chunk,
                bm25=bm25.get(cid, 0.0),
                rrf=round(rrf[cid], 6) if mode == "hybrid" else None,
            )
        )
    return ranked_chunks


def retrieve(
    store: KnowledgeStore,
    question: str,
    *,
    k: int,
    min_score: float,
    margin: float = 1.0,
    mode: RetrievalMode = "semantic",
    pool: int = 10,
    rrf_k: int = 60,
) -> list[RetrievedChunk]:
    """Top-k chunks that are relevant enough to be used as evidence.

    - `min_score`: absolute cosine floor; below it a chunk is not evidence at all.
    - `margin`: chunks must also score within `margin` (cosine) of the best of the top-k. Weakly
      related extra chunks made the small model blend facts from different topics (Phase 4).
    - Chunks that look like prompt injection are dropped even though ingestion should already
      have quarantined them (defence in depth: e.g. content indexed before a rule was added).
    - bm25/hybrid: if the lexical side fails (e.g. the index cannot be rebuilt), the query falls
      back to the semantic ranking instead of failing or using a stale index.
    """
    if mode == "semantic":
        candidates = store.query(question, k)
    else:
        try:
            candidates = rank_candidates(
                store, question, mode=mode, pool=max(pool, k), rrf_k=rrf_k
            )[:k]
        except VectorStoreUnavailableError:
            raise  # an outage, not a lexical failure: the semantic side cannot answer either
        except Exception:
            logger.exception("%s retrieval failed; using the semantic ranking", mode)
            candidates = store.query(question, k)
    best = max((c.score for c in candidates), default=0.0)
    results: list[RetrievedChunk] = []
    for chunk in candidates:
        if chunk.score < min_score or chunk.score < best - margin:
            continue
        scan = scan_text_patterns(chunk.text)
        if scan.flagged:
            logger.warning("Dropped retrieved chunk %s: %s", chunk.chunk_id, ",".join(scan.reasons))
            continue
        results.append(chunk)
    return results
