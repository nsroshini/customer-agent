"""BM25 lexical index over the knowledge-base chunks (bm25s, numpy only).

The index is derived data: KnowledgeStore rebuilds it from the Chroma collection whenever the
collection changes and swaps it in whole (see KnowledgeStore.lexical_search). It never holds
content that Chroma does not; search results are re-read from Chroma before use.

Tokenization keeps the words a policy answer turns on:
- negation ("not", "never", "no", "cannot" -> "can not", "don't" -> "do not");
- conditional words ("only", "unless", "except", "within", "after", "before", "until");
- numbers and identifiers ("30", "999", "ord-10001" plus its parts "ord" and "10001");
- hyphenated terms whole and in parts ("non-refundable", "non", "refundable").
Only a short list of function words is dropped, and the only normalisation is plural -> singular.
There is no fuzzy matching or spelling correction.
"""

import math
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field

import bm25s
import numpy as np

_TOKEN = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
_STOPWORDS = frozenset(
    "a an the and or of to in on at for by with from is are was were be been being it its "
    "this that these those i me my we us our you your he she they them their do does did "
    "can could would should will shall may might what which who whom how when where why "
    "if as so than then there here have has had am into also just about".split()
)
# Contractions whose negation would otherwise be lost to the stopword list.
_NEGATED = {"can't": ["can", "not"], "cannot": ["can", "not"], "won't": ["will", "not"]}


def _singular(word: str) -> str:
    if word.isdigit() or len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _TOKEN.findall(text.lower().replace("’", "'")):
        if raw in _NEGATED:
            words = _NEGATED[raw]
        elif raw.endswith("n't"):
            words = [raw[:-3], "not"]
        else:
            words = [raw.removesuffix("'s")]
        for word in words:
            parts = [word, *word.split("-")] if "-" in word else [word]
            tokens.extend(_singular(p) for p in parts if p and p not in _STOPWORDS)
    return tokens


def chunk_sort_key(chunk_id: str) -> tuple[int, int, str]:
    """Deterministic order for equal scores: document id, then chunk index."""
    doc, _, index = chunk_id.partition(":")
    if doc.isdigit() and index.isdigit():
        return int(doc), int(index), ""
    return 1 << 62, 0, chunk_id


@dataclass(frozen=True)
class LexicalIndex:
    ids: tuple[str, ...]
    generation: int
    _bm25: bm25s.BM25 | None
    doc_freq: Mapping[str, int] = field(default_factory=dict)

    @classmethod
    def build(cls, ids: list[str], texts: list[str], *, generation: int) -> "LexicalIndex":
        if not ids:
            return cls((), generation, None)
        tokens = [tokenize(t) for t in texts]
        model = bm25s.BM25(method="lucene", k1=1.5, b=0.75)
        # An empty token list cannot be indexed; a placeholder token matches no query.
        model.index([t or ["∅"] for t in tokens], show_progress=False)
        doc_freq = Counter(term for t in tokens for term in set(t))
        return cls(tuple(ids), generation, model, dict(doc_freq))

    def idf(self, term: str) -> float:
        """BM25-style inverse document frequency. A term no chunk contains gets the highest
        weight: if the question hinges on it, nothing in the knowledge base addresses it."""
        df = self.doc_freq.get(term, 0)
        return math.log(1 + (self.size - df + 0.5) / (df + 0.5))

    @property
    def size(self) -> int:
        return len(self.ids)

    def search(self, query: str, n: int) -> list[tuple[str, float]]:
        """Top `n` (chunk_id, bm25) with a positive score, best first, ties by chunk id."""
        tokens = tokenize(query)
        if self._bm25 is None or not tokens or n <= 0:
            return []
        scores = np.asarray(self._bm25.get_scores(tokens), dtype=float)
        hits = [i for i in range(len(self.ids)) if scores[i] > 0]
        hits.sort(key=lambda i: (-scores[i], chunk_sort_key(self.ids[i])))
        return [(self.ids[i], round(float(scores[i]), 4)) for i in hits[:n]]
