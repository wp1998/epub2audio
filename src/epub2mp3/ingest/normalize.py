from __future__ import annotations

import re
import unicodedata


_ZERO_WIDTH = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"),
    None,
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACE = re.compile(r"[^\S\n]+")
_SOFT_HYPHEN_BREAK = re.compile(r"(?<=\w)-\s*\n\s*(?=\w)")
_PRESERVE = "，。！？；：、（）【】《》〈〉「」『』“”‘’…—～￥"
_PROTECTED = {char: chr(0xE000 + index) for index, char in enumerate(_PRESERVE)}
_RESTORED = {value: key for key, value in _PROTECTED.items()}


def normalize_paragraph(text: str) -> str:
    value = text.replace("\u3000", " ").translate(_ZERO_WIDTH)
    value = value.translate(_PROTECTED)
    value = unicodedata.normalize("NFKC", value).translate(_RESTORED)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = _SOFT_HYPHEN_BREAK.sub("", value)
    value = _CONTROL.sub("", value)
    value = _SPACE.sub(" ", value)
    return "\n".join(part.strip() for part in value.splitlines()).strip()


def normalize_document_text(text: str) -> str:
    paragraphs = [normalize_paragraph(item) for item in re.split(r"\n\s*\n", text)]
    return "\n\n".join(item for item in paragraphs if item)
