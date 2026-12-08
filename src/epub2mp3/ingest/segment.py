from __future__ import annotations

import re
from dataclasses import dataclass


_SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？!?；;…])|(?<=[.!?][\"'”’])\s+")
_SOFT_BOUNDARY = re.compile(r"(?<=[，,、：:])")


@dataclass(frozen=True)
class TextSegment:
    index: int
    text: str


def _utf16_safe_slice(text: str, limit: int) -> list[str]:
    return [text[index : index + limit] for index in range(0, len(text), limit)]


def _split_long_piece(piece: str, limit: int) -> list[str]:
    if len(piece) <= limit:
        return [piece]
    parts = [part for part in _SOFT_BOUNDARY.split(piece) if part]
    if len(parts) > 1:
        result: list[str] = []
        current = ""
        for part in parts:
            if len(part) > limit:
                if current:
                    result.append(current)
                    current = ""
                result.extend(_split_long_piece(part, limit))
            elif len(current) + len(part) <= limit:
                current += part
            else:
                if current:
                    result.append(current)
                current = part
        if current:
            result.append(current)
        return [item for item in result if item]
    words = re.split(r"(\s+)", piece)
    result = []
    current = ""
    for word in words:
        if len(word) > limit:
            if current:
                result.append(current)
                current = ""
            result.extend(_utf16_safe_slice(word, limit))
        elif len(current) + len(word) <= limit:
            current += word
        else:
            if current:
                result.append(current)
            current = word.lstrip()
    if current:
        result.append(current)
    return [item for item in result if item]


def segment_text(text: str, max_chars: int = 1000) -> list[TextSegment]:
    if not 1 <= max_chars <= 1000:
        raise ValueError("max_chars 必须在 1..1000 之间")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    pieces: list[tuple[str, bool]] = []
    for paragraph in re.split(r"\n\s*\n", normalized):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        for sentence_index, sentence in enumerate(_SENTENCE_BOUNDARY.split(paragraph)):
            sentence = sentence.strip()
            if sentence:
                parts = _split_long_piece(sentence, max_chars)
                for part_index, part in enumerate(parts):
                    pieces.append(
                        (
                            part,
                            sentence_index == 0 and part_index == 0,
                        )
                    )
    segments: list[TextSegment] = []
    current = ""
    for piece, starts_paragraph in pieces:
        separator = "\n\n" if current and starts_paragraph else " "
        candidate = f"{current}{separator}{piece}" if current else piece
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                segments.append(TextSegment(index=len(segments), text=current))
            current = piece
    if current:
        segments.append(TextSegment(index=len(segments), text=current))
    return segments
