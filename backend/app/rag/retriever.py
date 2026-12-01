"""Semantic retrieval with a relevance threshold and a second injection check."""

import logging

from app.rag.safety import scan_for_injection
from app.rag.store import KnowledgeStore, RetrievedChunk

logger = logging.getLogger(__name__)


def retrieve(
    store: KnowledgeStore,
    question: str,
    *,
    k: int,
    min_score: float,
    margin: float = 1.0,
) -> list[RetrievedChunk]:
    """Top-k chunks that are relevant enough to be used as evidence.

    - `min_score`: absolute floor; below it a chunk is not evidence at all.
    - `margin`: chunks must also score within `margin` of the best chunk. Weakly related extra
      chunks made the small model blend facts from different topics (Phase 4 finding).
    - Chunks that look like prompt injection are dropped even though ingestion should already
      have quarantined them (defence in depth: e.g. content indexed before a rule was added).
    """
    candidates = store.query(question, k)
    best = max((c.score for c in candidates), default=0.0)
    results: list[RetrievedChunk] = []
    for chunk in candidates:
        if chunk.score < min_score or chunk.score < best - margin:
            continue
        scan = scan_for_injection(chunk.text)
        if scan.flagged:
            logger.warning("Dropped retrieved chunk %s: %s", chunk.chunk_id, ",".join(scan.reasons))
            continue
        results.append(chunk)
    return results
