from __future__ import annotations

from pydantic import BaseModel, Field


class TextUpdate(BaseModel):
    text: str
    base_sha256: str
    title: str | None = Field(default=None, min_length=1, max_length=300)


class BookMetadataUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    author: str = Field(default="", max_length=200)


class SelectionUpdate(BaseModel):
    chapter_ids: list[str]


class ApproveRequest(BaseModel):
    chapter_ids: list[str] | None = None


class SynthesizeRequest(BaseModel):
    chapter_ids: list[str] | None = None
    provider: str | None = None
    voice: str | None = None
    speed: float | None = None
    max_chars_per_segment: int | None = Field(default=None, ge=1, le=1000)
