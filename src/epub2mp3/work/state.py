from __future__ import annotations

import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from ..errors import ReviewError
from ..fs import read_json, utc_now, write_json


@dataclass(frozen=True)
class JobChapter:
    chapter_id: str
    track: int
    total: int
    title: str
    spine_href: str
    text_path: str
    char_count: int
    removed_notes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": self.chapter_id,
            "track": self.track,
            "total": self.total,
            "title": self.title,
            "spine_href": self.spine_href,
            "text_path": self.text_path,
            "char_count": self.char_count,
            "removed_notes": self.removed_notes,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "JobChapter":
        return cls(
            chapter_id=str(value["chapter_id"]),
            track=int(value["track"]),
            total=int(value["total"]),
            title=str(value["title"]),
            spine_href=str(value.get("spine_href", "")),
            text_path=str(value["text_path"]),
            char_count=int(value.get("char_count", 0)),
            removed_notes=int(value.get("removed_notes", 0)),
        )


@dataclass
class JobData:
    job_id: str
    created_at: str
    source_path: str
    source_sha256: str
    title: str
    author: str
    language: str
    identifier: str
    book_folder: str
    chapters: list[JobChapter]
    cover_path: str
    cover_source: str
    cover_sha256: str
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "job_id": self.job_id,
            "created_at": self.created_at,
            "source_path": self.source_path,
            "source_sha256": self.source_sha256,
            "book": {
                "title": self.title,
                "author": self.author,
                "language": self.language,
                "identifier": self.identifier,
            },
            "book_folder": self.book_folder,
            "chapters": [chapter.to_dict() for chapter in self.chapters],
            "cover": {
                "path": self.cover_path,
                "source": self.cover_source,
                "sha256": self.cover_sha256,
            },
            "warnings": self.warnings,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "JobData":
        book = value.get("book", {})
        cover = value.get("cover", {})
        return cls(
            job_id=str(value["job_id"]),
            created_at=str(value.get("created_at", "")),
            source_path=str(value.get("source_path", "")),
            source_sha256=str(value.get("source_sha256", "")),
            title=str(book.get("title", "")),
            author=str(book.get("author", "")),
            language=str(book.get("language", "")),
            identifier=str(book.get("identifier", "")),
            book_folder=str(value.get("book_folder", "")),
            chapters=[
                JobChapter.from_dict(item) for item in value.get("chapters", [])
            ],
            cover_path=str(cover.get("path", "cover/cover.jpg")),
            cover_source=str(cover.get("source", "generated")),
            cover_sha256=str(cover.get("sha256", "")),
            warnings=[str(item) for item in value.get("warnings", [])],
        )

    def chapter(self, chapter_id: str) -> JobChapter:
        for chapter in self.chapters:
            if chapter.chapter_id == chapter_id:
                return chapter
        raise ReviewError(f"未知章节: {chapter_id}")


class WorkJob:
    def __init__(self, root: Path, data: JobData):
        self.root = root
        self.data = data

    @property
    def job_id(self) -> str:
        return self.data.job_id

    @property
    def job_path(self) -> Path:
        return self.root / "job.json"

    @property
    def status_path(self) -> Path:
        return self.root / "status.json"

    @property
    def selection_path(self) -> Path:
        return self.root / "selection.json"

    @property
    def approval_path(self) -> Path:
        return self.root / "approval.json"

    @property
    def cover_path(self) -> Path:
        return self.root / self.data.cover_path

    @property
    def chapters_dir(self) -> Path:
        return self.root / "chapters"

    @property
    def temp_dir(self) -> Path:
        return self.root / "temp"

    @property
    def cancel_path(self) -> Path:
        return self.root / "cancel.requested"

    @property
    def lock_path(self) -> Path:
        return self.root / "lock"

    def text_path(self, chapter: JobChapter) -> Path:
        return self.root / chapter.text_path

    def save(self) -> None:
        write_json(self.job_path, self.data.to_dict())

    def status(self) -> dict[str, Any]:
        value = read_json(self.status_path, {})
        return value if isinstance(value, dict) else {}

    def update_status(self, **changes: Any) -> dict[str, Any]:
        value = self.status()
        value.update(changes)
        value["job_id"] = self.job_id
        value.setdefault("book_folder", self.data.book_folder)
        value.setdefault("chapters_total", len(self.data.chapters))
        value["updated_at"] = utc_now()
        value["heartbeat_at"] = value["updated_at"]
        write_json(self.status_path, value)
        if self.lock_path.exists():
            try:
                os.utime(self.lock_path, None)
            except OSError:
                pass
        return value

    def selection(self) -> list[str]:
        value = read_json(self.selection_path, {})
        selected = value.get("selected_chapter_ids") if isinstance(value, dict) else None
        if not isinstance(selected, list):
            return [chapter.chapter_id for chapter in self.data.chapters]
        valid = {chapter.chapter_id for chapter in self.data.chapters}
        return [str(item) for item in selected if str(item) in valid]

    def save_selection(self, chapter_ids: list[str]) -> list[str]:
        valid = {chapter.chapter_id for chapter in self.data.chapters}
        unknown = [item for item in chapter_ids if item not in valid]
        if unknown:
            raise ReviewError(f"选择中包含未知章节: {', '.join(unknown)}")
        unique = list(dict.fromkeys(chapter_ids))
        write_json(
            self.selection_path,
            {"selected_chapter_ids": unique, "updated_at": utc_now()},
        )
        return unique

    def approval(self) -> dict[str, Any]:
        value = read_json(self.approval_path, {})
        if not isinstance(value, dict):
            return {"approved_chapter_ids": [], "chapters": {}}
        value.setdefault("approved_chapter_ids", [])
        value.setdefault("chapters", {})
        return value

    def save_approval(self, value: dict[str, Any]) -> None:
        write_json(self.approval_path, value)

    def request_cancel(self) -> None:
        self.cancel_path.parent.mkdir(parents=True, exist_ok=True)
        self.cancel_path.write_text(utc_now(), encoding="utf-8")
        self.update_status(status="CANCELLED", phase="cancelled", message="已请求取消")

    def clear_cancel(self) -> None:
        self.cancel_path.unlink(missing_ok=True)

    @contextmanager
    def process_lock(self, stale_seconds: int = 120) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(
                self.lock_path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            )
        except FileExistsError as exc:
            try:
                age = time.time() - self.lock_path.stat().st_mtime
            except OSError:
                age = 0
            if age > stale_seconds:
                self.lock_path.unlink(missing_ok=True)
                descriptor = os.open(
                    self.lock_path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                )
            else:
                raise ReviewError("任务正在被另一个进程处理") from exc
        try:
            os.write(descriptor, f"{os.getpid()} {utc_now()}".encode())
            os.close(descriptor)
            yield
        finally:
            self.lock_path.unlink(missing_ok=True)


def load_job(work_root: Path, job_id: str) -> WorkJob:
    root = (work_root / job_id).resolve()
    try:
        root.relative_to(work_root.resolve())
    except ValueError as exc:
        raise ReviewError("无效任务 ID") from exc
    path = root / "job.json"
    value = read_json(path)
    if not isinstance(value, dict):
        raise ReviewError(f"任务不存在或 job.json 损坏: {job_id}")
    return WorkJob(root, JobData.from_dict(value))
