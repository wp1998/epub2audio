from __future__ import annotations

from pathlib import Path

from ..fs import utc_now, write_json, write_text
from ..models import ExtractedBook
from ..text import safe_filename
from ..work.state import JobChapter, JobData, WorkJob


def chapter_filename(chapter) -> str:
    return f"{chapter.index:03d}-{safe_filename(chapter.title, 'chapter')}.txt"


def write_review_files(
    work_root: Path,
    job_id: str,
    source_path: Path,
    source_sha256: str,
    book: ExtractedBook,
    cover_bytes: bytes,
    cover_source: str,
    cover_sha256: str,
    book_folder: str,
) -> WorkJob:
    root = work_root / job_id
    text_dir = root / "text"
    report_dir = root / "reports"
    cover_dir = root / "cover"
    text_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    cover_dir.mkdir(parents=True, exist_ok=True)
    records: list[JobChapter] = []
    index_lines = [
        "章节号\t章节标题\t字数\t文本文件",
    ]
    report_lines = [
        "EPUB 注释与不可朗读内容过滤报告",
        "",
    ]
    total = len(book.chapters)
    for chapter in book.chapters:
        filename = chapter_filename(chapter)
        relative = Path("text") / filename
        path = root / relative
        text = chapter.text.strip() + "\n"
        write_text(path, text)
        records.append(
            JobChapter(
                chapter_id=chapter.chapter_id,
                track=chapter.index,
                total=total,
                title=chapter.title,
                spine_href=chapter.spine_href,
                text_path=relative.as_posix(),
                char_count=chapter.char_count,
                removed_notes=len(chapter.removed_annotations),
            )
        )
        index_lines.append(
            f"{chapter.chapter_id}\t{chapter.title}\t{chapter.char_count}\t{relative.as_posix()}"
        )
        if chapter.removed_annotations:
            report_lines.append(f"[{chapter.chapter_id}] {chapter.title} ({chapter.spine_href})")
            for annotation in chapter.removed_annotations:
                report_lines.append(
                    f"  - {annotation.kind}: {annotation.text} ({annotation.reason})"
                )
            report_lines.append("")
    write_text(text_dir / "index.txt", "\n".join(index_lines) + "\n")
    write_text(
        report_dir / "removed-notes.txt",
        "\n".join(report_lines).rstrip() + "\n",
    )
    cover_path = cover_dir / "cover.jpg"
    cover_path.write_bytes(cover_bytes)
    write_json(
        cover_dir / "cover.json",
        {
            "source": cover_source,
            "title": book.title,
            "author": book.author,
            "size_bytes": len(cover_bytes),
            "sha256": cover_sha256,
            "generated_at": utc_now(),
        },
    )
    data = JobData(
        job_id=job_id,
        created_at=utc_now(),
        source_path=str(source_path.resolve()),
        source_sha256=source_sha256,
        title=book.title,
        author=book.author,
        language=book.language,
        identifier=book.identifier,
        book_folder=book_folder,
        chapters=records,
        cover_path="cover/cover.jpg",
        cover_source=cover_source,
        cover_sha256=cover_sha256,
        warnings=list(book.warnings),
    )
    job = WorkJob(root, data)
    job.save()
    job.save_selection([chapter.chapter_id for chapter in records])
    job.update_status(
        status="AWAITING_REVIEW",
        phase="awaiting_review",
        progress=100,
        message="分章 TXT 已生成，等待确认",
        review_status="pending",
        chapters_total=total,
        chapters_selected=total,
        chapters_done=0,
        segments_done=0,
        segments_total=0,
        removed_notes=sum(len(item.removed_annotations) for item in book.chapters),
        cover_source=cover_source,
        cover_sha256=cover_sha256,
        warnings=list(book.warnings),
        last_error=None,
    )
    return job
