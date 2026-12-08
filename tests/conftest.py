from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image


def _jpeg_bytes(width: int = 1200, height: int = 800) -> bytes:
    image = Image.new("RGB", (width, height), "#2f5f4f")
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=90)
    return output.getvalue()


def _chapter(
    title: str,
    paragraphs: list[str],
    *,
    comments: bool = False,
    footnote: bool = False,
) -> str:
    body = [f"<h1>{title}</h1>"]
    body.extend(f"<p>{text}</p>" for text in paragraphs)
    if comments:
        body.append("<!-- 这是不应朗读的隐藏注释 -->")
    if footnote:
        body.append(
            '<aside epub:type="footnote" id="fn1"><p>这是脚注正文，不应朗读。</p></aside>'
        )
        body.append('<p>正文引用<span epub:type="noteref">[1]</span>结束。</p>')
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<!DOCTYPE html>'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" lang="zh-CN">'
        f"<head><title>{title}</title></head><body>{''.join(body)}</body></html>"
    )


def write_epub3(
    path: Path,
    *,
    title: str = "测试之书",
    author: str = "示例作者",
    include_cover: bool = True,
    long_second_chapter: bool = False,
    second_paragraphs: list[str] | None = None,
) -> Path:
    if second_paragraphs is None:
        second_paragraphs = (
            ["第二段" * 1000]
            if long_second_chapter
            else ["这是第二章的正文。", "第二章第二段。"]
        )
    chapters = {
        "ch1.xhtml": _chapter(
            "第一章 开端",
            ["清晨的雾气还没有散去。", "他推开门，走进了光里。"],
            comments=True,
            footnote=True,
        ),
        "ch2.xhtml": _chapter("第二章 远行", second_paragraphs),
    }
    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="ch1" href="text/ch1.xhtml" media-type="application/xhtml+xml"/>',
        '<item id="ch2" href="text/ch2.xhtml" media-type="application/xhtml+xml"/>',
    ]
    if include_cover:
        manifest.append(
            '<item id="cover" href="images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>'
        )
    package = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{title}</dc:title>
    <dc:creator>{author}</dc:creator>
    <dc:language>zh-CN</dc:language>
    <dc:identifier id="book-id">urn:test:epub3</dc:identifier>
    <meta property="dcterms:modified">2026-12-02T00:00:00Z</meta>
  </metadata>
  <manifest>
    {''.join(manifest)}
  </manifest>
  <spine>
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>"""
    nav = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
  <head><title>目录</title></head>
  <body><nav epub:type="toc"><ol>
    <li><a href="text/ch1.xhtml">第一章 开端</a></li>
    <li><a href="text/ch2.xhtml">第二章 远行</a></li>
  </ol></nav></body>
</html>"""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("mimetype"),
            "application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        archive.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>""",
        )
        archive.writestr("OEBPS/content.opf", package)
        archive.writestr("OEBPS/nav.xhtml", nav)
        for name, content in chapters.items():
            archive.writestr(f"OEBPS/text/{name}", content)
        if include_cover:
            archive.writestr("OEBPS/images/cover.jpg", _jpeg_bytes())
    return path


def write_epub2(path: Path) -> Path:
    package = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>EPUB2 测试书</dc:title>
    <dc:creator>旧格式作者</dc:creator>
    <dc:language>en</dc:language>
    <dc:identifier id="uid">urn:test:epub2</dc:identifier>
    <meta name="cover" content="cover-img"/>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    <item id="cover-img" href="cover.jpg" media-type="image/jpeg"/>
    <item id="c1" href="text/a.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine toc="ncx"><itemref idref="c1"/></spine>
  <guide><reference type="cover" title="Cover" href="cover.jpg"/></guide>
</package>"""
    ncx = """<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <navMap>
    <navPoint id="n1" playOrder="1">
      <navLabel><text>Chapter One</text></navLabel>
      <content src="text/a.xhtml"/>
    </navPoint>
  </navMap>
</ncx>"""
    chapter = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>A</title></head>'
        "<body><h1>Ignored Heading</h1><p>Hello from EPUB two.</p></body></html>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("mimetype"),
            "application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        archive.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>',
        )
        archive.writestr("OPS/book.opf", package)
        archive.writestr("OPS/toc.ncx", ncx)
        archive.writestr("OPS/text/a.xhtml", chapter)
        archive.writestr("OPS/cover.jpg", _jpeg_bytes(300, 300))
    return path


@pytest.fixture
def epub3(tmp_path: Path) -> Path:
    return write_epub3(tmp_path / "book.epub")


@pytest.fixture
def epub3_no_cover(tmp_path: Path) -> Path:
    return write_epub3(tmp_path / "no-cover.epub", include_cover=False)


@pytest.fixture
def epub2(tmp_path: Path) -> Path:
    return write_epub2(tmp_path / "book2.epub")

