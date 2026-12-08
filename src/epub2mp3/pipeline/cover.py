from __future__ import annotations

import io
import posixpath
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..config import CoverConfig
from ..errors import Epub2Mp3Error, EpubError
from ..models import CoverImage
from ..ingest.epub import EpubArchive, normalize_entry_path, read_package


Image.MAX_IMAGE_PIXELS = 50_000_000
_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}


def _font_candidates(configured: Path | None) -> list[Path]:
    candidates: list[Path] = []
    if configured:
        candidates.append(configured)
    candidates.extend(
        [
            Path("C:/Windows/Fonts/msyh.ttc"),
            Path("C:/Windows/Fonts/msyhbd.ttc"),
            Path("C:/Windows/Fonts/NotoSansSC-VF.ttf"),
            Path("C:/Windows/Fonts/simhei.ttf"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]
    )
    return candidates


def _load_font(configured: Path | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _font_candidates(configured):
        if not path.is_file():
            continue
        try:
            return ImageFont.truetype(str(path), size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
    max_lines: int,
) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    lines: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if draw.textlength(candidate, font=font) <= max_width or not current:
            current = candidate
        else:
            lines.append(current.rstrip())
            current = char.lstrip()
            if len(lines) == max_lines:
                break
    if current and len(lines) < max_lines:
        lines.append(current.rstrip())
    if len(lines) == max_lines and "".join(lines) != text:
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > max_width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines


def _fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    configured_font: Path | None,
    max_width: int,
    max_height: int,
    max_lines: int,
    start_size: int,
    min_size: int,
) -> tuple[ImageFont.ImageFont, list[str], int]:
    chosen_font = _load_font(configured_font, start_size)
    chosen_lines: list[str] = []
    chosen_height = start_size
    for size in range(start_size, min_size - 1, -2):
        font = _load_font(configured_font, size)
        lines = _wrap_text(draw, text, font, max_width, max_lines)
        if not lines:
            return font, [], 0
        line_height = int(size * 1.35)
        total_height = line_height * len(lines)
        if len(lines) <= max_lines and total_height <= max_height:
            return font, lines, line_height
        chosen_font, chosen_lines, chosen_height = font, lines, line_height
    return chosen_font, chosen_lines, chosen_height


def generate_cover(
    title: str,
    author: str,
    config: CoverConfig,
    reason: str = "EPUB 没有可用封面",
) -> CoverImage:
    width, height = config.max_width, config.max_height
    canvas = Image.new("RGB", (width, height), "#111827")
    draw = ImageDraw.Draw(canvas)
    for y in range(height):
        shade = int(17 + (31 - 17) * (y / height))
        draw.line((0, y, width, y), fill=(shade, shade + 10, shade + 24))
    bar_x = int(width * 0.11)
    draw.rectangle(
        (bar_x, int(height * 0.09), bar_x + 8, int(height * 0.84)),
        fill="#f59e0b",
    )
    title_text = title.strip() or "未命名图书"
    author_text = author.strip() or "作者未知"
    title_top = int(height * 0.12)
    title_bottom = int(height * 0.64)
    title_font, title_lines, title_line_height = _fit_text(
        draw,
        title_text,
        config.font_path,
        max_width=int(width * 0.78),
        max_height=title_bottom - title_top,
        max_lines=5,
        start_size=max(24, int(width * 0.12)),
        min_size=max(14, int(width * 0.05)),
    )
    total_title_height = title_line_height * len(title_lines)
    y = max(
        title_top,
        title_top + (title_bottom - title_top - total_title_height) // 2,
    )
    for line in title_lines:
        text_width = draw.textlength(line, font=title_font)
        draw.text(
            ((width - text_width) / 2, y),
            line,
            font=title_font,
            fill="#f9fafb",
        )
        y += title_line_height
    author_font, author_lines, author_line_height = _fit_text(
        draw,
        author_text,
        config.font_path,
        max_width=int(width * 0.76),
        max_height=int(height * 0.12),
        max_lines=3,
        start_size=max(16, int(width * 0.065)),
        min_size=max(11, int(width * 0.035)),
    )
    y = int(height * 0.74)
    for line in author_lines:
        text_width = draw.textlength(line, font=author_font)
        draw.text(
            ((width - text_width) / 2, y),
            line,
            font=author_font,
            fill="#d1d5db",
        )
        y += author_line_height
    data = _encode_jpeg(canvas, config, width, height)
    final = Image.open(io.BytesIO(data))
    return CoverImage(
        data=data,
        source="generated",
        width=final.width,
        height=final.height,
        reason=reason,
    )


def _rgb_image(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    if image.mode in {"RGBA", "LA"}:
        background = Image.new("RGB", image.size, "white")
        alpha = image.getchannel("A")
        background.paste(image.convert("RGB"), mask=alpha)
        return background
    if image.mode not in {"RGB", "L"}:
        return image.convert("RGB")
    return image.convert("RGB")


def _portrait_canvas(image: Image.Image, config: CoverConfig) -> Image.Image:
    width, height = config.max_width, config.max_height
    source = _rgb_image(image)
    scale = min(
        width / max(source.width, 1),
        height / max(source.height, 1),
        1.0,
    )
    target_size = (
        max(1, round(source.width * scale)),
        max(1, round(source.height * scale)),
    )
    fitted = (
        source
        if target_size == source.size
        else source.resize(target_size, Image.Resampling.LANCZOS)
    )
    canvas = Image.new("RGB", (width, height), "#111827")
    canvas.paste(
        fitted,
        ((width - fitted.width) // 2, (height - fitted.height) // 2),
    )
    return canvas


def _encode_jpeg(
    image: Image.Image, config: CoverConfig, max_width: int, max_height: int
) -> bytes:
    image = _rgb_image(image)
    image.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
    working = image
    max_bytes = config.max_size_kb * 1024
    for attempt in range(12):
        for quality in range(config.jpeg_quality, 39, -6):
            output = io.BytesIO()
            working.save(
                output,
                format="JPEG",
                quality=quality,
                optimize=True,
                progressive=False,
                subsampling=2,
            )
            data = output.getvalue()
            if len(data) <= max_bytes:
                return data
        next_size = (
            max(1, int(working.width * 0.85)),
            max(1, int(working.height * 0.85)),
        )
        if next_size == working.size:
            break
        working = working.resize(next_size, Image.Resampling.LANCZOS)
    raise Epub2Mp3Error("封面压缩后仍超过大小限制")


def _candidate_image(
    archive: EpubArchive,
    candidate_path: str,
    seen: set[str] | None = None,
) -> tuple[bytes, str] | None:
    seen = seen or set()
    if candidate_path in seen or not archive.exists(candidate_path):
        return None
    seen.add(candidate_path)
    extension = posixpath.splitext(candidate_path)[1].lower()
    if extension in _IMAGE_EXTENSIONS:
        return archive.read(candidate_path), candidate_path
    if extension in {".xhtml", ".html", ".htm", ".svg", ".xml"}:
        soup = archive.read_soup(candidate_path)
        base_dir = posixpath.dirname(candidate_path)
        for tag in soup.find_all(["img", "image", "source"]):
            href = tag.get("src") or tag.get("xlink:href") or tag.get("href")
            if not href:
                continue
            try:
                path = normalize_entry_path(base_dir, str(href))
            except EpubError:
                continue
            result = _candidate_image(archive, path, seen)
            if result:
                return result
    return None


def load_cover(
    epub_path: Path,
    config: CoverConfig,
    title: str,
    author: str,
    limits=None,
) -> tuple[CoverImage, list[str]]:
    warnings: list[str] = []
    archive, package = read_package(epub_path, limits)
    try:
        candidates: list[str] = []
        if package.cover_manifest_item is not None:
            candidates.append(package.cover_manifest_item.path)
        candidates.extend(package.cover_document_paths)
        for ref in package.guide:
            if ref.ref_type == "cover" and ref.path:
                candidates.append(ref.path)
        raw_result: tuple[bytes, str] | None = None
        for candidate in dict.fromkeys(candidates):
            try:
                raw_result = _candidate_image(archive, candidate)
            except (EpubError, OSError):
                raw_result = None
            if raw_result:
                break
        if raw_result is not None:
            data, href = raw_result
            try:
                with Image.open(io.BytesIO(data)) as source:
                    source.load()
                    portrait = _portrait_canvas(source, config)
                    encoded = _encode_jpeg(
                        portrait, config, config.max_width, config.max_height
                    )
                with Image.open(io.BytesIO(encoded)) as result_image:
                    return (
                        CoverImage(
                            data=encoded,
                            source="epub",
                            width=result_image.width,
                            height=result_image.height,
                            source_href=href,
                        ),
                        warnings,
                    )
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                warnings.append(f"EPUB 封面无法解码，已自动生成封面: {exc}")
        else:
            warnings.append("EPUB 未找到可用封面，已自动生成封面")
        return (
            generate_cover(
                title,
                author,
                config,
                reason=warnings[-1] if warnings else "EPUB 没有可用封面",
            ),
            warnings,
        )
    finally:
        archive.close()
