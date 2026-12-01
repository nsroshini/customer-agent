"""Markdown-aware chunking.

Strategy (chosen for a small embedding model that truncates at 256 tokens):
- Split on headings, so a chunk never mixes two topics. Each chunk records its section.
- Within a section, pack whole paragraphs up to `max_words`. Over-long paragraphs are split on
  sentence boundaries.
- Prefix every chunk with "Title > Section" so that short chunks still carry their context.
- No overlap between chunks: sections are short and self-contained, so overlap would mostly
  duplicate text and slow retrieval down.
"""

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


@dataclass(frozen=True)
class ParsedDocument:
    title: str
    category: str
    sections: list[tuple[str, str]]  # (section heading, section body)


@dataclass(frozen=True)
class Chunk:
    index: int
    section: str
    text: str  # includes the "Title > Section" prefix; this is what is embedded and shown

    @property
    def word_count(self) -> int:
        return len(self.text.split())


def parse_markdown(text: str, fallback_title: str) -> ParsedDocument:
    category = "general"
    match = _FRONT_MATTER.match(text)
    if match:
        for line in match.group(1).splitlines():
            key, _, value = line.partition(":")
            if key.strip().lower() == "category" and value.strip():
                category = value.strip().lower()[:50]
        text = text[match.end() :]

    title = fallback_title
    sections: list[tuple[str, str]] = []
    current_heading = ""
    buffer: list[str] = []

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            sections.append((current_heading, body))
        buffer.clear()

    for line in text.splitlines():
        heading = _HEADING.match(line)
        if heading:
            level, name = len(heading.group(1)), heading.group(2).strip()
            if level == 1 and title == fallback_title and not sections and not buffer:
                title = name
                continue
            flush()
            current_heading = name
        else:
            buffer.append(line)
    flush()
    return ParsedDocument(title=title[:200], category=category, sections=sections)


def _split_long(paragraph: str, max_words: int) -> list[str]:
    pieces: list[str] = []
    current: list[str] = []
    for sentence in _SENTENCE_END.split(paragraph):
        words = sentence.split()
        if current and len(current) + len(words) > max_words:
            pieces.append(" ".join(current))
            current = []
        # A single sentence longer than max_words is hard-split on words.
        while len(words) > max_words:
            pieces.append(" ".join(words[:max_words]))
            words = words[max_words:]
        current.extend(words)
    if current:
        pieces.append(" ".join(current))
    return pieces


def chunk_document(doc: ParsedDocument, max_words: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for heading, body in doc.sections:
        prefix = f"{doc.title} > {heading}" if heading else doc.title
        budget = max_words - len(prefix.split())
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]

        packed: list[str] = []
        current = ""
        for paragraph in paragraphs:
            paragraph = " ".join(paragraph.split())  # flatten line breaks inside a paragraph
            parts = (
                _split_long(paragraph, budget) if len(paragraph.split()) > budget else [paragraph]
            )
            for part in parts:
                if current and len(current.split()) + len(part.split()) > budget:
                    packed.append(current)
                    current = part
                else:
                    current = f"{current}\n{part}" if current else part
        if current:
            packed.append(current)

        for body_text in packed:
            chunks.append(Chunk(index=len(chunks), section=heading, text=f"{prefix}\n{body_text}"))
    return chunks
