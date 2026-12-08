from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from ..errors import ReviewError
from ..fs import new_job_id
from ..library.id3 import read_chapter_tags
from ..pipeline.job_service import JobService
from ..text import safe_filename
from .events import status_stream
from .schemas import (
    ApproveRequest,
    BookMetadataUpdate,
    SelectionUpdate,
    SynthesizeRequest,
    TextUpdate,
)


router = APIRouter(prefix="/api/jobs")


def _service(request: Request) -> JobService:
    return request.app.state.service


def _not_found(job_id: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"任务不存在: {job_id}")


@router.post("")
async def create_job(request: Request, file: UploadFile = File(...)):
    service = _service(request)
    filename = file.filename or ""
    if not filename.lower().endswith(".epub"):
        raise HTTPException(status_code=400, detail="只接受 .epub 文件")
    job_id = new_job_id()
    upload_dir = service.config.uploads_dir / job_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    source = upload_dir / "source.epub"
    max_bytes = service.config.limits.max_epub_mb * 1024 * 1024
    size = 0
    try:
        with source.open("wb") as handle:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"EPUB 超过 {service.config.limits.max_epub_mb} MB 限制",
                    )
                handle.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="上传文件为空")
        if not zipfile.is_zipfile(source):
            raise HTTPException(status_code=400, detail="文件不是有效的 EPUB/ZIP")
        service.create_pending(source, job_id)
    except Exception:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise
    finally:
        await file.close()

    service.start_extraction(job_id, source)
    return {"job_id": job_id, "status": "QUEUED"}


@router.get("")
def list_jobs(request: Request):
    return {"jobs": _service(request).list_jobs()}


@router.get("/{job_id}")
def get_job(request: Request, job_id: str):
    service = _service(request)
    try:
        status = service.status(job_id)
    except ReviewError as exc:
        raise _not_found(job_id) from exc
    try:
        job = service.load(job_id)
    except ReviewError:
        job = None
    if job:
        status = {
            **status,
            "book": {
                "title": job.data.title,
                "author": job.data.author,
                "language": job.data.language,
                "book_folder": job.data.book_folder,
                "chapters": len(job.data.chapters),
                "cover_source": job.data.cover_source,
            },
            "selection": job.selection(),
            "warnings": job.data.warnings,
        }
    return status


@router.put("/{job_id}/book")
def update_book(
    request: Request,
    job_id: str,
    payload: BookMetadataUpdate,
):
    service = _service(request)
    try:
        job = service.load(job_id)
        return service.update_book(job, payload.title, payload.author)
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/{job_id}")
def delete_job(
    request: Request,
    job_id: str,
):
    service = _service(request)
    try:
        service.load(job_id)
    except ReviewError as exc:
        raise _not_found(job_id) from exc
    try:
        return service.delete_job(job_id)
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{job_id}/events")
async def job_events(request: Request, job_id: str):
    service = _service(request)
    try:
        service.status(job_id)
    except ReviewError as exc:
        raise _not_found(job_id) from exc
    return StreamingResponse(
        status_stream(
            request,
            service,
            job_id,
            heartbeat_seconds=service.config.server.sse_heartbeat_seconds,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/{job_id}/chapters")
def list_chapters(request: Request, job_id: str):
    service = _service(request)
    try:
        job = service.load(job_id)
    except ReviewError as exc:
        raise _not_found(job_id) from exc
    return {"chapters": service.chapters(job), "selection": job.selection()}


@router.get("/{job_id}/chapters/{chapter_id}")
def get_chapter(request: Request, job_id: str, chapter_id: str):
    service = _service(request)
    try:
        job = service.load(job_id)
        return service.chapter_detail(job, chapter_id)
    except ReviewError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/{job_id}/chapters/{chapter_id}")
def update_chapter(
    request: Request,
    job_id: str,
    chapter_id: str,
    payload: TextUpdate,
):
    service = _service(request)
    try:
        job = service.load(job_id)
        return service.save_chapter(
            job,
            chapter_id,
            payload.text,
            payload.base_sha256,
            title=payload.title,
        )
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.put("/{job_id}/selection")
def update_selection(
    request: Request,
    job_id: str,
    payload: SelectionUpdate,
):
    service = _service(request)
    try:
        job = service.load(job_id)
        selected = service.set_selection(job, payload.chapter_ids)
        return {"selected_chapter_ids": selected}
    except ReviewError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{job_id}/chapters/{chapter_id}/approve")
def approve_chapter(request: Request, job_id: str, chapter_id: str):
    service = _service(request)
    try:
        job = service.load(job_id)
        return service.approve_chapter(job, chapter_id)
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{job_id}/approve")
def approve_selection(
    request: Request,
    job_id: str,
    payload: ApproveRequest | None = None,
):
    service = _service(request)
    try:
        job = service.load(job_id)
        chapter_ids = payload.chapter_ids if payload else None
        if chapter_ids is not None:
            service.set_selection(job, chapter_ids)
        return service.approve(job, chapter_ids)
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{job_id}/synthesize")
async def synthesize(
    request: Request,
    job_id: str,
    payload: SynthesizeRequest | None = None,
):
    service = _service(request)
    try:
        job = service.load(job_id)
        data = payload or SynthesizeRequest()
        if data.chapter_ids is not None:
            service.set_selection(job, data.chapter_ids)
        service.approve(job)
        service.start_background(
            job_id,
            provider=data.provider,
            voice=data.voice,
            speed=data.speed,
            max_chars=data.max_chars_per_segment,
        )
        return {"job_id": job_id, "status": "SYNTHESIZING"}
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{job_id}/cancel")
def cancel_job(request: Request, job_id: str):
    service = _service(request)
    try:
        return service.cancel(job_id)
    except ReviewError as exc:
        raise _not_found(job_id) from exc


@router.post("/{job_id}/resume")
async def resume_job(request: Request, job_id: str):
    service = _service(request)
    try:
        service.load(job_id)
        service.start_background(job_id, resume=True)
        return {"job_id": job_id, "status": "QUEUED"}
    except ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{job_id}/result")
def get_result(request: Request, job_id: str):
    service = _service(request)
    try:
        return service.result(job_id)
    except ReviewError as exc:
        raise _not_found(job_id) from exc


def _chapter_audio_path(service: JobService, job_id: str, chapter_id: str) -> Path:
    job = service.load(job_id)
    chapter = job.data.chapter(chapter_id)
    folder = service.library_root / job.data.book_folder
    for path in folder.glob("*.mp3"):
        try:
            if read_chapter_tags(path).track == chapter.track:
                return path
        except Exception:
            continue
    raise HTTPException(status_code=404, detail="章节音频尚未生成")


@router.get("/{job_id}/chapters/{chapter_id}/audio")
def chapter_audio(request: Request, job_id: str, chapter_id: str):
    service = _service(request)
    path = _chapter_audio_path(service, job_id, chapter_id)
    return FileResponse(path, media_type="audio/mpeg", filename=path.name)


@router.get("/{job_id}/chapters/{chapter_id}/download")
def chapter_download(request: Request, job_id: str, chapter_id: str):
    service = _service(request)
    path = _chapter_audio_path(service, job_id, chapter_id)
    return FileResponse(
        path,
        media_type="audio/mpeg",
        filename=path.name,
    )


@router.get("/{job_id}/cover")
def job_cover(request: Request, job_id: str):
    service = _service(request)
    job = service.load(job_id)
    folder = service.library_root / job.data.book_folder
    for path in folder.glob("*.mp3"):
        try:
            tags = read_chapter_tags(path)
        except Exception:
            continue
        if tags.cover:
            return Response(content=tags.cover, media_type="image/jpeg")
    if job.cover_path.is_file():
        return Response(content=job.cover_path.read_bytes(), media_type="image/jpeg")
    raise HTTPException(status_code=404, detail="封面不存在")


@router.get("/{job_id}/download")
def download_album(request: Request, job_id: str):
    service = _service(request)
    job = service.load(job_id)
    folder = service.library_root / job.data.book_folder
    files = sorted(folder.glob("*.mp3"))
    if not files:
        raise HTTPException(status_code=404, detail="没有可下载的 MP3")
    temp_dir = job.temp_dir
    temp_dir.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        prefix="album-", suffix=".zip", dir=temp_dir, delete=False
    )
    handle.close()
    archive_path = Path(handle.name)
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, arcname=f"{safe_filename(job.data.title)}/{path.name}")
    filename = f"{safe_filename(job.data.title, 'album')}.zip"
    return FileResponse(
        archive_path,
        media_type="application/zip",
        filename=filename,
        background=BackgroundTask(archive_path.unlink, missing_ok=True),
    )
