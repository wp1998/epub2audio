from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

from epub2mp3.api.app import create_app
from epub2mp3.config import load_config
from conftest import write_epub3


def _client(tmp_path: Path) -> TestClient:
    config = load_config()
    config = replace(
        config,
        root=tmp_path,
        work_dir=tmp_path / ".work",
        library_dir=tmp_path / "library",
        server=replace(config.server, uploads_dir=tmp_path / "uploads"),
    )
    config = replace(
        config,
        tts=replace(config.tts, provider="mock", max_retries=1, concurrency=2),
        cache=replace(config.cache, directory=tmp_path / ".cache"),
    )
    return TestClient(create_app(config))


def _wait_for_job(client: TestClient, job_id: str, target: str = "AWAITING_REVIEW") -> dict:
    import time

    state = {}
    last_response = None
    for _ in range(60):
        response = client.get(f"/api/jobs/{job_id}")
        last_response = response
        if response.status_code != 200:
            time.sleep(0.1)
            continue
        state = response.json()
        if state.get("status") == target:
            return state
        time.sleep(0.1)
    if last_response is not None and last_response.status_code != 200:
        return {
            "status": f"HTTP {last_response.status_code}",
            "detail": last_response.text,
        }
    return state


def test_upload_and_chapter_list(tmp_path: Path):
    epub = write_epub3(tmp_path / "api.epub")
    with _client(tmp_path) as client:
        with epub.open("rb") as handle:
            response = client.post(
                "/api/jobs",
                files={"file": ("api.epub", handle, "application/epub+zip")},
            )
        assert response.status_code == 200, response.text
        job_id = response.json()["job_id"]
        for _ in range(50):
            status = client.get(f"/api/jobs/{job_id}").json()
            if status["status"] == "AWAITING_REVIEW":
                break
            import time

            time.sleep(0.1)
        assert status["status"] == "AWAITING_REVIEW", status
        chapters = client.get(f"/api/jobs/{job_id}/chapters")
        assert chapters.status_code == 200
        data = chapters.json()
        assert len(data["chapters"]) == 2
        assert len(data["selection"]) == 2
        assert data["chapters"][0]["preview_start"]


def test_upload_rejects_non_epub(tmp_path: Path):
    with _client(tmp_path) as client:
        response = client.post(
            "/api/jobs",
            files={"file": ("bad.txt", b"hello", "text/plain")},
        )
        assert response.status_code == 400


def test_library_api_reads_id3_after_job_deletion(tmp_path: Path):
    epub = write_epub3(tmp_path / "shelf.epub")
    with _client(tmp_path) as client:
        service = client.app.state.service
        job = service.extract(epub)
        service.approve(job)
        result = asyncio.run(service.synthesize(job.job_id, max_chars=1000))
        assert result["errors"] == []

        response = client.get("/api/library")
        assert response.status_code == 200
        books = response.json()["books"]
        assert len(books) == 1
        book = books[0]
        assert book["title"] == "测试之书"
        assert book["author"] == "示例作者"
        assert book["track_count"] == 2
        assert client.get(f"/api/library/{book['id']}/cover").status_code == 200
        track = client.get(
            f"/api/library/{book['id']}/tracks/{quote(book['tracks'][0]['filename'])}"
        )
        assert track.status_code == 200
        assert track.headers["content-type"].startswith("audio/mpeg")
        assert len(track.content) == book["tracks"][0]["size_bytes"]

        service.delete_job(job.job_id)
        books_after_delete = client.get("/api/library").json()["books"]
        assert len(books_after_delete) == 1
        assert books_after_delete[0]["id"] == book["id"]


def test_static_web_ui_is_served(tmp_path: Path):
    with _client(tmp_path) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "Epub2Audio" in response.text
        assert 'id="bookEditor"' in response.text
        assert 'id="deliverySummary"' in response.text
        assert 'id="reviewHeading"' in response.text
        assert 'id="deleteJobButton"' in response.text
        assert 'id="deletePanel"' in response.text
        assert 'id="jobSearchInput"' in response.text
        assert 'id="jobStatusFilter"' in response.text
        assert 'id="conversionNavButton"' in response.text
        assert 'id="libraryNavButton"' in response.text
        assert 'id="libraryGrid"' in response.text
        assert 'id="libraryBookView"' in response.text
        assert 'id="libraryAudio"' in response.text
        assert 'id="libraryChapterList"' in response.text
        assert 'id="deleteLibraryInput"' not in response.text
        assert 'id="resultPanel"' not in response.text
        assert 'id="approveButton"' not in response.text
        assert "确认所选章节" not in response.text
        script = client.get("/app.js")
        assert script.status_code == 200
        assert "chapter-mp3" in script.text
        assert "renderDeliverySummary" in script.text
        assert "renderJobList" in script.text
        assert "JOB_STATUS_FILTERS" in script.text
        assert "loadLibrary" in script.text
        assert "renderLibrary" in script.text
        assert "loadLibraryBook" in script.text
        assert "playLibraryTrack" in script.text
        assert "LIBRARY_PROGRESS_PREFIX" in script.text
        assert "localStorage" in script.text
        assert "reviewHeading" in script.text
        assert "delivery-cover" not in script.text
        assert 'method: "DELETE"' in script.text
        assert "delete_library=" not in script.text


def test_api_partial_review_and_synthesis(tmp_path: Path):
    epub = write_epub3(tmp_path / "flow.epub")
    with _client(tmp_path) as client:
        with epub.open("rb") as handle:
            job_id = client.post(
                "/api/jobs",
                files={"file": ("flow.epub", handle, "application/epub+zip")},
            ).json()["job_id"]
        import time

        for _ in range(60):
            state = client.get(f"/api/jobs/{job_id}").json()
            if state["status"] == "AWAITING_REVIEW":
                break
            time.sleep(0.1)
        chapters = client.get(f"/api/jobs/{job_id}/chapters").json()["chapters"]
        chosen = chapters[1]["chapter_id"]
        detail = client.get(f"/api/jobs/{job_id}/chapters/{chosen}").json()
        renamed = client.put(
            f"/api/jobs/{job_id}/chapters/{chosen}",
            json={
                "text": detail["text"],
                "title": "重命名章节",
                "base_sha256": detail["base_sha256"],
            },
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["title"] == "重命名章节"
        response = client.post(
            f"/api/jobs/{job_id}/synthesize",
            json={"chapter_ids": [chosen]},
        )
        assert response.status_code == 200, response.text
        for _ in range(100):
            state = client.get(f"/api/jobs/{job_id}").json()
            if state["status"] in {"COMPLETED", "FAILED"}:
                break
            time.sleep(0.1)
        assert state["status"] == "COMPLETED", state
        result = client.get(f"/api/jobs/{job_id}/result").json()
        assert result["track_count"] == 1
        assert result["partial"] is True
        assert client.get(f"/api/jobs/{job_id}/chapters/{chosen}/audio").status_code == 200
        chapters = client.get(f"/api/jobs/{job_id}/chapters").json()["chapters"]
        generated = next(item for item in chapters if item["chapter_id"] == chosen)
        assert generated["mp3"]["size_bytes"] > 0
        assert generated["mp3"]["duration_ms"] > 0
        assert generated["title"] == "重命名章节"
        assert generated["mp3"]["file"].startswith("02-重命名章节")
        completed_detail = client.get(
            f"/api/jobs/{job_id}/chapters/{chosen}"
        ).json()
        rejected = client.put(
            f"/api/jobs/{job_id}/chapters/{chosen}",
            json={
                "text": completed_detail["text"],
                "title": "完成后不应修改",
                "base_sha256": completed_detail["base_sha256"],
            },
        )
        assert rejected.status_code == 409
        assert "只能查看" in rejected.json()["detail"]
        selection_rejected = client.put(
            f"/api/jobs/{job_id}/selection",
            json={"chapter_ids": []},
        )
        assert selection_rejected.status_code == 400
        assert "不可修改" in selection_rejected.json()["detail"]
        completed_chapters = client.get(f"/api/jobs/{job_id}/chapters").json()
        assert completed_chapters["selection"] == [chosen]
        assert client.get(
            f"/api/jobs/{job_id}/chapters/{chosen}/download"
        ).status_code == 200

        response = client.put(
            f"/api/jobs/{job_id}/book",
            json={"title": "修改后的有声书", "author": "修改后的作者"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["updated_mp3"] == 1
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["book"]["title"] == "修改后的有声书"
        assert job["book"]["author"] == "修改后的作者"
        library = client.get("/api/library").json()["books"]
        assert len(library) == 1
        shelf_book = library[0]
        assert shelf_book["title"] == "修改后的有声书"
        assert shelf_book["author"] == "修改后的作者"
        assert shelf_book["track_count"] == 1
        assert shelf_book["tracks"][0]["filename"].startswith("02-重命名章节")
        assert client.get(
            f"/api/library/{shelf_book['id']}/cover"
        ).status_code == 200
        assert client.get(
            f"/api/jobs/{job_id}/chapters/{chosen}/audio"
        ).status_code == 200
        assert client.get(f"/api/jobs/{job_id}/download").status_code == 200
        assert client.put(
            f"/api/jobs/{job_id}/book",
            json={"title": "   ", "author": "作者"},
        ).status_code == 409


def test_api_delete_job_keeps_library_by_default(tmp_path: Path):
    epub = write_epub3(tmp_path / "delete-default.epub")
    with _client(tmp_path) as client:
        with epub.open("rb") as handle:
            job_id = client.post(
                "/api/jobs",
                files={"file": ("delete-default.epub", handle, "application/epub+zip")},
            ).json()["job_id"]
        job = _wait_for_job(client, job_id)
        assert job["status"] == "AWAITING_REVIEW"
        service = client.app.state.service
        library_folder = service.library_root / job["book"]["book_folder"]
        library_folder.mkdir(parents=True)
        (library_folder / "01.mp3").write_bytes(b"mp3")

        response = client.delete(f"/api/jobs/{job_id}")

        assert response.status_code == 200, response.text
        assert response.json()["library_preserved"] is True
        assert not (service.work_root / job_id).exists()
        assert not (service.config.uploads_dir / job_id).exists()
        assert library_folder.is_dir()
        assert client.get(f"/api/jobs/{job_id}").status_code == 404


def test_api_delete_job_ignores_library_query_flag(tmp_path: Path):
    epub = write_epub3(tmp_path / "delete-library-flag.epub")
    with _client(tmp_path) as client:
        with epub.open("rb") as handle:
            job_id = client.post(
                "/api/jobs",
                files={"file": ("delete-library-flag.epub", handle, "application/epub+zip")},
            ).json()["job_id"]
        job = _wait_for_job(client, job_id)
        service = client.app.state.service
        library_folder = service.library_root / job["book"]["book_folder"]
        library_folder.mkdir(parents=True)
        (library_folder / "01.mp3").write_bytes(b"mp3")

        response = client.delete(
            f"/api/jobs/{job_id}",
            params={"delete_library": "true"},
        )

        assert response.status_code == 200, response.text
        assert response.json()["library_preserved"] is True
        assert library_folder.is_dir()


def test_api_delete_job_returns_404_and_rejects_running_job(tmp_path: Path):
    epub = write_epub3(tmp_path / "delete-running.epub")
    with _client(tmp_path) as client:
        assert client.delete("/api/jobs/not-found").status_code == 404
        with epub.open("rb") as handle:
            job_id = client.post(
                "/api/jobs",
                files={"file": ("delete-running.epub", handle, "application/epub+zip")},
            ).json()["job_id"]
        job = _wait_for_job(client, job_id)
        assert job["status"] == "AWAITING_REVIEW"
        service = client.app.state.service
        service.load(job_id).update_status(status="PARSING")

        response = client.delete(f"/api/jobs/{job_id}")

        assert response.status_code == 409
        assert "正在处理" in response.json()["detail"]
        assert (service.work_root / job_id).is_dir()
