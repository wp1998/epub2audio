from __future__ import annotations

import posixpath
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from defusedxml import ElementTree

from ..errors import EpubError
from ..text import collapse_whitespace


CONTAINER_PATH = "META-INF/container.xml"
def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _attr(element, name: str, default: str = "") -> str:
    for key, value in element.attrib.items():
        if _local_name(key) == name:
            return value
    return default


def split_href(href: str) -> tuple[str, str]:
    raw = href.strip()
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc:
        return "", ""
    path = unquote(parts.path)
    fragment = unquote(parts.fragment)
    return path, fragment


def normalize_entry_path(base_dir: str, href: str) -> str:
    path, _ = split_href(href)
    if not path:
        return ""
    if path.startswith("/") or "\\" in path:
        raise EpubError(f"EPUB 包含不安全路径: {href}")
    combined = posixpath.normpath(posixpath.join(base_dir, path))
    if combined in ("", ".") or combined.startswith("../") or combined.startswith("/"):
        raise EpubError(f"EPUB 包含越界路径: {href}")
    if ":" in combined.split("/", 1)[0]:
        raise EpubError(f"EPUB 包含非法路径: {href}")
    return combined


@dataclass(frozen=True)
class ZipLimits:
    max_epub_mb: int = 200
    max_uncompressed_mb: int = 1024
    max_entries: int = 5000


@dataclass(frozen=True)
class ManifestItem:
    item_id: str
    href: str
    path: str
    media_type: str
    properties: tuple[str, ...] = ()

    @property
    def is_html(self) -> bool:
        return self.media_type in {
            "application/xhtml+xml",
            "text/html",
            "application/x-dtbook+xml",
        }


@dataclass(frozen=True)
class GuideReference:
    ref_type: str
    title: str
    href: str
    path: str
    fragment: str = ""


@dataclass
class EpubPackage:
    path: Path
    opf_path: str
    opf_dir: str
    title: str
    author: str
    language: str
    identifier: str
    manifest: dict[str, ManifestItem]
    spine: tuple[ManifestItem, ...]
    spine_linear: tuple[bool, ...]
    toc_titles: dict[str, str]
    nav_item: ManifestItem | None
    ncx_item: ManifestItem | None
    cover_manifest_item: ManifestItem | None
    cover_document_paths: tuple[str, ...]
    guide: tuple[GuideReference, ...]
    warnings: list[str] = field(default_factory=list)


class EpubArchive:
    def __init__(self, path: Path, limits: ZipLimits | None = None):
        self.path = Path(path)
        self.limits = limits or ZipLimits()
        self.zip: zipfile.ZipFile | None = None
        self.entries: dict[str, zipfile.ZipInfo] = {}

    def __enter__(self) -> "EpubArchive":
        self._open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _open(self) -> None:
        if not self.path.is_file():
            raise EpubError(f"EPUB 文件不存在: {self.path}")
        if self.path.stat().st_size == 0:
            raise EpubError("EPUB 文件为空")
        if self.path.stat().st_size > self.limits.max_epub_mb * 1024 * 1024:
            raise EpubError(f"EPUB 超过大小限制 {self.limits.max_epub_mb} MB")
        if not zipfile.is_zipfile(self.path):
            raise EpubError("文件不是有效的 ZIP/EPUB")
        try:
            self.zip = zipfile.ZipFile(self.path)
            infos = self.zip.infolist()
        except (OSError, zipfile.BadZipFile) as exc:
            raise EpubError(f"无法打开 EPUB: {exc}") from exc

        if len(infos) > self.limits.max_entries:
            self.close()
            raise EpubError(f"EPUB 条目数超过限制 {self.limits.max_entries}")
        total_size = sum(info.file_size for info in infos)
        if total_size > self.limits.max_uncompressed_mb * 1024 * 1024:
            self.close()
            raise EpubError(
                f"EPUB 解压后大小超过限制 {self.limits.max_uncompressed_mb} MB"
            )
        total_compressed = sum(max(info.compress_size, 1) for info in infos)
        if total_size > 64 * 1024 * 1024 and total_size / total_compressed > 200:
            self.close()
            raise EpubError("EPUB 压缩比异常，已拒绝可能的压缩炸弹")

        seen: set[str] = set()
        for info in infos:
            self._validate_info(info)
            if info.is_dir():
                continue
            if info.filename in seen:
                self.close()
                raise EpubError(f"EPUB 包含重复条目: {info.filename}")
            seen.add(info.filename)
            self.entries[info.filename] = info

    def _validate_info(self, info: zipfile.ZipInfo) -> None:
        name = info.filename
        if not name or "\x00" in name or "\\" in name or name.startswith("/"):
            self.close()
            raise EpubError(f"EPUB 包含不安全条目: {name!r}")
        normalized = posixpath.normpath(name)
        if normalized.startswith("../") or normalized == "..":
            self.close()
            raise EpubError(f"EPUB 包含路径穿越条目: {name!r}")
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            self.close()
            raise EpubError(f"EPUB 包含符号链接条目: {name!r}")
        if info.flag_bits & 0x1:
            self.close()
            raise EpubError("不支持加密的 EPUB 条目")

    def close(self) -> None:
        if self.zip is not None:
            self.zip.close()
            self.zip = None

    def exists(self, name: str) -> bool:
        return name in self.entries

    def read(self, name: str, max_bytes: int | None = None) -> bytes:
        if self.zip is None:
            raise EpubError("EPUB 尚未打开")
        info = self.entries.get(name)
        if info is None:
            raise EpubError(f"EPUB 缺少条目: {name}")
        if max_bytes is not None and info.file_size > max_bytes:
            raise EpubError(f"EPUB 条目过大: {name}")
        try:
            return self.zip.read(info)
        except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
            raise EpubError(f"无法读取 EPUB 条目 {name}: {exc}") from exc

    def read_xml(self, name: str, max_bytes: int = 8 * 1024 * 1024):
        data = self.read(name, max_bytes)
        try:
            return ElementTree.fromstring(data)
        except Exception as exc:
            raise EpubError(f"EPUB XML 无法解析: {name}: {exc}") from exc

    def read_soup(self, name: str, max_bytes: int = 16 * 1024 * 1024) -> BeautifulSoup:
        data = self.read(name, max_bytes)
        try:
            return BeautifulSoup(data, "html.parser")
        except Exception as exc:
            raise EpubError(f"EPUB XHTML 无法解析: {name}: {exc}") from exc


def _find_container_opf(archive: EpubArchive) -> str:
    if not archive.exists(CONTAINER_PATH):
        raise EpubError("EPUB 缺少 META-INF/container.xml")
    root = archive.read_xml(CONTAINER_PATH)
    for element in root.iter():
        if _local_name(element.tag) != "rootfile":
            continue
        full_path = _attr(element, "full-path")
        if full_path:
            normalized = normalize_entry_path("", full_path)
            if archive.exists(normalized):
                return normalized
    raise EpubError("container.xml 未指向有效的 OPF 文件")


def _parse_metadata(package, fallback_title: str) -> tuple[str, str, str, str]:
    title = author = language = identifier = ""
    for element in package.iter():
        name = _local_name(element.tag)
        text = collapse_whitespace("".join(element.itertext()))
        if name == "title" and not title:
            title = text
        elif name == "creator" and not author:
            author = text
        elif name == "language" and not language:
            language = text
        elif name == "identifier" and not identifier:
            identifier = text
    return title or fallback_title, author, language, identifier


def _parse_manifest(archive: EpubArchive, package, opf_dir: str) -> dict[str, ManifestItem]:
    manifest: dict[str, ManifestItem] = {}
    for element in package.iter():
        if _local_name(element.tag) != "item":
            continue
        item_id = _attr(element, "id")
        href = _attr(element, "href")
        if not item_id or not href:
            continue
        try:
            item_path = normalize_entry_path(opf_dir, href)
        except EpubError:
            continue
        properties = tuple(_attr(element, "properties").split())
        manifest[item_id] = ManifestItem(
            item_id=item_id,
            href=href,
            path=item_path,
            media_type=_attr(element, "media-type").lower(),
            properties=properties,
        )
    if not manifest:
        raise EpubError("OPF manifest 为空")
    return manifest


def _parse_spine(package, manifest: dict[str, ManifestItem]):
    refs: list[ManifestItem] = []
    linear: list[bool] = []
    toc_id = ""
    for element in package.iter():
        if _local_name(element.tag) != "spine":
            continue
        toc_id = _attr(element, "toc")
        for child in list(element):
            if _local_name(child.tag) != "itemref":
                continue
            item_id = _attr(child, "idref")
            item = manifest.get(item_id)
            if item is None:
                continue
            refs.append(item)
            linear.append(_attr(child, "linear", "yes").lower() != "no")
        break
    if not refs:
        raise EpubError("OPF spine 为空，无法确定阅读顺序")
    return tuple(refs), tuple(linear), toc_id


def _parse_epub3_nav(
    archive: EpubArchive, item: ManifestItem
) -> dict[str, str]:
    soup = archive.read_soup(item.path)
    navs = soup.find_all("nav")
    chosen = None
    for nav in navs:
        epub_type = nav.get("epub:type") or nav.get("type") or ""
        role = nav.get("role") or ""
        if "toc" in str(epub_type).split() or role == "doc-toc":
            chosen = nav
            break
    if chosen is None and navs:
        chosen = navs[0]
    if chosen is None:
        return {}
    result: dict[str, str] = {}
    base_dir = posixpath.dirname(item.path)
    for anchor in chosen.find_all("a"):
        href = anchor.get("href")
        if not href:
            continue
        try:
            path = normalize_entry_path(base_dir, href)
        except EpubError:
            continue
        label = collapse_whitespace(anchor.get_text(" ", strip=True))
        if path and label and path not in result:
            result[path] = label
    return result


def _parse_ncx(archive: EpubArchive, item: ManifestItem) -> dict[str, str]:
    try:
        root = archive.read_xml(item.path)
    except EpubError:
        return {}
    result: dict[str, str] = {}
    base_dir = posixpath.dirname(item.path)
    for nav_point in root.iter():
        if _local_name(nav_point.tag) != "navPoint":
            continue
        label = ""
        src = ""
        for child in nav_point.iter():
            child_name = _local_name(child.tag)
            if child_name == "text" and not label:
                label = collapse_whitespace("".join(child.itertext()))
            elif child_name == "content" and not src:
                src = _attr(child, "src")
        if not src or not label:
            continue
        try:
            path = normalize_entry_path(base_dir, src)
        except EpubError:
            continue
        if path and path not in result:
            result[path] = label
    return result


def _parse_guide(package, opf_dir: str) -> tuple[GuideReference, ...]:
    result: list[GuideReference] = []
    for element in package.iter():
        if _local_name(element.tag) != "reference":
            continue
        href = _attr(element, "href")
        if not href:
            continue
        try:
            path = normalize_entry_path(opf_dir, href)
        except EpubError:
            continue
        path_only, fragment = split_href(href)
        result.append(
            GuideReference(
                ref_type=_attr(element, "type").lower(),
                title=_attr(element, "title"),
                href=href,
                path=path,
                fragment=fragment,
            )
        )
    return tuple(result)


def _resolve_cover(
    manifest: dict[str, ManifestItem],
    package,
    guide: tuple[GuideReference, ...],
    warnings: list[str],
) -> tuple[ManifestItem | None, tuple[str, ...]]:
    image_types = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/svg+xml"}
    cover_item: ManifestItem | None = None
    for item in manifest.values():
        if "cover-image" in item.properties and item.media_type in image_types:
            cover_item = item
            break
    if cover_item is None:
        cover_id = ""
        for element in package.iter():
            if _local_name(element.tag) == "meta" and _attr(element, "name").lower() == "cover":
                cover_id = _attr(element, "content")
                break
        if cover_id:
            item = manifest.get(cover_id)
            if item and item.media_type in image_types:
                cover_item = item
    cover_docs: list[str] = []
    for ref in guide:
        if ref.ref_type == "cover" and ref.path:
            item = next((entry for entry in manifest.values() if entry.path == ref.path), None)
            if item and item.is_html:
                cover_docs.append(item.path)
            elif item and item.media_type in image_types:
                cover_item = cover_item or item
    for item in manifest.values():
        if item.is_html and posixpath.basename(item.path).lower() in {
            "cover.xhtml",
            "cover.html",
            "coverpage.xhtml",
        }:
            if item.path not in cover_docs:
                cover_docs.append(item.path)
    if cover_item is None:
        for item in manifest.values():
            basename = posixpath.basename(item.path).lower()
            if item.media_type in image_types and "cover" in basename:
                cover_item = item
                warnings.append(f"未找到标准封面声明，使用文件名推断封面: {item.path}")
                break
    return cover_item, tuple(cover_docs)


def read_package(path: Path, limits: ZipLimits | None = None) -> tuple[EpubArchive, EpubPackage]:
    archive = EpubArchive(path, limits)
    archive._open()
    try:
        opf_path = _find_container_opf(archive)
        package = archive.read_xml(opf_path)
        opf_dir = posixpath.dirname(opf_path)
        manifest = _parse_manifest(archive, package, opf_dir)
        spine, linear, toc_id = _parse_spine(package, manifest)
        warnings: list[str] = []
        nav_item = next(
            (item for item in manifest.values() if "nav" in item.properties and item.is_html),
            None,
        )
        ncx_item = manifest.get(toc_id)
        if ncx_item is None or ncx_item.media_type != "application/x-dtbncx+xml":
            ncx_item = next(
                (
                    item
                    for item in manifest.values()
                    if item.media_type == "application/x-dtbncx+xml"
                ),
                None,
            )
        toc_titles: dict[str, str] = {}
        if nav_item is not None:
            try:
                toc_titles.update(_parse_epub3_nav(archive, nav_item))
            except EpubError as exc:
                warnings.append(f"EPUB3 nav 目录读取失败: {exc}")
        if not toc_titles and ncx_item is not None:
            toc_titles.update(_parse_ncx(archive, ncx_item))
        if not toc_titles:
            warnings.append("未找到可用目录，将使用章节正文标题或文件名")
        title, author, language, identifier = _parse_metadata(
            package, fallback_title=Path(path).stem
        )
        guide = _parse_guide(package, opf_dir)
        cover_item, cover_docs = _resolve_cover(manifest, package, guide, warnings)
        return archive, EpubPackage(
            path=Path(path),
            opf_path=opf_path,
            opf_dir=opf_dir,
            title=title,
            author=author,
            language=language,
            identifier=identifier,
            manifest=manifest,
            spine=spine,
            spine_linear=linear,
            toc_titles=toc_titles,
            nav_item=nav_item,
            ncx_item=ncx_item,
            cover_manifest_item=cover_item,
            cover_document_paths=cover_docs,
            guide=guide,
            warnings=warnings,
        )
    except Exception:
        archive.close()
        raise
