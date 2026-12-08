from __future__ import annotations

from pathlib import Path

from epub2mp3.ingest.extract import extract_book
from epub2mp3.pipeline.cover import load_cover
from epub2mp3.config import CoverConfig


def test_epub3_extract_filters_notes_and_navigation(epub3: Path):
    book = extract_book(epub3)
    assert book.title == "测试之书"
    assert book.author == "示例作者"
    assert [chapter.title for chapter in book.chapters] == [
        "第一章 开端",
        "第二章 远行",
    ]
    first = book.chapters[0].text
    assert "清晨的雾气还没有散去" in first
    assert "隐藏注释" not in first
    assert "脚注正文" not in first
    assert "[1]" not in first
    assert any(
        note.kind == "html_comment"
        for note in book.chapters[0].removed_annotations
    )
    assert any(
        note.kind == "footnote"
        for note in book.chapters[0].removed_annotations
    )
    assert any(
        note.kind == "noteref"
        for note in book.chapters[0].removed_annotations
    )


def test_epub2_ncx_and_cover_meta(epub2: Path):
    book = extract_book(epub2)
    assert book.title == "EPUB2 测试书"
    assert book.chapters[0].title == "Chapter One"
    assert "Hello from EPUB two" in book.chapters[0].text
    cover, warnings = load_cover(
        epub2, CoverConfig(), book.title, book.author
    )
    assert cover.source == "epub"
    assert cover.width <= 400
    assert cover.height <= 600
    assert warnings == []


def test_cover_is_resized_and_generated_when_missing(epub3: Path, epub3_no_cover: Path):
    book = extract_book(epub3)
    cover, _ = load_cover(epub3, CoverConfig(), book.title, book.author)
    assert cover.source == "epub"
    assert (cover.width, cover.height) == (400, 600)
    generated_book = extract_book(epub3_no_cover)
    generated, warnings = load_cover(
        epub3_no_cover,
        CoverConfig(),
        generated_book.title,
        generated_book.author,
    )
    assert generated.source == "generated"
    assert generated.width == 400
    assert generated.height == 600
    assert warnings


def test_previews_and_counts(epub3: Path):
    book = extract_book(epub3)
    first = book.chapters[0]
    assert first.char_count > 0
    assert first.preview_start(20)
    assert first.preview_end(20)
    assert len(first.preview_start(20)) <= 21
