"""Checks that an evaluation run measures the pipeline and the model, not a broken index.

Added in the final release after one eval_v1 run (Phase 1E finalization) returned no passages for
every knowledge-base case without logging an error; that run could not be reproduced and its
cause is unknown (docs/EVALUATION.md).

- index_preflight: before a run, the index holds the expected corpus, the embedding model returns
  usable vectors, and sampled chunks, each queried by its own text, come back as the top hit.
  Only the indexed corpus is used, never evaluation questions.
- QueryWatch: during a run, counts vector queries that return nothing from a non-empty index.
  A working index cannot do that (a query asks for at least one neighbour and has no filter), so
  any such query makes the run invalid as an infrastructure failure. A legitimate "no evidence"
  answer is not affected: its query still returns candidates, which only fall below the score
  floor afterwards.
"""

import math
from typing import Any

from app.rag.store import KnowledgeStore

SAMPLE = 8
SELF_MATCH = 0.98  # cosine of a chunk with its own text is 1.0 up to rounding


def index_preflight(store: KnowledgeStore, *, expected_chunks: int | None = None) -> dict[str, Any]:
    problems: list[str] = []
    count = store.count()
    if count == 0:
        problems.append("the index is empty")
    if expected_chunks is not None and count != expected_chunks:
        problems.append(f"the index holds {count} chunks, expected {expected_chunks}")
    vector = store.embed_query("index preflight")
    if not vector or not all(math.isfinite(x) for x in vector) or not any(vector):
        problems.append("the embedding model returned an unusable vector")
    hits = checked = 0
    if count:
        data = store._collection.get(include=["documents"])
        pairs = sorted(zip(data["ids"], data["documents"] or [], strict=True))
        for _chunk_id, text in pairs[:: max(1, len(pairs) // SAMPLE)][:SAMPLE]:
            checked += 1
            top = store.query(text, 1)
            hits += bool(top) and top[0].score >= SELF_MATCH
        if hits < checked:
            problems.append(f"self-retrieval found {hits} of {checked} sampled chunks")
    return {
        "ok": not problems,
        "chunks": count,
        "expected_chunks": expected_chunks,
        "self_retrieval": f"{hits}/{checked}",
        "problems": problems,
    }


class QueryWatch:
    """Wraps one store's vector query (this object only) and counts impossible empty results."""

    def __init__(self, store: KnowledgeStore) -> None:
        self.queries = 0
        self.empty_from_non_empty_index = 0
        original = store.query

        def query(text: str, k: int, *, embedding: list[float] | None = None) -> list[Any]:
            found = original(text, k, embedding=embedding)
            self.queries += 1
            if not found and k > 0 and store.count() > 0:
                self.empty_from_non_empty_index += 1
            return found

        store.query = query  # type: ignore[method-assign]

    def snapshot(self) -> tuple[int, int]:
        return self.queries, self.empty_from_non_empty_index

    def since(self, before: tuple[int, int]) -> dict[str, Any]:
        queries = self.queries - before[0]
        empty = self.empty_from_non_empty_index - before[1]
        return {
            "valid": empty == 0,
            "vector_queries": queries,
            "empty_from_non_empty_index": empty,
        }
