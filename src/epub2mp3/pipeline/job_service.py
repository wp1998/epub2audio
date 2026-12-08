from __future__ import annotations

import asyncio
import shutil
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..errors import ReviewError
from ..fs import (
    new_job_id,
    read_json,
    sha256_bytes,
    sha256_file,
    utc_now,
    write_bytes,
    write_json,
    write_text,
)
from ..ingest.epub import ZipLimits
from ..ingest.extract import ExtractOptions, extract_book
from ..library.id3 import (
    read_chapter_tags,
    update_chapter_book_metadata,
    update_chapter_title,
)
from ..review.approval import (
    approval_status,
    approve_chapters,
)
from ..text import char_count, preview_end, preview_start, safe_filename
from ..work.state import JobChapter, WorkJob, load_job
from .cover import generate_cover, load_cover
from .synthesis import synthesize_job


RUNNING_STATUSES = frozenset(
    {"QUEUED", "PARSING", "SYNTHESIZING", "ASSEMBLING"}
)


class JobService:
    def __init__(
        self,
        config: AppConfig,
        *,
        work_root: Path | None = None,
        library_root: Path | None = None,
    ):
        self.config = config
        self.work_root = (work_root or config.resolved_work_dir).resolve()
        self.library_root = (library_root or config.resolved_library_dir).resolve()
        self.work_root.mkdir(parents=True, exist_ok=True)
        self.library_root.mkdir(parents=True, exist_ok=True)
        self._tasks: dict[str, asyncio.Task] = {}

    @property
    def limits(self) -> ZipLimits:
        return ZipLimits(
            max_epub_mb=self.config.limits.max_epub_mb,
            max_uncompressed_mb=self.config.limits.max_uncompressed_mb,
            max_entries=self.config.limits.max_entries,
        )

    def job_dir(self, job_id: str) -> Path:
        root = (self.work_root / job_id).resolve()
        try:
            root.relative_to(self.work_root)
        except ValueError as exc:
            raise ReviewError("无效任务 ID") from exc
        return root

    def create_pending(self, source_path: Path, job_id: str | None = None) -> str:
        job_id = job_id or new_job_id()
        root = self.job_dir(job_id)
        root.mkdir(parents=True, exist_ok=True)
        write_json(
            root / "status.json",
            {
                "job_id": job_id,
                "status": "QUEUED",
                "phase": "queued",
                "progress": 0,
                "message": "任务已创建，等待解析",
                "source_path": str(Path(source_path).resolve()),
                "created_at": utc_now(),
                "updated_at": utc_now(),
                "last_error": None,
            },
        )
        return job_id

    def extract_from_source(self, job_id: str, source_path: Path) -> WorkJob:
        root = self.job_dir(job_id)
        root.mkdir(parents=True, exist_ok=True)
        write_json(
            root / "status.json",
            {
                "job_id": job_id,
                "status": "PARSING",
                "phase": "parsing",
                "progress": 5,
                "message": "正在解析 EPUB",
                "source_path": str(source_path.resolve()),
                "created_at": utc_now(),
                "updated_at": utc_now(),
                "last_error": None,
            },
        )
        try:
            source = Path(source_path)
            source_hash = sha256_file(source)
            options = ExtractOptions(
                include_image_alt=True,
                skip_footnotes=True,
                skip_endnotes=True,
                skip_annotations=True,
                normalize_unicode=True,
            )
            book = extract_book(source, self.limits, options)
            write_json(
                root / "status.json",
                {
                    **read_json(root / "status.json", {}),
                    "phase": "cover",
                    "progress": 45,
                    "message": "正在提取或生成封面",
                    "updated_at": utc_now(),
                },
            )
            cover, cover_warnings = load_cover(
                source,
                self.config.cover,
                book.title,
                book.author,
                self.limits,
            )
            if cover_warnings:
                book = replace(
                    book,
                    warnings=tuple(
                        dict.fromkeys([*book.warnings, *cover_warnings])
                    ),
                )
            write_json(
                root / "status.json",
                {
                    **read_json(root / "status.json", {}),
                    "phase": "writing_text",
                    "progress": 65,
                    "message": "正在写入分章 TXT 和过滤报告",
                    "updated_at": utc_now(),
                },
            )
            book_folder = self._choose_book_folder(book.title, source_hash)
            from ..review.writer import write_review_files

            job = write_review_files(
                self.work_root,
                job_id,
                source,
                source_hash,
                book,
                cover.data,
                cover.source,
                sha256_bytes(cover.data),
                book_folder,
            )
            return job
        except Exception as exc:
            write_json(
                root / "status.json",
                {
                    **read_json(root / "status.json", {}),
                    "job_id": job_id,
                    "status": "FAILED",
                    "phase": "failed",
                    "progress": 0,
                    "message": f"解析失败: {exc}",
                    "last_error": str(exc),
                    "updated_at": utc_now(),
                },
            )
            raise

    def extract(self, source_path: Path) -> WorkJob:
        job_id = self.create_pending(source_path)
        return self.extract_from_source(job_id, source_path)

    async def extract_async(self, job_id: str, source_path: Path) -> WorkJob:
        return await asyncio.to_thread(self.extract_from_source, job_id, source_path)

    def start_extraction(
        self,
        job_id: str,
        source_path: Path,
    ) -> None:
        existing = self._tasks.get(job_id)
        if existing and not existing.done():
            raise ReviewError("任务已经在运行")

        async def runner() -> None:
            try:
                await self.extract_async(job_id, source_path)
            except Exception:
                pass
            finally:
                self._tasks.pop(job_id, None)

        self._tasks[job_id] = asyncio.create_task(runner())

    def _choose_book_folder(self, title: str, source_hash: str) -> str:
        base = safe_filename(title, "未命名图书", 100)
        candidate = self.library_root / base
        if not candidate.exists():
            return base
        mp3s = list(candidate.glob("*.mp3"))
        if not mp3s:
            return base
        try:
            first = read_chapter_tags(mp3s[0])
        except Exception:
            return f"{base}-{source_hash[:8]}"
        if first.album == title:
            return base
        return f"{base}-{source_hash[:8]}"

    def _choose_updated_book_folder(self, job: WorkJob, title: str) -> str:
        base = safe_filename(title, "未命名图书", 100)
        current = (self.library_root / job.data.book_folder).resolve()
        candidate = (self.library_root / base).resolve()
        if candidate == current or not candidate.exists():
            return candidate.name
        digest = job.data.source_sha256[:8] or job.job_id[-8:]
        suffixed = (self.library_root / f"{base}-{digest}").resolve()
        candidate = suffixed
        counter = 2
        while candidate.exists() and candidate != current:
            candidate = (
                self.library_root / f"{base}-{digest}-{counter}"
            ).resolve()
            counter += 1
        return candidate.name

    def update_book(
        self,
        job: WorkJob,
        title: str,
        author: str,
    ) -> dict[str, Any]:
        title = title.strip()
        if not title:
            raise ReviewError("有声书名称不能为空")
        author = author.strip() or "作者未知"
        with job.process_lock():
            source_folder = (self.library_root / job.data.book_folder).resolve()
            new_folder_name = self._choose_updated_book_folder(job, title)
            target_folder = (self.library_root / new_folder_name).resolve()
            moved = False
            if source_folder.exists() and source_folder != target_folder:
                target_folder.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source_folder), str(target_folder))
                moved = True
            try:
                source = Path(job.data.source_path)
                if source.is_file():
                    cover, cover_warnings = load_cover(
                        source,
                        self.config.cover,
                        title,
                        author,
                        self.limits,
                    )
                else:
                    cover = generate_cover(
                        title,
                        author,
                        self.config.cover,
                        reason="源 EPUB 不可用，已重新生成封面",
                    )
                    cover_warnings = [
                        "源 EPUB 不可用，已根据新书名和作者重新生成封面"
                    ]
                updated_mp3 = 0
                if target_folder.is_dir():
                    for path in sorted(target_folder.glob("*.mp3")):
                        update_chapter_book_metadata(
                            path,
                            album=title,
                            author=author,
                            cover=cover.data,
                        )
                        updated_mp3 += 1
                cover_sha256 = sha256_bytes(cover.data)
                write_bytes(job.cover_path, cover.data)
                write_json(
                    job.cover_path.with_name("cover.json"),
                    {
                        "source": cover.source,
                        "title": title,
                        "author": author,
                        "size_bytes": len(cover.data),
                        "width": cover.width,
                        "height": cover.height,
                        "sha256": cover_sha256,
                        "generated_at": utc_now(),
                    },
                )
            except Exception:
                if moved and target_folder.exists() and not source_folder.exists():
                    shutil.move(str(target_folder), str(source_folder))
                raise

            job.data.title = title
            job.data.author = author
            job.data.book_folder = target_folder.name
            job.data.cover_source = cover.source
            job.data.cover_sha256 = cover_sha256
            job.data.warnings = list(
                dict.fromkeys([*job.data.warnings, *cover_warnings])
            )
            job.save()
            job.update_status(
                status=job.status().get("status"),
                message="图书名称、作者、封面和音频标签已更新",
                book_title=title,
                book_author=author,
                book_folder=job.data.book_folder,
                cover_source=cover.source,
                cover_sha256=cover_sha256,
                warnings=job.data.warnings,
                last_error=None,
            )
            status = job.status()
            status.pop("result", None)
            if status.get("status") == "COMPLETED" and target_folder.is_dir():
                from ..library.validate import verify_album
                from .audio import ffmpeg_path

                report = verify_album(
                    target_folder,
                    self.config.verify,
                    max_width=self.config.cover.max_width,
                    max_height=self.config.cover.max_height,
                    ffmpeg_path=ffmpeg_path(),
                    decode_check=False,
                )
                status["result"] = report.to_dict()
            status["updated_at"] = utc_now()
            status["heartbeat_at"] = status["updated_at"]
            write_json(job.status_path, status)
            return {
                "book": {
                    "title": job.data.title,
                    "author": job.data.author,
                    "book_folder": job.data.book_folder,
                    "cover_source": job.data.cover_source,
                },
                "updated_mp3": updated_mp3,
                "status": status,
            }

    def _safe_delete_target(
        self,
        path: Path,
        root: Path,
        label: str,
    ) -> Path:
        resolved_root = root.resolve()
        resolved_path = path.resolve()
        if resolved_path == resolved_root:
            raise ReviewError(f"{label}路径不合法，拒绝删除根目录")
        try:
            resolved_path.relative_to(resolved_root)
        except ValueError as exc:
            raise ReviewError(f"{label}位于允许目录之外，拒绝删除") from exc
        return resolved_path

    def delete_job(
        self,
        job_id: str,
    ) -> dict[str, Any]:
        job = self.load(job_id)
        status = str(job.status().get("status", ""))
        if status in RUNNING_STATUSES:
            raise ReviewError("任务正在处理，请先取消并等待停止后再删除")
        running = self._tasks.get(job_id)
        if running is not None and not running.done():
            raise ReviewError("任务正在转换，请先取消并等待停止后再删除")
        if job.lock_path.exists():
            try:
                lock_age = time.time() - job.lock_path.stat().st_mtime
            except OSError:
                lock_age = 0
            if lock_age <= 120:
                raise ReviewError("任务正在被另一个进程处理，暂时不能删除")

        work_path = self._safe_delete_target(
            job.root,
            self.work_root,
            "任务工作目录",
        )
        upload_path = self._safe_delete_target(
            self.config.uploads_dir / job_id,
            self.config.uploads_dir,
            "上传目录",
        )
        deleted: list[str] = []
        if upload_path.exists():
            shutil.rmtree(upload_path)
            deleted.append(str(upload_path))
        if work_path.exists():
            shutil.rmtree(work_path)
            deleted.append(str(work_path))
        self._tasks.pop(job_id, None)
        return {
            "job_id": job_id,
            "deleted_paths": deleted,
            "book_folder": job.data.book_folder,
            "library_preserved": True,
        }

    def load(self, job_id: str) -> WorkJob:
        return load_job(self.work_root, job_id)

    def inspect(self, source_path: Path) -> dict[str, Any]:
        book = extract_book(source_path, self.limits)
        cover, cover_warnings = load_cover(
            source_path,
            self.config.cover,
            book.title,
            book.author,
            self.limits,
        )
        return {
            "title": book.title,
            "author": book.author,
            "language": book.language,
            "identifier": book.identifier,
            "chapters": len(book.chapters),
            "chars": sum(chapter.char_count for chapter in book.chapters),
            "cover_source": cover.source,
            "cover_width": cover.width,
            "cover_height": cover.height,
            "warnings": list(dict.fromkeys([*book.warnings, *cover_warnings])),
            "chapter_list": [
                {
                    "track": chapter.index,
                    "title": chapter.title,
                    "chars": chapter.char_count,
                    "preview_start": chapter.preview_start(
                        self.config.review.preview_chars
                    ),
                    "preview_end": chapter.preview_end(
                        self.config.review.preview_chars
                    ),
                    "removed_notes": len(chapter.removed_annotations),
                }
                for chapter in book.chapters
            ],
        }

    def list_jobs(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        if not self.work_root.exists():
            return result
        for directory in self.work_root.iterdir():
            if not directory.is_dir():
                continue
            status = read_json(directory / "status.json", {})
            if not isinstance(status, dict):
                continue
            try:
                job = self.load(directory.name)
            except ReviewError:
                job = None
            if job is not None:
                status = {
                    **status,
                    "book": {
                        "title": job.data.title,
                        "author": job.data.author,
                        "chapters": len(job.data.chapters),
                        "book_folder": job.data.book_folder,
                    },
                }
            result.append(status)
        result.sort(
            key=lambda item: str(item.get("updated_at", "")),
            reverse=True,
        )
        return result

    def status(self, job_id: str) -> dict[str, Any]:
        root = self.job_dir(job_id)
        status = read_json(root / "status.json")
        if not isinstance(status, dict):
            raise ReviewError(f"任务不存在: {job_id}")
        if (root / "job.json").is_file():
            job = self.load(job_id)
            status.setdefault("selection", job.selection())
            status.setdefault(
                "selection_count", len(job.selection())
            )
        return status

    def chapters(self, job: WorkJob) -> list[dict[str, Any]]:
        selected = set(job.selection())
        warnings_by_track: dict[int, str] = {}
        status = job.status()
        verification = status.get("result")
        if isinstance(verification, dict):
            for item in verification.get("chapters", []):
                if isinstance(item, dict) and item.get("track") is not None:
                    warning = item.get("size_warning")
                    if warning:
                        warnings_by_track[int(item["track"])] = str(warning)
        mp3_by_track: dict[int, dict[str, Any]] = {}
        folder = self.library_root / job.data.book_folder
        if folder.is_dir():
            for path in folder.glob("*.mp3"):
                try:
                    tags = read_chapter_tags(path)
                except Exception:
                    continue
                if tags.track is None:
                    continue
                mp3_by_track[tags.track] = {
                    "file": path.name,
                    "duration_ms": tags.duration_ms,
                    "size_bytes": tags.size_bytes,
                    "size_warning": warnings_by_track.get(tags.track),
                }
        result: list[dict[str, Any]] = []
        for chapter in job.data.chapters:
            path = job.text_path(chapter)
            text = path.read_text(encoding="utf-8") if path.is_file() else ""
            mp3 = mp3_by_track.get(chapter.track)
            result.append(
                {
                    "chapter_id": chapter.chapter_id,
                    "track": chapter.track,
                    "total": chapter.total,
                    "title": chapter.title,
                    "char_count": char_count(text),
                    "preview_start": preview_start(
                        text, self.config.review.preview_chars
                    ),
                    "preview_end": preview_end(
                        text, self.config.review.preview_chars
                    ),
                    "selected": chapter.chapter_id in selected,
                    "approval_status": approval_status(job, chapter),
                    "removed_notes": chapter.removed_notes,
                    "mp3": mp3,
                }
            )
        return result

    def chapter_detail(self, job: WorkJob, chapter_id: str) -> dict[str, Any]:
        chapter = job.data.chapter(chapter_id)
        path = job.text_path(chapter)
        if not path.is_file():
            raise ReviewError(f"章节 TXT 缺失: {chapter.text_path}")
        data = path.read_bytes()
        text = data.decode("utf-8")
        report_path = job.root / "reports" / "removed-notes.txt"
        report_text = (
            report_path.read_text(encoding="utf-8")
            if report_path.is_file()
            else ""
        )
        return {
            "chapter_id": chapter.chapter_id,
            "track": chapter.track,
            "title": chapter.title,
            "text": text,
            "base_sha256": sha256_bytes(data),
            "char_count": char_count(text),
            "preview_start": preview_start(
                text, self.config.review.preview_chars
            ),
            "preview_end": preview_end(text, self.config.review.preview_chars),
            "approval_status": approval_status(job, chapter),
            "removed_notes_report": report_text,
        }

    def save_chapter(
        self,
        job: WorkJob,
        chapter_id: str,
        text: str,
        base_sha256: str,
        title: str | None = None,
    ) -> dict[str, Any]:
        if job.status().get("status") == "COMPLETED":
            raise ReviewError("有声书已完成，章节内容只能查看")
        chapter = job.data.chapter(chapter_id)
        path = job.text_path(chapter)
        if not path.is_file():
            raise ReviewError(f"章节 TXT 缺失: {chapter.text_path}")
        current_hash = sha256_bytes(path.read_bytes())
        if current_hash != base_sha256:
            raise ReviewError("章节已被其他页面修改，请重新加载后再保存")
        if len(text) > self.config.limits.max_chars:
            raise ReviewError(
                f"章节文本超过 {self.config.limits.max_chars} 字符限制"
            )
        if not text.strip():
            raise ReviewError("章节文本不能为空")
        new_title = chapter.title if title is None else title.strip()
        if not new_title:
            raise ReviewError("章节名称不能为空")
        new_text = text.rstrip() + "\n"
        text_changed = new_text.encode("utf-8") != path.read_bytes()
        title_changed = new_title != chapter.title
        if text_changed:
            write_text(path, new_text)
        expanded = replace(
            chapter,
            title=new_title,
            char_count=char_count(text),
        )
        for index, item in enumerate(job.data.chapters):
            if item.chapter_id == chapter_id:
                job.data.chapters[index] = expanded
                break
        job.save()
        if text_changed:
            from ..review.approval import invalidate_chapter

            invalidate_chapter(job, chapter_id)
        if title_changed:
            self._sync_chapter_title(job, chapter, new_title)
            job.update_status(
                message=(
                    "章节名称与文本已保存"
                    if text_changed
                    else "章节名称已保存"
                )
            )
            self._refresh_completed_result(job)
        return self.chapter_detail(job, chapter_id)

    def _sync_chapter_title(
        self,
        job: WorkJob,
        chapter: JobChapter,
        title: str,
    ) -> str | None:
        folder = self.library_root / job.data.book_folder
        if not folder.is_dir():
            return None
        source: Path | None = None
        for path in folder.glob("*.mp3"):
            try:
                tags = read_chapter_tags(path)
            except Exception:
                continue
            if tags.track == chapter.track and tags.album == job.data.title:
                source = path
                break
        if source is None:
            return None
        base = f"{chapter.track:02d}-{safe_filename(title, 'chapter', 70)}"
        target = source.with_name(f"{base}.mp3")
        counter = 2
        while target.exists() and target != source:
            target = source.with_name(f"{base}-{counter}.mp3")
            counter += 1
        renamed = target != source
        if renamed:
            source.replace(target)
        try:
            update_chapter_title(target, title)
        except Exception:
            if renamed and target.exists() and not source.exists():
                target.replace(source)
            raise
        return target.name

    def _refresh_completed_result(self, job: WorkJob) -> None:
        status = job.status()
        status.pop("result", None)
        folder = self.library_root / job.data.book_folder
        if status.get("status") == "COMPLETED" and folder.is_dir():
            from ..library.validate import verify_album
            from .audio import ffmpeg_path

            report = verify_album(
                folder,
                self.config.verify,
                max_width=self.config.cover.max_width,
                max_height=self.config.cover.max_height,
                ffmpeg_path=ffmpeg_path(),
                decode_check=False,
            )
            status["result"] = report.to_dict()
        status["updated_at"] = utc_now()
        status["heartbeat_at"] = status["updated_at"]
        write_json(job.status_path, status)

    def set_selection(self, job: WorkJob, chapter_ids: list[str]) -> list[str]:
        if job.status().get("status") == "COMPLETED":
            raise ReviewError("有声书已完成，章节选择不可修改")
        selected = job.save_selection(chapter_ids)
        job.update_status(
            chapters_selected=len(selected),
            selection=selected,
            selection_count=len(selected),
            message=(
                f"已选择 {len(selected)}/{len(job.data.chapters)} 章"
                if selected
                else "未选择任何章节"
            ),
        )
        return selected

    def approve(
        self,
        job: WorkJob,
        chapter_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        selected = chapter_ids if chapter_ids is not None else job.selection()
        if not selected:
            raise ReviewError("没有选择要确认的章节")
        approve_chapters(job, selected)
        return {
            "approved_chapter_ids": selected,
            "selection": job.selection(),
            "status": job.status(),
        }

    def approve_chapter(self, job: WorkJob, chapter_id: str) -> dict[str, Any]:
        return self.approve(job, [chapter_id])

    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self.load(job_id)
        job.request_cancel()
        return job.status()

    async def synthesize(
        self,
        job_id: str,
        **kwargs,
    ) -> dict[str, Any]:
        job = self.load(job_id)
        return await synthesize_job(
            job,
            self.config,
            library_dir=self.library_root,
            **kwargs,
        )

    def start_background(
        self,
        job_id: str,
        resume: bool = False,
        **kwargs,
    ) -> None:
        existing = self._tasks.get(job_id)
        if existing and not existing.done():
            raise ReviewError("任务已经在运行")

        async def runner() -> None:
            try:
                if resume:
                    await self.resume(job_id, **kwargs)
                else:
                    await self.synthesize(job_id, **kwargs)
            except Exception:
                pass
            finally:
                self._tasks.pop(job_id, None)

        self._tasks[job_id] = asyncio.create_task(runner())

    async def resume(
        self,
        job_id: str,
        **overrides,
    ) -> dict[str, Any]:
        job = self.load(job_id)
        status = job.status()
        if status.get("status") == "COMPLETED":
            return status
        job.clear_cancel()
        settings = {
            "provider": status.get("provider"),
            "voice": status.get("voice"),
            "speed": status.get("speed"),
            "max_chars": status.get("max_chars_per_segment"),
        }
        settings.update(
            {key: value for key, value in overrides.items() if value is not None}
        )
        return await self.synthesize(job_id, **settings)

    def result(self, job_id: str) -> dict[str, Any]:
        job = self.load(job_id)
        status = job.status()
        result = status.get("result")
        if isinstance(result, dict):
            return result
        folder = self.library_root / job.data.book_folder
        from ..library.validate import verify_album
        from .audio import ffmpeg_path

        report = verify_album(
            folder,
            self.config.verify,
            max_width=self.config.cover.max_width,
            max_height=self.config.cover.max_height,
            ffmpeg_path=ffmpeg_path(),
            decode_check=True,
        )
        return report.to_dict()
