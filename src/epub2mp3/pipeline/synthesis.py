from __future__ import annotations

import asyncio
import os
import secrets
import shutil
from dataclasses import replace
from pathlib import Path

from ..config import AppConfig, TtsConfig
from ..errors import ApprovalRequired, AudioError, CancelledError, SynthesisError
from ..fs import sha256_file, sha256_text, utc_now, write_json
from ..ingest.segment import segment_text
from ..library.id3 import read_chapter_tags, write_chapter_metadata
from ..library.validate import verify_album
from ..providers.base import SynthesisRequest
from ..providers.registry import create_provider
from ..review.approval import validate_selected_approved
from ..text import char_count, safe_filename
from ..work.state import JobChapter, WorkJob
from .audio import assemble_chapter, ffmpeg_path


def _effective_tts(
    config: TtsConfig,
    provider: str | None,
    voice: str | None,
    speed: float | None,
    max_chars: int | None,
) -> TtsConfig:
    result = replace(
        config,
        provider=provider or config.provider,
        voice=voice or config.voice,
        speed=config.speed if speed is None else speed,
        max_chars_per_segment=(
            config.max_chars_per_segment if max_chars is None else max_chars
        ),
    )
    if not 1 <= result.max_chars_per_segment <= 1000:
        raise SynthesisError("单批 TTS 字符数必须在 1..1000 之间")
    if result.speed <= 0:
        raise SynthesisError("TTS 语速必须大于 0")
    return result


def _cache_key(tts: TtsConfig, text: str) -> str:
    material = (
        f"{tts.provider}\0{tts.voice}\0{tts.model}\0"
        f"{tts.speed:.6f}\0{text}"
    )
    return sha256_text(material)


def _done_valid(marker: Path, media: Path) -> bool:
    if not marker.is_file() or not media.is_file() or media.stat().st_size == 0:
        return False
    import json

    try:
        value = json.loads(marker.read_text(encoding="utf-8"))
    except Exception:
        return False
    return (
        isinstance(value, dict)
        and value.get("size") == media.stat().st_size
        and value.get("sha256") == sha256_file(media)
    )


def _target_for_chapter(
    folder: Path, chapter: JobChapter, job: WorkJob, author: str
) -> tuple[Path, bool]:
    target_name = (
        f"{chapter.track:02d}-{safe_filename(chapter.title, 'chapter', 70)}.mp3"
    )
    target = folder / target_name
    if folder.exists():
        for candidate in folder.glob("*.mp3"):
            try:
                tags = read_chapter_tags(candidate)
            except Exception:
                continue
            if tags.track != chapter.track or tags.album != job.data.title:
                continue
            same = (
                tags.title == chapter.title
                and (tags.author or tags.album_artist) == author
                and tags.cover_sha256 == job.data.cover_sha256
                and tags.duration_ms > 0
            )
            return candidate, same
    return target, False


class SynthesisRunner:
    def __init__(
        self,
        job: WorkJob,
        config: AppConfig,
        *,
        provider: str | None = None,
        voice: str | None = None,
        speed: float | None = None,
        max_chars: int | None = None,
        library_dir: Path | None = None,
    ):
        self.job = job
        self.config = config
        self.tts = _effective_tts(
            config.tts, provider, voice, speed, max_chars
        )
        self.provider = create_provider(self.tts.provider, self.tts)
        self.max_chars = min(
            self.tts.max_chars_per_segment, self.provider.max_chars, 1000
        )
        self.library_dir = (library_dir or config.resolved_library_dir).resolve()
        self.author = job.data.author.strip() or "作者未知"
        self._progress_lock = asyncio.Lock()
        self._chapters_done = 0
        self._segments_done = 0
        self._segments_total = 0
        self._chars_processed = 0
        self._chars_total = 0

    def _check_cancel(self) -> None:
        if self.job.cancel_path.exists():
            raise CancelledError("任务已取消")

    async def _progress(self, **changes) -> None:
        async with self._progress_lock:
            self.job.update_status(**changes)

    async def _segment_one(
        self,
        chapter: JobChapter,
        sequence: int,
        text: str,
        chapter_dir: Path,
        semaphore: asyncio.Semaphore,
    ) -> Path:
        async with semaphore:
            self._check_cancel()
            segments_dir = chapter_dir / "segments"
            segments_dir.mkdir(parents=True, exist_ok=True)
            media = segments_dir / f"{sequence:04d}.mp3"
            marker = segments_dir / f"{sequence:04d}.done"
            if _done_valid(marker, media):
                return media
            cache_key = _cache_key(self.tts, text)
            cache_path = self.config.cache.directory / f"{cache_key}.mp3"
            if self.config.cache.enabled and cache_path.is_file() and cache_path.stat().st_size:
                temp_segment = segments_dir / f".{sequence:04d}.{secrets.token_hex(3)}.mp3"
                shutil.copyfile(cache_path, temp_segment)
                os.replace(temp_segment, media)
            else:
                temp_audio = (
                    self.job.temp_dir
                    / chapter.chapter_id
                    / f"{sequence:04d}-{secrets.token_hex(3)}.mp3"
                )
                temp_audio.parent.mkdir(parents=True, exist_ok=True)
                last_error: Exception | None = None
                for attempt in range(1, self.tts.max_retries + 1):
                    self._check_cancel()
                    try:
                        await self.provider.synthesize(
                            SynthesisRequest(
                                text=text,
                                voice=self.tts.voice,
                                model=self.tts.model or None,
                                speed=self.tts.speed,
                                output_path=temp_audio,
                            )
                        )
                        last_error = None
                        break
                    except CancelledError:
                        raise
                    except Exception as exc:
                        last_error = exc
                        if attempt < self.tts.max_retries:
                            await asyncio.sleep(min(6.0, 0.75 * (2 ** (attempt - 1))))
                if last_error is not None:
                    raise SynthesisError(
                        f"章节 {chapter.chapter_id} 第 {sequence + 1} 段合成失败: "
                        f"{last_error}"
                    ) from last_error
                if not temp_audio.is_file() or temp_audio.stat().st_size == 0:
                    raise SynthesisError(
                        f"章节 {chapter.chapter_id} 第 {sequence + 1} 段没有生成音频"
                    )
                if self.config.cache.enabled:
                    self.config.cache.directory.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(temp_audio, cache_path)
                shutil.copyfile(temp_audio, media)
                temp_audio.unlink(missing_ok=True)
            write_json(
                marker,
                {
                    "size": media.stat().st_size,
                    "sha256": sha256_file(media),
                    "cache_key": cache_key,
                    "created_at": utc_now(),
                },
            )
            async with self._progress_lock:
                self._segments_done += 1
                self._chars_processed += len(text)
                self.job.update_status(
                    segments_done=self._segments_done,
                    segments_total=self._segments_total,
                    chars_processed=self._chars_processed,
                    chars_total=self._chars_total,
                    phases_completed=["parsing", "review"],
                    message=(
                        f"正在合成章节 {chapter.chapter_id}，"
                        f"片段 {self._segments_done}/{self._segments_total}"
                    ),
                )
            return media

    async def run(self) -> dict:
        with self.job.process_lock():
            return await self._run_locked()

    async def _run_locked(self) -> dict:
        selected = self.job.selection()
        chapters = validate_selected_approved(self.job, selected)
        if not chapters:
            raise ApprovalRequired("没有选择任何章节")
        texts: dict[str, str] = {}
        segments_by_chapter: dict[str, list] = {}
        for chapter in chapters:
            text = self.job.text_path(chapter).read_text(encoding="utf-8")
            texts[chapter.chapter_id] = text
            segments = segment_text(text, self.max_chars)
            if not segments:
                raise SynthesisError(f"章节 {chapter.chapter_id} 没有可合成文本")
            segments_by_chapter[chapter.chapter_id] = segments
        self._segments_total = sum(
            len(segments) for segments in segments_by_chapter.values()
        )
        self._chars_total = sum(char_count(text) for text in texts.values())
        self.job.clear_cancel()
        self.job.update_status(
            status="SYNTHESIZING",
            phase="synthesizing",
            progress=5,
            review_status="approved",
            chapters_selected=len(chapters),
            chapters_done=0,
            chapters_failed=0,
            segments_done=0,
            segments_total=self._segments_total,
            chars_total=self._chars_total,
            chars_processed=0,
            provider=self.tts.provider,
            voice=self.tts.voice,
            speed=self.tts.speed,
            max_chars_per_segment=self.max_chars,
            phases_completed=["parsing", "review"],
            message="开始合成所选章节",
            last_error=None,
            started_at=utc_now(),
        )
        folder = (self.library_dir / self.job.data.book_folder).resolve()
        try:
            folder.relative_to(self.library_dir)
        except ValueError as exc:
            raise AudioError("图书输出目录越界") from exc
        folder.mkdir(parents=True, exist_ok=True)
        cover = self.job.cover_path.read_bytes()
        semaphore = asyncio.Semaphore(self.tts.concurrency)
        try:
            for chapter in chapters:
                self._check_cancel()
                target, can_skip = _target_for_chapter(
                    folder, chapter, self.job, self.author
                )
                if can_skip:
                    self._chapters_done += 1
                    self.job.update_status(
                        chapters_done=self._chapters_done,
                        progress=max(
                            5,
                            int(90 * self._chapters_done / len(chapters)),
                        ),
                        message=f"章节 {chapter.chapter_id} 已存在且校验通过，跳过",
                    )
                    continue
                chapter_dir = self.job.chapters_dir / chapter.chapter_id
                chapter_dir.mkdir(parents=True, exist_ok=True)
                segments = segments_by_chapter[chapter.chapter_id]
                tasks = [
                    self._segment_one(
                        chapter,
                        segment.index,
                        segment.text,
                        chapter_dir,
                        semaphore,
                    )
                    for segment in segments
                ]
                segment_paths = await asyncio.gather(*tasks)
                self._check_cancel()
                self.job.update_status(
                    phase="assembling",
                    message=f"正在拼装章节 {chapter.chapter_id}",
                )
                assembled = chapter_dir / "assembled.mp3"
                await asyncio.to_thread(
                    assemble_chapter,
                    list(segment_paths),
                    assembled,
                    self.config.audio,
                    chapter_dir / "audio",
                )
                write_chapter_metadata(
                    assembled,
                    album=self.job.data.title,
                    title=chapter.title,
                    author=self.author,
                    track=chapter.track,
                    total=chapter.total,
                    cover=cover,
                    char_count=char_count(texts[chapter.chapter_id]),
                    language=self.job.data.language or self.config.tts.language,
                    speed=self.tts.speed,
                    source_name=Path(self.job.data.source_path).name,
                    job_id=self.job.job_id,
                    bitrate_kbps=self.config.audio.bitrate_kbps,
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(assembled, target)
                self._chapters_done += 1
                self.job.update_status(
                    status="SYNTHESIZING",
                    phase="synthesizing",
                    chapters_done=self._chapters_done,
                    progress=max(
                        5, int(90 * self._chapters_done / len(chapters))
                    ),
                    phases_completed=["parsing", "review"],
                    message=f"已完成章节 {chapter.track}/{chapter.total}",
                )
            self.job.update_status(
                status="ASSEMBLING",
                phase="verifying",
                progress=95,
                phases_completed=[
                    "parsing",
                    "review",
                    "synthesizing",
                    "assembling",
                ],
                message="正在校验专辑与 MP3 体积",
            )
            report = await asyncio.to_thread(
                verify_album,
                folder,
                self.config.verify,
                max_width=self.config.cover.max_width,
                max_height=self.config.cover.max_height,
                ffmpeg_path=ffmpeg_path(),
                decode_check=True,
            )
            if report.errors:
                raise AudioError("专辑校验失败: " + "；".join(report.errors))
            self.job.update_status(
                status="COMPLETED",
                phase="completed",
                progress=100,
                chapters_done=self._chapters_done,
                phases_completed=[
                    "parsing",
                    "review",
                    "synthesizing",
                    "assembling",
                    "verifying",
                ],
                message=(
                    f"转换完成：{len(chapters)}/{len(self.job.data.chapters)} 章"
                    + (f"，{len(report.warnings)} 条警告" if report.warnings else "")
                ),
                result=report.to_dict(),
                completed_at=utc_now(),
                last_error=None,
            )
            return report.to_dict()
        except CancelledError:
            self.job.update_status(
                status="CANCELLED",
                phase="cancelled",
                progress=0,
                message="任务已取消，已完成章节和片段已保留",
            )
            raise
        except Exception as exc:
            self.job.update_status(
                status="FAILED",
                phase="failed",
                last_error=str(exc),
                message=f"转换失败: {exc}",
            )
            raise


async def synthesize_job(
    job: WorkJob,
    config: AppConfig,
    **kwargs,
) -> dict:
    return await SynthesisRunner(job, config, **kwargs).run()
