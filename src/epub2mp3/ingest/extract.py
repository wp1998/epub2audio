from __future__ import annotations

import posixpath
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from ..errors import EpubError
from ..models import Chapter, ExtractedBook, RemovedAnnotation, TextBlock
from ..text import collapse_whitespace
from .epub import EpubPackage, read_package
from .normalize import normalize_paragraph


_DROP_TAGS = {
    "script",
    "style",
    "noscript",
    "audio",
    "video",
    "canvas",
    "iframe",
    "object",
    "embed",
    "form",
    "button",
    "input",
    "select",
    "textarea",
    "nav",
    "header",
    "footer",
    "svg",
}
_NOTE_TYPES = {"footnote", "endnote", "rearnote", "note", "annotation"}
_NOTEREF_TYPES = {"noteref", "doc-noteref"}
_BLOCK_TAGS = {
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "blockquote",
    "li",
    "table",
    "figcaption",
    "pre",
    "dd",
    "dt",
}
_CONTAINER_TAGS = {"div", "section", "article", "main", "aside", "figure", "body"}


@dataclass(frozen=True)
class ExtractOptions:
    include_image_alt: bool = True
    skip_footnotes: bool = True
    skip_endnotes: bool = True
    skip_annotations: bool = True
    normalize_unicode: bool = True


def _tokens(tag: Tag, *names: str) -> set[str]:
    values: set[str] = set()
    for name in names:
        value = tag.get(name)
        if value is None:
            continue
        if isinstance(value, list):
            values.update(str(item).lower() for item in value)
        else:
            values.update(str(value).lower().split())
    return values


def _is_note(tag: Tag) -> bool:
    types = _tokens(tag, "epub:type", "type")
    role = _tokens(tag, "role")
    if types & _NOTE_TYPES or role & {"doc-footnote", "doc-endnote"}:
        return True
    classes = _tokens(tag, "class")
    if classes & {"footnote", "endnote", "rearnote"} and tag.name in {
        "aside",
        "section",
        "div",
    }:
        return True
    return False


def _is_noteref(tag: Tag) -> bool:
    types = _tokens(tag, "epub:type", "type", "data-type")
    role = _tokens(tag, "role")
    return bool(types & _NOTEREF_TYPES or role & {"doc-noteref"})


def _collect_comments(root: Tag, source_href: str) -> list[RemovedAnnotation]:
    result: list[RemovedAnnotation] = []
    for comment in root.find_all(string=lambda value: isinstance(value, Comment)):
        text = collapse_whitespace(str(comment))
        if text:
            result.append(
                RemovedAnnotation(
                    source_href=source_href,
                    kind="html_comment",
                    text=text[:300],
                    reason="HTML 注释不参与朗读",
                )
            )
        comment.extract()
    return result


def _remove_notes(root: Tag, source_href: str) -> list[RemovedAnnotation]:
    result: list[RemovedAnnotation] = []
    for tag in list(root.find_all(True)):
        if tag.parent is None:
            continue
        if _is_note(tag):
            text = collapse_whitespace(tag.get_text(" ", strip=True))
            if text:
                types = _tokens(tag, "epub:type", "type")
                kind = "endnote" if types & {"endnote", "rearnote"} else "footnote"
                if types & {"annotation", "note"}:
                    kind = "annotation"
                result.append(
                    RemovedAnnotation(
                        source_href=source_href,
                        kind=kind,
                        text=text[:300],
                        reason="脚注、尾注或批注不参与朗读",
                    )
                )
            tag.decompose()
    for tag in list(root.find_all(True)):
        if tag.parent is None:
            continue
        if _is_noteref(tag):
            text = collapse_whitespace(tag.get_text(" ", strip=True))
            if text:
                result.append(
                    RemovedAnnotation(
                        source_href=source_href,
                        kind="noteref",
                        text=text[:120],
                        reason="注释引用标记不参与朗读",
                    )
                )
            tag.decompose()
    return result


def _replace_math(root: Tag) -> None:
    for math in list(root.find_all("math")):
        alt = collapse_whitespace(math.get("alttext") or "")
        if not alt:
            for annotation in math.find_all("annotation"):
                candidate = collapse_whitespace(annotation.get_text(" ", strip=True))
                if candidate:
                    alt = candidate
                    break
        if alt:
            math.replace_with(NavigableString(f" 公式：{alt} "))
        else:
            math.decompose()


def _replace_images(root: Tag, enabled: bool) -> None:
    if not enabled:
        for image in list(root.find_all("img")):
            image.decompose()
        return
    for image in list(root.find_all("img")):
        alt = collapse_whitespace(
            image.get("alt")
            or image.get("title")
            or image.get("aria-label")
            or ""
        )
        image.replace_with(NavigableString(f" 插图：{alt} " if alt else " 插图 "))


def _hidden(tag: Tag) -> bool:
    if tag.has_attr("hidden"):
        return True
    if str(tag.get("aria-hidden", "")).lower() == "true":
        return True
    style = str(tag.get("style", "")).replace(" ", "").lower()
    return "display:none" in style or "visibility:hidden" in style


def _clean_document(
    soup: BeautifulSoup, source_href: str, options: ExtractOptions
) -> list[RemovedAnnotation]:
    removed = _collect_comments(soup, source_href)
    for tag in list(soup.find_all(_DROP_TAGS)):
        tag.decompose()
    for tag in list(soup.find_all(True)):
        if tag.parent is not None and _hidden(tag):
            tag.decompose()
    removed.extend(_remove_notes(soup, source_href))
    _replace_math(soup)
    _replace_images(soup, options.include_image_alt)
    return removed


def _heading_title(soup: BeautifulSoup) -> str:
    for tag_name in ("h1", "h2", "h3", "h4"):
        heading = soup.find(tag_name)
        if heading is not None:
            text = collapse_whitespace(heading.get_text(" ", strip=True))
            if text:
                return text
    return ""


def _has_block_ancestor(tag: Tag) -> bool:
    parent = tag.parent
    while parent is not None and isinstance(parent, Tag):
        if parent.name in _BLOCK_TAGS:
            return True
        parent = parent.parent
    return False


def _has_block_descendant(tag: Tag) -> bool:
    return tag.find(list(_BLOCK_TAGS)) is not None


def _linearize_table(table: Tag) -> list[str]:
    rows: list[str] = []
    for row in table.find_all("tr"):
        cells = [
            collapse_whitespace(cell.get_text(" ", strip=True))
            for cell in row.find_all(["th", "td"], recursive=False)
        ]
        cells = [cell for cell in cells if cell]
        if cells:
            rows.append("；".join(cells))
    if rows:
        return rows
    text = collapse_whitespace(table.get_text(" ", strip=True))
    return [text] if text else []


def _block_kind(tag: Tag) -> str | None:
    if tag.name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        return "title"
    if tag.name == "blockquote":
        return "quote"
    if tag.name == "li":
        return "list_item"
    if tag.name in {"p", "figcaption", "pre", "dd", "dt", "table"}:
        return "paragraph"
    if tag.name in _CONTAINER_TAGS and not _has_block_descendant(tag):
        return "paragraph"
    return None


def extract_blocks(
    soup: BeautifulSoup, options: ExtractOptions
) -> tuple[list[TextBlock], list[RemovedAnnotation]]:
    body = soup.body or soup
    removed = _clean_document(soup, "", options)
    blocks: list[TextBlock] = []
    seen_tags: set[int] = set()
    for tag in body.find_all(True):
        if id(tag) in seen_tags or tag.parent is None:
            continue
        if _has_block_ancestor(tag):
            continue
        kind = _block_kind(tag)
        if kind is None:
            if tag.name == "img" and options.include_image_alt:
                alt = collapse_whitespace(
                    tag.get("alt") or tag.get("title") or tag.get("aria-label") or ""
                )
                text = f"插图：{alt}" if alt else "插图"
                blocks.append(TextBlock(kind="image_alt", text=text))
            continue
        seen_tags.add(id(tag))
        if tag.name == "table":
            texts = _linearize_table(tag)
        else:
            texts = [tag.get_text(" ", strip=True)]
        for raw in texts:
            text = normalize_paragraph(raw) if options.normalize_unicode else raw.strip()
            if not text:
                continue
            if tag.name == "table":
                block_kind = "paragraph"
            else:
                block_kind = kind
            if not blocks or blocks[-1] != TextBlock(block_kind, text):
                blocks.append(TextBlock(block_kind, text))
    return blocks, removed


def _skip_document(package: EpubPackage, path: str) -> bool:
    if package.nav_item is not None and path == package.nav_item.path:
        return True
    if package.ncx_item is not None and path == package.ncx_item.path:
        return True
    if path in package.cover_document_paths:
        return True
    for ref in package.guide:
        if ref.ref_type == "cover" and ref.path == path:
            return True
    return False


def extract_book(
    path: Path,
    limits=None,
    options: ExtractOptions | None = None,
) -> ExtractedBook:
    options = options or ExtractOptions()
    archive, package = read_package(path, limits)
    try:
        warnings = list(package.warnings)
        chapters: list[Chapter] = []
        seen_paths: set[str] = set()
        for spine_index, item in enumerate(package.spine):
            if not item.is_html:
                warnings.append(f"跳过 spine 中的非 HTML 条目: {item.path}")
                continue
            if not package.spine_linear[spine_index]:
                continue
            if item.path in seen_paths:
                warnings.append(f"跳过重复 spine 条目: {item.path}")
                continue
            seen_paths.add(item.path)
            if _skip_document(package, item.path):
                continue
            soup = archive.read_soup(item.path)
            root_type = soup.body.get("epub:type") if soup.body else None
            if root_type and set(str(root_type).lower().split()) & {
                "footnote",
                "endnote",
                "rearnote",
            }:
                warnings.append(f"跳过整篇注释文档: {item.path}")
                continue
            blocks, removed = extract_blocks(soup, options)
            removed = [
                RemovedAnnotation(
                    source_href=item.path,
                    kind=annotation.kind,
                    text=annotation.text,
                    reason=annotation.reason,
                )
                for annotation in removed
            ]
            fallback_title = posixpath.splitext(posixpath.basename(item.path))[0]
            title = (
                package.toc_titles.get(item.path)
                or _heading_title(soup)
                or fallback_title.replace("_", " ").replace("-", " ")
            )
            title = collapse_whitespace(title) or f"第 {len(chapters) + 1} 章"
            if (
                blocks
                and blocks[0].kind == "title"
                and collapse_whitespace(blocks[0].text) == title
            ):
                blocks = blocks[1:]
            if not blocks:
                warnings.append(f"跳过无正文内容的章节文档: {item.path}")
                continue
            chapters.append(
                Chapter(
                    index=len(chapters) + 1,
                    spine_href=item.path,
                    title=title,
                    blocks=tuple(blocks),
                    removed_annotations=tuple(removed),
                )
            )
        if not chapters:
            raise EpubError("EPUB 中没有可朗读的章节正文")
        return ExtractedBook(
            title=package.title,
            author=package.author,
            language=package.language,
            identifier=package.identifier,
            source_path=str(Path(path).resolve()),
            chapters=tuple(chapters),
            warnings=tuple(dict.fromkeys(warnings)),
        )
    finally:
        archive.close()
