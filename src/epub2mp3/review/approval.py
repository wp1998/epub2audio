from __future__ import annotations

from dataclasses import replace

from ..errors import ApprovalRequired, ReviewError
from ..fs import sha256_bytes, utc_now
from ..work.state import JobChapter, WorkJob


def chapter_sha256(job: WorkJob, chapter: JobChapter) -> str:
    path = job.text_path(chapter)
    if not path.is_file():
        raise ReviewError(f"章节 TXT 缺失: {chapter.text_path}")
    return sha256_bytes(path.read_bytes())


def chapter_char_count(job: WorkJob, chapter: JobChapter) -> int:
    path = job.text_path(chapter)
    if not path.is_file():
        raise ReviewError(f"章节 TXT 缺失: {chapter.text_path}")
    from ..text import char_count

    return char_count(path.read_text(encoding="utf-8"))


def approve_chapters(job: WorkJob, chapter_ids: list[str]) -> dict:
    if not chapter_ids:
        raise ReviewError("没有要确认的章节")
    known = {chapter.chapter_id: chapter for chapter in job.data.chapters}
    approval = job.approval()
    records = approval.setdefault("chapters", {})
    now = utc_now()
    for chapter_id in chapter_ids:
        chapter = known.get(chapter_id)
        if chapter is None:
            raise ReviewError(f"未知章节: {chapter_id}")
        digest = chapter_sha256(job, chapter)
        chars = chapter_char_count(job, chapter)
        records[chapter_id] = {
            "text_sha256": digest,
            "char_count": chars,
            "approved_at": now,
        }
        chapter = replace(chapter, char_count=chars)
        for index, item in enumerate(job.data.chapters):
            if item.chapter_id == chapter_id:
                job.data.chapters[index] = chapter
                break
    approved_ids = {
        str(item) for item in approval.get("approved_chapter_ids", [])
    }
    approved_ids.update(chapter_ids)
    ordered = [
        chapter.chapter_id
        for chapter in job.data.chapters
        if chapter.chapter_id in approved_ids
    ]
    approval["approved_chapter_ids"] = ordered
    approval["approved_at"] = now
    job.save()
    job.save_approval(approval)
    selected = job.selection()
    if selected and all(item in approved_ids for item in selected):
        job.update_status(
            status="APPROVED",
            phase="approved",
            review_status="approved",
            approved_at=now,
            message="所选章节已确认，可以开始合成",
        )
    return approval


def validate_selected_approved(
    job: WorkJob, chapter_ids: list[str] | None = None
) -> list[JobChapter]:
    selected = chapter_ids if chapter_ids is not None else job.selection()
    if not selected:
        raise ApprovalRequired("没有选择任何章节")
    approval = job.approval()
    records = approval.get("chapters", {})
    if not isinstance(records, dict):
        raise ApprovalRequired("approval.json 格式无效")
    known = {chapter.chapter_id: chapter for chapter in job.data.chapters}
    missing: list[str] = []
    changed: list[str] = []
    result: list[JobChapter] = []
    for chapter_id in selected:
        chapter = known.get(chapter_id)
        if chapter is None:
            raise ReviewError(f"未知章节: {chapter_id}")
        record = records.get(chapter_id)
        if not isinstance(record, dict):
            missing.append(chapter_id)
        elif chapter_sha256(job, chapter) != record.get("text_sha256"):
            changed.append(chapter_id)
        result.append(chapter)
    if missing:
        raise ApprovalRequired(f"所选章节尚未确认: {', '.join(missing)}")
    if changed:
        raise ApprovalRequired(f"所选章节确认后被修改: {', '.join(changed)}")
    return result


def approval_status(job: WorkJob, chapter: JobChapter) -> str:
    approval = job.approval()
    record = approval.get("chapters", {}).get(chapter.chapter_id)
    if not isinstance(record, dict):
        return "unapproved"
    try:
        return (
            "approved"
            if chapter_sha256(job, chapter) == record.get("text_sha256")
            else "changed"
        )
    except ReviewError:
        return "missing"


def invalidate_chapter(job: WorkJob, chapter_id: str) -> None:
    approval = job.approval()
    records = approval.get("chapters", {})
    if isinstance(records, dict):
        records.pop(chapter_id, None)
    approved = [
        item
        for item in approval.get("approved_chapter_ids", [])
        if item != chapter_id
    ]
    approval["approved_chapter_ids"] = approved
    job.save_approval(approval)
    job.update_status(
        status="AWAITING_REVIEW",
        phase="awaiting_review",
        review_status="pending",
        message="章节文本已修改，需要重新确认",
    )
