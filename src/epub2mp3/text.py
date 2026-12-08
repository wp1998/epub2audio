from __future__ import annotations

import re


_WHITESPACE = re.compile(r"\s+")


def collapse_whitespace(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def char_count(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def preview_start(text: str, limit: int = 120) -> str:
    normalized = collapse_whitespace(text)
    if len(normalized) <= limit:
        return normalized
    return normalized[:limit].rstrip() + "…"


def preview_end(text: str, limit: int = 120) -> str:
    normalized = collapse_whitespace(text)
    if len(normalized) <= limit:
        return normalized
    return "…" + normalized[-limit:].lstrip()


def safe_filename(value: str, fallback: str = "chapter", max_length: int = 80) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        cleaned = fallback
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if cleaned.upper() in reserved:
        cleaned = f"_{cleaned}"
    return cleaned[:max_length].rstrip(" .") or fallback


def parse_chapter_selection(value: str) -> list[int]:
    selected: set[int] = set()
    for part in value.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            start_text, end_text = token.split("-", 1)
            start, end = int(start_text), int(end_text)
            if start <= 0 or end < start:
                raise ValueError(f"无效章节范围: {token}")
            selected.update(range(start, end + 1))
        else:
            number = int(token)
            if number <= 0:
                raise ValueError(f"无效章节号: {token}")
            selected.add(number)
    return sorted(selected)
