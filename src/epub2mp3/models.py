from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .text import char_count, preview_end, preview_start


BlockKind = Literal["title", "paragraph", "quote", "list_item", "image_alt"]


@dataclass(frozen=True)
class TextBlock:
    kind: BlockKind
    text: str


@dataclass(frozen=True)
class RemovedAnnotation:
    source_href: str
    kind: str
    text: str
    reason: str


@dataclass(frozen=True)
class Chapter:
    index: int
    spine_href: str
    title: str
    blocks: tuple[TextBlock, ...] = ()
    removed_annotations: tuple[RemovedAnnotation, ...] = ()

    @property
    def chapter_id(self) -> str:
        return f"{self.index:03d}"

    @property
    def text(self) -> str:
        return "\n\n".join(block.text for block in self.blocks if block.text.strip())

    @property
    def char_count(self) -> int:
        return char_count(self.text)

    def preview_start(self, limit: int = 120) -> str:
        return preview_start(self.text, limit)

    def preview_end(self, limit: int = 120) -> str:
        return preview_end(self.text, limit)


@dataclass(frozen=True)
class CoverImage:
    data: bytes
    source: Literal["epub", "generated"]
    width: int
    height: int
    source_href: str | None = None
    reason: str | None = None

    @property
    def size_bytes(self) -> int:
        return len(self.data)


@dataclass(frozen=True)
class ExtractedBook:
    title: str
    author: str
    language: str
    identifier: str
    source_path: str
    chapters: tuple[Chapter, ...]
    cover: CoverImage | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChapterListItem:
    chapter_id: str
    track: int
    title: str
    char_count: int
    preview_start: str
    preview_end: str
    selected: bool
    approval_status: str
    removed_notes: int


@dataclass
class ExtractedJob:
    job_id: str
    work_dir: str
    book: ExtractedBook
    chapter_ids: list[str] = field(default_factory=list)
