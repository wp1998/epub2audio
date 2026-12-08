from __future__ import annotations

import asyncio
import io
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from epub2mp3.config import load_config
from epub2mp3.errors import EpubError, ReviewError
from epub2mp3.ingest.extract import extract_book
from epub2mp3.library.id3 import read_chapter_tags
from epub2mp3.library.validate import verify_album
from epub2mp3.pipeline.audio import ffmpeg_path
from epub2mp3.pipeline.job_service import JobService
from conftest import write_epub3


def _config(tmp_path: Path):
    config = load_config()
    config = replace(
        config,
        root=tmp_path,
        work_dir=tmp_path / ".work",
        library_dir=tmp_path / "library",
    )
    config = replace(
        config,
        tts=replace(config.tts, provider="mock", max_retries=1, concurrency=2),
        cache=replace(config.cache, directory=tmp_path / ".cache"),
    )
    return config


def test_partial_selection_and_id3(tmp_path: Path):
    epub = write_epub3(tmp_path / "partial.epub")
    config = _config(tmp_path)
    service = JobService(config)
    job = service.extract(epub)
    second = job.data.chapters[1]
    service.set_selection(job, [second.chapter_id])
    service.approve(job)
    result = asyncio.run(service.synthesize(job.job_id, max_chars=1000))
    assert result["errors"] == []
    folder = config.resolved_library_dir / job.data.book_folder
    files = list(folder.glob("*.mp3"))
    assert len(files) == 1
    tags = read_chapter_tags(files[0])
    assert tags.album == "测试之书"
    assert tags.title == "第二章 远行"
    assert tags.track == 2
    assert tags.total == 2
    assert tags.cover is not None
    assert tags.chars is not None
    assert result["partial"] is True
    assert any("轨道号不连续" in warning for warning in result["warnings"])


def test_long_chapter_makes_one_mp3_from_multiple_segments(tmp_path: Path):
    paragraphs = ["甲" * 999 + "。", "乙" * 999 + "。", "丙" * 999 + "。", "丁" * 999 + "。", "戊" * 999 + "。"]
    epub = write_epub3(
        tmp_path / "long.epub",
        second_paragraphs=paragraphs,
    )
    config = _config(tmp_path)
    service = JobService(config)
    job = service.extract(epub)
    second = job.data.chapters[1]
    service.set_selection(job, [second.chapter_id])
    service.approve(job)
    result = asyncio.run(service.synthesize(job.job_id, max_chars=1000))
    folder = config.resolved_library_dir / job.data.book_folder
    files = list(folder.glob("*.mp3"))
    assert len(files) == 1
    segments = list((job.root / "chapters" / second.chapter_id / "segments").glob("*.mp3"))
    assert len(segments) == 5
    assert result["track_count"] == 1
    warnings = " ".join(result["warnings"])
    assert "文件大小" in warnings or "时长" in warnings


def test_unapproved_text_is_rejected_after_edit(tmp_path: Path):
    epub = write_epub3(tmp_path / "changed.epub")
    config = _config(tmp_path)
    service = JobService(config)
    job = service.extract(epub)
    service.approve(job)
    chapter = job.data.chapters[0]
    detail = service.chapter_detail(job, chapter.chapter_id)
    service.save_chapter(
        job,
        chapter.chapter_id,
        detail["text"] + "\n\n修改后的文本。",
        detail["base_sha256"],
    )
    from epub2mp3.errors import ApprovalRequired

    try:
        asyncio.run(service.synthesize(job.job_id, max_chars=1000))
    except ApprovalRequired:
        pass
    else:
        raise AssertionError("modified text should require approval")


def test_zip_path_traversal_is_rejected(tmp_path: Path):
    bad = tmp_path / "bad.epub"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("../escape.txt", "bad")
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="content.opf"/></rootfiles></container>',
        )
    try:
        extract_book(bad)
    except EpubError as exc:
        assert "路径穿越" in str(exc) or "不安全" in str(exc)
    else:
        raise AssertionError("expected unsafe archive rejection")


def test_cover_bytes_are_jpeg_and_consistent(tmp_path: Path):
    epub = write_epub3(tmp_path / "covers.epub")
    config = _config(tmp_path)
    service = JobService(config)
    job = service.extract(epub)
    service.approve(job)
    result = asyncio.run(service.synthesize(job.job_id, max_chars=1000))
    assert result["errors"] == []
    folder = config.resolved_library_dir / job.data.book_folder
    covers = []
    for path in folder.glob("*.mp3"):
        tags = read_chapter_tags(path)
        assert tags.cover is not None
        with Image.open(io.BytesIO(tags.cover)) as image:
            assert image.format == "JPEG"
            assert image.width == 400
            assert image.height == 600
        covers.append(tags.cover_sha256)
    assert len(set(covers)) == 1


def test_update_book_syncs_folder_cover_and_mp3_tags(tmp_path: Path):
    epub = write_epub3(tmp_path / "rename.epub")
    config = _config(tmp_path)
    service = JobService(config)
    job = service.extract(epub)
    chapter = job.data.chapters[0]
    service.set_selection(job, [chapter.chapter_id])
    service.approve(job)
    result = asyncio.run(service.synthesize(job.job_id, max_chars=1000))
    assert result["errors"] == []

    old_folder = config.resolved_library_dir / job.data.book_folder
    update = service.update_book(job, "重命名后的图书", "新作者")
    new_folder = config.resolved_library_dir / job.data.book_folder

    assert update["updated_mp3"] == 1
    assert not old_folder.exists()
    assert new_folder.is_dir()
    tags = read_chapter_tags(next(new_folder.glob("*.mp3")))
    assert tags.album == "重命名后的图书"
    assert tags.author == "新作者"
    assert tags.album_artist == "新作者"
    assert tags.cover is not None
    with Image.open(io.BytesIO(tags.cover)) as image:
        assert (image.width, image.height) == (400, 600)
    listed = next(
        item for item in service.list_jobs() if item["job_id"] == job.job_id
    )
    assert listed["book"]["title"] == "重命名后的图书"
    assert listed["book"]["book_folder"] == new_folder.name
    assert service.result(job.job_id)["album"] == "重命名后的图书"


def test_update_chapter_title_syncs_list_filename_and_id3(tmp_path: Path):
    epub = write_epub3(tmp_path / "chapter-rename.epub")
    config = _config(tmp_path)
    service = JobService(config)
    job = service.extract(epub)
    chapter = job.data.chapters[0]
    detail = service.chapter_detail(job, chapter.chapter_id)
    updated = service.save_chapter(
        job,
        chapter.chapter_id,
        detail["text"],
        detail["base_sha256"],
        title="重命名后的章节",
    )
    assert updated["title"] == "重命名后的章节"
    service.set_selection(job, [chapter.chapter_id])
    service.approve(job)
    result = asyncio.run(service.synthesize(job.job_id, max_chars=1000))
    assert result["errors"] == []

    folder = config.resolved_library_dir / job.data.book_folder
    files = list(folder.glob("*.mp3"))
    assert len(files) == 1
    assert files[0].name.startswith("01-重命名后的章节")
    tags = read_chapter_tags(files[0])
    assert tags.title == "重命名后的章节"
    assert job.status()["status"] == "COMPLETED"
    listed = next(
        item for item in service.chapters(job)
        if item["chapter_id"] == chapter.chapter_id
    )
    assert listed["title"] == "重命名后的章节"
    assert service.result(job.job_id)["track_count"] == 1
    try:
        service.save_chapter(
            job,
            chapter.chapter_id,
            detail["text"],
            updated["base_sha256"],
            title="完成后不应修改",
        )
    except ReviewError as exc:
        assert "只能查看" in str(exc)
    else:
        raise AssertionError("completed chapters must be read-only")
    try:
        service.set_selection(job, [])
    except ReviewError as exc:
        assert "不可修改" in str(exc)
    else:
        raise AssertionError("completed selections must be read-only")
    assert job.selection() == [chapter.chapter_id]


def test_delete_job_keeps_library_by_default(tmp_path: Path):
    epub = write_epub3(tmp_path / "delete-default.epub")
    config = _config(tmp_path)
    service = JobService(config)
    job = service.extract(epub)
    upload_dir = config.uploads_dir / job.job_id
    upload_dir.mkdir(parents=True)
    (upload_dir / "source.epub").write_bytes(b"epub")
    library_folder = config.resolved_library_dir / job.data.book_folder
    library_folder.mkdir(parents=True)
    (library_folder / "01.mp3").write_bytes(b"mp3")

    result = service.delete_job(job.job_id)

    assert not job.root.exists()
    assert not upload_dir.exists()
    assert library_folder.is_dir()
    assert result["library_preserved"] is True
    assert result["book_folder"] == job.data.book_folder


@pytest.mark.parametrize(
    "status",
    ["QUEUED", "PARSING", "SYNTHESIZING", "ASSEMBLING"],
)
def test_delete_job_rejects_running_status(tmp_path: Path, status: str):
    epub = write_epub3(tmp_path / f"delete-{status.lower()}.epub")
    config = _config(tmp_path)
    service = JobService(config)
    job = service.extract(epub)
    job.update_status(status=status)

    with pytest.raises(ReviewError, match="正在处理"):
        service.delete_job(job.job_id)

    assert job.root.is_dir()
