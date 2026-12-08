from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from ..config import AppConfig
from ..errors import EpubError, ReviewError
from ..pipeline.job_service import JobService
from .library_routes import router as library_router
from .routes import router


def create_app(config: AppConfig) -> FastAPI:
    app = FastAPI(
        title="Epub2Audio",
        description="为EPUB制作有声书",
        version="0.1.0",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.service = JobService(config)
    app.include_router(library_router)
    app.include_router(router)

    @app.exception_handler(EpubError)
    async def epub_error_handler(_, exc: EpubError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(ReviewError)
    async def review_error_handler(_, exc: ReviewError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/api/health")
    def health():
        return {"ok": True, "service": "epub2mp3"}

    web_dir = Path(__file__).resolve().parent.parent / "web"
    if web_dir.is_dir():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    return app
