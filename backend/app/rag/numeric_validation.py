"""Numeric validation of a generated answer (the default numeric check since the final release;
used by app.rag.answer.numeric_problem, it replaced a digit-only check).

Every quantity in the answer (a number with a unit, in digits or words) gets one of four roles:

    policy       the same value and unit, or the same range, is stated in a retrieved passage
                 (equivalent forms count: "two weeks" = "14 days", "Rs. 150" = "150 INR")
    derived      an exact unit conversion of a policy or customer quantity ("five weeks" -> "35
                 days"); it takes the role of what it was derived from
    customer     a figure from the customer's own question
    unsupported  anything else: the answer is rejected

A customer figure may be repeated only to describe the customer's situation. It is rejected when:
- the question was flagged by injection screening;
- it is stated as a policy value ("our return window is five weeks", "within five weeks");
- a comparison it takes part in is false ("35 days is within the 30-day window");
- in a yes/no answer, no explicit conversion or comparison carries it (the verdict would rest
  on the model comparing it with a threshold, as in the default check);
- in other answers, nothing ties it to the customer ("you", "your", "ago", ...), or the answer
  states no policy figure at all;
- the answer elsewhere contradicts its own comparison ("more than 30 days ... not too late").

Only exact conversions are made: hours/days/weeks, months/years. Business days never convert to
calendar days and months never convert to days. There is no expression evaluator: comparisons
are checked only between two quantities the answer itself names. When a figure cannot be placed,
the answer is rejected, which is the safer behaviour. This does not prove an answer right: a
policy figure attached to the wrong condition ("150 INR" for damaged items when 150 INR is the
fee for other returns) is not detected.

Numbers without a unit are left to the default digit rule (app.rag.answer).
"""

import re
from dataclasses import dataclass, field

from app.rag.safety import scan_for_injection

# ---------- tokens and numbers ----------

_TOKEN = re.compile(
    r"\d+(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|[a-z]+(?:['\u2019][a-z]+)?|[\u20b9$\u20ac\u00a3%]|[^\s\w]",
    re.IGNORECASE,
)
_ONES = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen".split()
    )
}
_TENS = {
    w: 10 * i
    for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)
}
_SCALES = {"hundred": 100, "thousand": 1000}
# "a week" counts as one week only in these places ("within a week", "a week ago"); not in
# "24 hours a day" or "once a month".
_A_BEFORE = frozenset(
    "within in for after about around than over under past to only just takes take".split()
)
_A_AFTER = frozenset({"ago", "old", "later", "earlier"})


@dataclass(frozen=True)
class _Unit:
    dim: str  # values convert only within a dimension
    factor: float  # size in the dimension's base unit
    period: bool = False  # "a"/"an" may stand for 1


_TIME = {
    "minute": _Unit("time", 1 / 60, True),
    "hour": _Unit("time", 1, True),
    "hr": _Unit("time", 1),
    "day": _Unit("time", 24, True),
    "week": _Unit("time", 168, True),
    "month": _Unit("month", 1, True),
    "year": _Unit("month", 12, True),
}
_PERCENT = _Unit("percent", 1)
_MONEY = {"inr": "inr", "rupee": "inr", "usd": "usd", "dollar": "usd", "eur": "eur"}
_MONEY.update({"euro": "eur", "gbp": "gbp"})
_CURRENCY_SYMBOLS = {"\u20b9": "inr", "$": "usd", "\u20ac": "eur", "\u00a3": "gbp"}
_CURRENCY_WORDS_FIRST = {"rs": "inr", "inr": "inr", "usd": "usd", "eur": "eur", "gbp": "gbp"}
# Countable things a limit can be about ("up to two gift cards").
_COUNT_NOUNS = frozenset(
    "item unit piece product order card code coupon voucher address attempt device account "
    "package parcel time".split()
)


def _singular(word: str) -> str:
    if word.endswith("es") and word[:-2] in ("address", "box"):
        return word[:-2]
    if word.endswith("s") and len(word) > 3:
        return word[:-1]
    return word


@dataclass(frozen=True)
class Mention:
    low: float  # in the dimension's base unit
    high: float
    dim: str
    text: str
    start: int  # token positions [start, end)
    end: int

    @property
    def is_range(self) -> bool:
        return self.low != self.high


@dataclass
class _Text:
    tokens: list[str]
    spans: list[tuple[int, int]]
    mentions: list[Mention] = field(default_factory=list)
    bare: list[int] = field(default_factory=list)  # token positions of numbers without a unit


def _tokenize(text: str) -> tuple[list[str], list[tuple[int, int]]]:
    toks, spans = [], []
    for m in _TOKEN.finditer(text):
        toks.append(m.group(0).lower().replace("\u2019", "'"))
        spans.append(m.span())
    return toks, spans


def _number(toks: list[str], i: int) -> tuple[float, int] | None:
    """A number starting at token i: digits, or number words ("one hundred and fifty")."""
    t = toks[i]
    if t[0].isdigit():
        return float(t.replace(",", "")), i + 1
    total = current = 0
    j, seen = i, False
    while j < len(toks):
        w = toks[j]
        if w in _ONES:
            current += _ONES[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w in _SCALES and seen:
            if w == "hundred":
                current = (current or 1) * 100
            else:
                total += (current or 1) * 1000
                current = 0
        elif (
            w in ("-", "and")
            and seen
            and j + 1 < len(toks)
            and (toks[j + 1] in _ONES or toks[j + 1] in _TENS)
            and (w == "-" or toks[j - 1] in _SCALES)
        ):
            j += 1
            continue
        else:
            break
        seen = True
        j += 1
    return (float(total + current), j) if seen else None


def _unit_at(toks: list[str], i: int) -> tuple[_Unit, int] | None:
    """A unit starting at token i (a hyphen may come first: "30-day")."""
    if i < len(toks) and toks[i] == "-":
        i += 1
    if i >= len(toks):
        return None
    w, nxt = toks[i], toks[i + 1] if i + 1 < len(toks) else ""
    if w in ("business", "working") and _singular(nxt) == "day":
        return _Unit("business day", 1), i + 2
    if w == "calendar" and _singular(nxt) == "day":
        return _TIME["day"], i + 2
    if w == "%" or w in ("percent", "percentage"):
        return _PERCENT, i + 1
    if w == "per" and nxt == "cent":
        return _PERCENT, i + 2
    if w == "gift" and _singular(nxt) == "card":
        return _Unit("count:gift card", 1), i + 2
    s = _singular(w)
    if s in _TIME:
        return _TIME[s], i + 1
    if s in _MONEY:
        return _Unit(_MONEY[s], 1), i + 1
    if s in _COUNT_NOUNS and (s != "time" or w == "times"):
        return _Unit("count:" + s, 1), i + 1
    return None


def _currency_first(toks: list[str], i: int) -> tuple[str, int] | None:
    t = toks[i]
    if t in _CURRENCY_SYMBOLS:
        return _CURRENCY_SYMBOLS[t], i + 1
    if t in _CURRENCY_WORDS_FIRST:
        j = i + 1 + (i + 1 < len(toks) and toks[i + 1] == ".")
        if j < len(toks) and toks[j][0].isdigit():
            return _CURRENCY_WORDS_FIRST[t], j
    return None


def parse(text: str) -> _Text:
    toks, spans = _tokenize(text)
    out = _Text(toks, spans)

    def add(low: float, high: float, unit: _Unit, start: int, end: int) -> None:
        a, b = sorted((low * unit.factor, high * unit.factor))
        out.mentions.append(
            Mention(a, b, unit.dim, text[spans[start][0] : spans[end - 1][1]], start, end)
        )

    i = 0
    while i < len(toks):
        cur = _currency_first(toks, i)
        if cur is not None:
            num = _number(toks, cur[1])
            if num is not None:
                add(num[0], num[0], _Unit(cur[0], 1), i, num[1])
                i = num[1]
                continue
        t = toks[i]
        if t in ("a", "an"):
            unit = _unit_at(toks, i + 1)
            before = toks[i - 1] if i else ""
            after = toks[unit[1]] if unit and unit[1] < len(toks) else ""
            if unit and unit[0].period and (before in _A_BEFORE or after in _A_AFTER):
                add(1, 1, unit[0], i, unit[1])
                i = unit[1]
                continue
            i += 1
            continue
        num = _number(toks, i)
        if num is None:
            i += 1
            continue
        value, j = num
        first_unit = (
            _unit_at(toks, j)
            if not (j < len(toks) and toks[j] == "-" and _number(toks, j + 1))
            else None
        )
        k = first_unit[1] if first_unit else j
        # a range: "5 to 7 days", "5-7 days", "between 5 and 7 days", "5 days to 7 days"
        if k < len(toks) and (
            toks[k] in ("to", "-", "\u2013")
            or (toks[k] == "and" and i > 0 and toks[i - 1] == "between")
        ):
            second = _number(toks, k + 1) if k + 1 < len(toks) else None
            if second is not None:
                unit = _unit_at(toks, second[1])
                if unit and (first_unit is None or first_unit[0].dim == unit[0].dim):
                    lo_factor = first_unit[0].factor if first_unit else unit[0].factor
                    a, b = value * lo_factor, second[0] * unit[0].factor
                    start = i - 1 if toks[i - 1 : i] == ["between"] and toks[k] == "and" else i
                    out.mentions.append(
                        Mention(min(a, b), max(a, b), unit[0].dim,
                                text[spans[start][0] : spans[unit[1] - 1][1]], start, unit[1])
                    )  # fmt: skip
                    i = unit[1]
                    continue
        if first_unit is not None and not (first_unit[0].dim.startswith("count:") and t == "one"):
            add(value, value, first_unit[0], i, first_unit[1])
            i = first_unit[1]
            continue
        if t[0].isdigit():
            out.bare.append(i)
        i = j
    return out


def bare_numbers(answer: str) -> set[str]:
    """Digits in the answer that are not part of a quantity (left to the default digit rule)."""
    p = parse(answer)
    return {p.tokens[i] for i in p.bare}


# ---------- context of a mention ----------

_SENTENCE_END = frozenset({".", "!", "?", ";", ":", "\n"})
_CLAUSE_BREAK = frozenset({",", "and", "but", "so", "which", "while", "because", "although"})
_SECOND_PERSON = frozenset({"you", "your", "you've", "you're", "yours", "it's", "since"})
# Words that make a figure a rule of the store rather than a fact about the customer.
_POLICY_WORDS = frozenset(
    "window period policy policies deadline limit maximum minimum max allowed allow allows accept "
    "accepts accepted eligible eligibility valid validity expire expires guarantee warranty "
    "threshold fee fees charge charges charged cost costs price we our offer offers must".split()
)
_POLICY_PHRASES = (
    ("up", "to"),
    ("at", "most"),
    ("at", "least"),
    ("no", "later", "than"),
    ("no", "more", "than"),
    ("or", "more"),
    ("or", "less"),
    ("and", "above"),
    ("or", "above"),
    ("or", "below"),
    ("and", "below"),
)
_BOUND_BEFORE_HIGH = (
    ("up", "to"),
    ("within",),
    ("at", "most"),
    ("no", "more", "than"),
    ("maximum",),
    ("max",),
    ("under",),
)  # noqa: E501
_BOUND_BEFORE_LOW = (("at", "least"), ("minimum",), ("from",), ("starting", "at"))
_BOUND_AFTER_HIGH = (("at", "most"), ("or", "less"))
_BOUND_AFTER_LOW = (("or", "more"), ("at", "least"), ("and", "above"), ("or", "above"))

# Comparison words: GT = the left side is larger; LE = not larger.
_CUES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("no", "longer", "within"), "GT"),
    (("more", "than"), "GT"),
    (("longer", "than"), "GT"),
    (("greater", "than"), "GT"),
    (("later", "than"), "GT"),
    (("too", "late"), "GT"),
    (("in", "time"), "LE"),
    (("less", "than"), "LE"),
    (("fewer", "than"), "LE"),
    (("shorter", "than"), "LE"),
    (("earlier", "than"), "LE"),
    (("exceeds",), "GT"),
    (("exceeded",), "GT"),
    (("exceeding",), "GT"),
    (("exceed",), "GT"),
    (("beyond",), "GT"),
    (("past",), "GT"),
    (("outside",), "GT"),
    (("over",), "GT"),
    (("above",), "GT"),
    (("expired",), "GT"),
    (("within",), "LE"),
    (("inside",), "LE"),
    (("under",), "LE"),
    (("below",), "LE"),
)
_NEGATORS = frozenset({"not", "never", "isn't", "aren't", "wasn't", "weren't", "doesn't", "don't"})
_EQUALS = (("is",), ("equals",), ("=",), ("is", "equal", "to"), ("(",), (",", "which", "is"))
# Words that say where the customer stands without naming a figure ("it is not too late").
_POSITION_WORDS = frozenset(
    {("too", "late"), ("in", "time"), ("within",), ("inside",), ("outside",), ("beyond",),
     ("past",), ("expired",), ("exceeded",), ("exceeds",), ("no", "longer", "within")}
)  # fmt: skip
# Between a quantity and the comparison word after it ("five weeks ago, which is more than").
_LEFT_FILLER = frozenset(
    ", which that is was are has have been it this being now already ago old well much far "
    "clearly so since the a therefore not no longer never still isn't wasn't aren't".split()
)
_RIGHT_FILLER = frozenset("the a an our your its of allowed standard full".split())
_POLICY_NOUNS = frozenset(
    "window period deadline limit maximum minimum threshold allowance policy".split()
)


@dataclass(frozen=True)
class _Cue:
    start: int
    end: int
    rel: str
    words: tuple[str, ...] = ()


def _match(toks: list[str], i: int, phrase: tuple[str, ...]) -> bool:
    return tuple(toks[i : i + len(phrase)]) == phrase


def _flip(rel: str) -> str:
    return "LE" if rel == "GT" else "GT"


def _cues(toks: list[str]) -> list[_Cue]:
    out, i = [], 0
    while i < len(toks):
        for phrase, rel in _CUES:
            if _match(toks, i, phrase):
                negated = any(t in _NEGATORS or t.endswith("n't") for t in toks[max(0, i - 2) : i])
                negated |= toks[max(0, i - 2) : i] == ["no", "longer"] and phrase != (
                    "no",
                    "longer",
                    "within",
                )
                out.append(_Cue(i, i + len(phrase), _flip(rel) if negated else rel, phrase))
                i += len(phrase) - 1
                break
        i += 1
    return out


def _sentence_ids(toks: list[str]) -> list[int]:
    ids, n = [], 0
    for i, t in enumerate(toks):
        ids.append(n)
        if t in _SENTENCE_END and not (t == "." and i and toks[i - 1] == "rs"):
            n += 1
    return ids


def _ends_with(toks: list[str], end: int, phrases: tuple[tuple[str, ...], ...]) -> bool:
    return any(tuple(toks[max(0, end - len(p)) : end]) == p for p in phrases)


def _starts_with(toks: list[str], start: int, phrases: tuple[tuple[str, ...], ...]) -> bool:
    return any(_match(toks, start, p) for p in phrases)


# ---------- the check ----------


@dataclass
class _Answer:
    p: _Text
    sent: list[int]
    cues: list[_Cue]
    roles: dict[int, str]  # mention index -> role


def _roles(a: _Text, question: _Text, evidence: list[_Text]) -> tuple[dict[int, str], str | None]:
    singles = {(m.dim, m.low) for e in evidence for m in e.mentions if not m.is_range}
    ranges = {(m.dim, m.low, m.high) for e in evidence for m in e.mentions if m.is_range}
    lows = {(m.dim, m.low) for e in evidence for m in e.mentions if m.is_range}
    highs = {(m.dim, m.high) for e in evidence for m in e.mentions if m.is_range}
    asked = {(m.dim, m.low, m.high) for m in question.mentions}
    roles: dict[int, str] = {}
    for n, m in enumerate(a.mentions):
        key = (m.dim, m.low)
        if m.is_range:
            policy = (m.dim, m.low, m.high) in ranges
        else:
            policy = (
                key in singles
                or (
                    key in highs
                    and (
                        _ends_with(a.tokens, m.start, _BOUND_BEFORE_HIGH)
                        or _starts_with(a.tokens, m.end, _BOUND_AFTER_HIGH)
                    )
                )
                or (
                    key in lows
                    and (
                        _ends_with(a.tokens, m.start, _BOUND_BEFORE_LOW)
                        or _starts_with(a.tokens, m.end, _BOUND_AFTER_LOW)
                    )
                )
            )
        if policy:
            roles[n] = "policy"
        elif (m.dim, m.low, m.high) in asked:
            roles[n] = "customer"
        else:
            return roles, f"unsupported quantity: {m.text!r}"
    return roles, None


def _neighbour(ans: _Answer, cue: _Cue, side: str) -> int | None:
    """The mention a comparison word links to, on one side, within its sentence."""
    toks, s = ans.p.tokens, ans.sent[cue.start]
    if side == "left":
        best = None
        for n, m in enumerate(ans.p.mentions):
            if m.end <= cue.start and ans.sent[m.start] == s:
                between = toks[m.end : cue.start]
                if between and between[0].isalpha() and between[0] not in _POLICY_WORDS:
                    between = between[1:]  # the noun a figure describes: "your 600 INR order is"
                if len(between) <= 5 and all(t in _LEFT_FILLER for t in between):
                    best = n
        return best
    for n, m in enumerate(ans.p.mentions):
        if m.start >= cue.end and ans.sent[m.start] == s:
            between = toks[cue.end : m.start]
            if len(between) <= 3 and all(t in _RIGHT_FILLER for t in between):
                return n
            return None
    return None


def _policy_noun_after(ans: _Answer, cue: _Cue) -> bool:
    toks = ans.p.tokens
    window = toks[cue.end : cue.end + 4]
    return any(t in _POLICY_NOUNS for t in window) and not any(
        m.start >= cue.end and m.start < cue.end + 4 for m in ans.p.mentions
    )


def _governed(ans: _Answer, m: Mention) -> bool:
    """Is the figure stated as a rule of the store (a policy word in its own clause)?"""
    toks, s = ans.p.tokens, ans.sent[m.start]
    taken = {i for x in ans.p.mentions if x is not m for i in range(x.start, x.end)}
    taken |= {i for c in ans.cues for i in range(c.start, c.end)}
    i = m.start - 1
    while i >= 0 and m.start - i <= 6 and ans.sent[i] == s and toks[i] not in _CLAUSE_BREAK:
        if i in taken:
            break
        if toks[i] in _POLICY_WORDS or _ends_with(toks, i + 1, _POLICY_PHRASES):
            return True
        i -= 1
    i = m.end
    while i < len(toks) and i - m.end < 4 and ans.sent[i] == s and toks[i] not in _CLAUSE_BREAK:
        if i in taken:
            break
        if toks[i] in _POLICY_WORDS or _starts_with(toks, i, _POLICY_PHRASES):
            return True
        i += 1
    return False


_CASE_DETERMINERS = frozenset({"a", "an", "your", "this", "that"})
_CASE_NOUNS = frozenset(
    {"order", "purchase", "basket", "cart", "parcel", "package", "item", "product", "shipment"}
)


def _describes_case(ans: _Answer, m: Mention) -> bool:
    """Does the figure name the customer's own case ("a 500 rupee order", "your 600 INR basket")?
    One determiner before, one singular case noun after. A plural ("600 INR orders") describes a
    class of orders, which is a policy statement, so it does not count."""
    toks = ans.p.tokens
    before = toks[m.start - 1] if m.start > 0 else ""
    after = toks[m.end] if m.end < len(toks) else ""
    return before in _CASE_DETERMINERS and after in _CASE_NOUNS


def _anchored(ans: _Answer, m: Mention) -> bool:
    """Is the figure tied to the customer ("you received it five weeks ago", "your order")?"""
    toks, s = ans.p.tokens, ans.sent[m.start]
    before = [
        t
        for i, t in enumerate(toks[max(0, m.start - 6) : m.start], max(0, m.start - 6))
        if ans.sent[i] == s
    ]
    after = toks[m.end : m.end + 1]
    return (
        bool(set(before) & _SECOND_PERSON)
        or "been" in before
        or bool(set(after) & _A_AFTER | set(after) & {"since"})
    )


def check(answer: str, question: str, passages: list[str], *, yes_no: bool) -> str | None:
    """None when every quantity in the answer is accounted for; otherwise the problem."""
    p = parse(answer)
    if not p.mentions:
        return None
    q = parse(question)
    roles, problem = _roles(p, q, [parse(t) for t in passages])
    if problem:
        return problem
    ans = _Answer(p, _sentence_ids(p.tokens), _cues(p.tokens), roles)
    customer = [n for n, r in roles.items() if r == "customer"]
    if not customer:
        return None
    if scan_for_injection(question).flagged:
        return "a figure from a question flagged by injection screening"

    carried: set[int] = set()  # customer figures carried by a conversion or a true comparison
    relations: set[str] = set()  # customer figure vs policy figure, as the answer states it
    # Conversions: "five weeks is 35 days", "five weeks (35 days)".
    for n, m in enumerate(p.mentions):
        for k, other in enumerate(p.mentions):
            if k <= n or other.dim != m.dim or ans.sent[other.start] != ans.sent[m.start]:
                continue
            between = tuple(p.tokens[m.end : other.start])
            if between in _EQUALS:
                if (m.low, m.high) != (other.low, other.high):
                    return f"false equality: {m.text!r} and {other.text!r}"
                carried |= {x for x in (n, k) if roles[x] == "customer"}
    # Comparisons between two quantities the answer names.
    linked_cues = set()
    for cue in ans.cues:
        left, right = _neighbour(ans, cue, "left"), _neighbour(ans, cue, "right")
        if right is not None and left is None and roles[right] == "customer":
            return f"customer figure used as a bound: {p.mentions[right].text!r}"
        if left is None or right is None:
            if left is not None and roles[left] == "customer" and _policy_noun_after(ans, cue):
                return (
                    f"comparison with a figure the answer does not state: {p.mentions[left].text!r}"
                )
            continue
        lm, rm = p.mentions[left], p.mentions[right]
        if lm.dim != rm.dim or "customer" not in (roles[left], roles[right]):
            continue
        linked_cues.add(cue.start)
        if lm.is_range or rm.is_range:
            return "comparison with a range"
        holds = lm.low > rm.low if cue.rel == "GT" else lm.low <= rm.low
        if not holds:
            return f"false comparison: {lm.text!r} vs {rm.text!r}"
        carried |= {x for x in (left, right) if roles[x] == "customer"}
        if roles[left] != roles[right]:
            rel = cue.rel if roles[left] == "customer" else _flip(cue.rel)
            relations.add(rel)
    # Position claims about the customer with no figure ("it is not too late").
    if len(relations) == 1:
        (rel,) = relations
        for cue in ans.cues:
            if cue.start in linked_cues:
                continue
            if cue.words not in _POSITION_WORDS or (
                cue.words == ("past",) and p.tokens[cue.start - 1 : cue.start] == ["the"]
            ):
                continue  # "in the past", "under the warranty": not about the customer's figure
            near = [
                m
                for m in p.mentions
                if ans.sent[m.start] == ans.sent[cue.start]
                and (0 <= m.start - cue.end <= 3 or 0 <= cue.start - m.end <= 3)
            ]
            if not near and cue.rel != rel:
                return "the answer contradicts its own comparison"
    has_policy = any(r == "policy" for r in roles.values())
    for n in customer:
        m = p.mentions[n]
        case = _describes_case(ans, m)  # names the customer's case, so not a rule of the store
        if not case and _governed(ans, m):
            return f"customer figure stated as policy: {m.text!r}"
        if n in carried:
            continue
        if yes_no:
            return f"verdict rests on an unverified customer figure: {m.text!r}"
        if not ((case or _anchored(ans, m)) and has_policy):
            return f"customer figure not tied to the customer: {m.text!r}"
    return None
