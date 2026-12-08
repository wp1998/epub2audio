from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from ..library.catalog import find_book_folder, scan_library
from ..library.id3 import read_chapter_tags


router = APIRouter(prefix="/api/library")


@router.get("")
def list_library(request: Request):
    service = request.app.state.service
    return {"books": scan_library(service.library_root)}


@router.get("/{book_id}/cover")
def library_cover(request: Request, book_id: str):
    service = request.app.state.service
    folder = find_book_folder(service.library_root, book_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="书架中不存在这本有声书")
    for path in sorted(folder.glob("*.mp3")):
        try:
            tags = read_chapter_tags(path)
        except Exception:
            continue
        if tags.cover:
            return Response(
                content=tags.cover,
                media_type=tags.cover_mime or "image/jpeg",
            )
    raise HTTPException(status_code=404, detail="封面不存在")


@router.get("/{book_id}/tracks/{filename}")
def library_track(request: Request, book_id: str, filename: str):
    service = request.app.state.service
    folder = find_book_folder(service.library_root, book_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="书架中不存在这本有声书")
    if filename != Path(filename).name:
        raise HTTPException(status_code=404, detail="章节文件不存在")
    path = folder / filename
    if path.suffix.lower() != ".mp3" or not path.is_file():
        raise HTTPException(status_code=404, detail="章节文件不存在")
    return FileResponse(
        path,
        media_type="audio/mpeg",
        headers={"Accept-Ranges": "bytes"},
    )
