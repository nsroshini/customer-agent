"""Citation support for a generated answer (Phase 1E, opt-in: RAG_EXPERIMENTS=citation_check).

The answer is split into "claims": sentences, and clauses at contrastive conjunctions ("..., but
..."), with a leading "Yes,"/"No," removed. A claim's terms are the knowledge-base tokens
(app.rag.lexical.tokenize, lightly stemmed) minus polarity words, weighted by how rare each term
is in the knowledge base (IDF), so a claim that hinges on a rare word ("theft", "clearance") is
supported only by a passage that contains that word. The passages that best support at least one
claim are the ones the answer cites.

The Phase 1E claim checks built on the same scoring (hedges, unsupported claims, polarity
conflicts) were rejected and moved to evaluation/phase1e_rejected.py.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from app.rag.lexical import tokenize

# Sentence ends, and the contrastive conjunctions that start a new claim.
_CLAIM_SPLIT = re.compile(
    r"(?<=[.!?;:])\s+|,?\s+\b(?:but|however|although|though|whereas)\b,?\s*", re.IGNORECASE
)
_LEADING_VERDICT = re.compile(r"^\s*(?:yes|no)\b[\s,.!:;-]*", re.IGNORECASE)
_POLARITY_WORDS = frozenset({"not", "no", "never", "none", "nothing", "neither", "nor", "yes"})

# Fixed before the Phase 1E dev runs, not fitted to them.
MIN_CITATION_SUPPORT = 0.5


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def terms(text: str) -> dict[str, str]:
    """stem -> the token it came from (the token carries the IDF weight)."""
    out: dict[str, str] = {}
    for token in tokenize(text):
        if token in _POLARITY_WORDS or token.isdigit() or len(token) < 3:
            continue
        out.setdefault(_stem(token), token)
    return out


def claims(answer: str) -> list[str]:
    parts = (_LEADING_VERDICT.sub("", p).strip(" ,") for p in _CLAIM_SPLIT.split(answer.strip()))
    return [p for p in parts if terms(p)]


@dataclass(frozen=True)
class Passage:
    position: int  # 1-based, as cited by the model
    text: str
    stems: frozenset[str]


class ClaimChecker:
    def __init__(self, passages: Iterable[str], idf: Callable[[str], float] | None = None) -> None:
        self.idf = idf or (lambda _token: 1.0)
        self.passages = [
            Passage(i, t, frozenset(terms(t))) for i, t in enumerate(passages, start=1)
        ]

    def support(self, claim_terms: dict[str, str], stems: Iterable[str]) -> float:
        total = sum(self.idf(tok) for tok in claim_terms.values())
        if not total:
            return 0.0
        found = set(stems)
        return sum(self.idf(tok) for s, tok in claim_terms.items() if s in found) / total

    def best_passage(self, claim: str) -> tuple[Passage | None, float]:
        t = terms(claim)
        best: tuple[Passage | None, float] = (None, 0.0)
        for p in self.passages:
            score = self.support(t, p.stems)
            if score > best[1]:
                best = (p, score)
        return best

    def citations(self, answer: str) -> list[int]:
        """Passages that best support at least one claim (support >= MIN_CITATION_SUPPORT)."""
        cited = set()
        for claim in claims(answer):
            p, score = self.best_passage(claim)
            if p is not None and score >= MIN_CITATION_SUPPORT:
                cited.add(p.position)
        return sorted(cited)
