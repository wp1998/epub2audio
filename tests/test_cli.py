from __future__ import annotations

import json
import socket
from pathlib import Path

from epub2mp3.cli import build_parser, main
from epub2mp3.config import load_config
from epub2mp3.pipeline.job_service import JobService
from conftest import write_epub3


def _write_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text(
        f"""
[work]
directory = "{(tmp_path / '.work').as_posix()}"

[library]
root = "{(tmp_path / 'library').as_posix()}"

[cache]
directory = "{(tmp_path / '.cache').as_posix()}"

[tts]
provider = "mock"
voice = "zh-CN-YunjianNeural"
max_chars_per_segment = 1000
max_retries = 1
concurrency = 2
""",
        encoding="utf-8",
    )
    return config


def test_all_commands_are_registered():
    parser = build_parser()
    commands = {
        "serve",
        "inspect",
        "extract",
        "review",
        "approve",
        "synthesize",
        "convert",
        "verify",
        "status",
        "resume",
        "cancel",
        "delete",
        "repair",
        "cache",
        "doctor",
    }
    for command in commands:
        assert parser.parse_args(_minimal_args(command))


def test_serve_status_and_stop_arguments_are_registered():
    parser = build_parser()
    assert parser.parse_args(["serve"]).action == "start"
    assert parser.parse_args(["serve", "status"]).action == "status"
    assert parser.parse_args(["serve", "stop"]).action == "stop"
    assert parser.parse_args(["serve", "--status"]).status is True
    assert parser.parse_args(["serve", "--stop"]).stop is True


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_serve_status_reports_stopped(tmp_path: Path, capsys):
    config = _write_config(tmp_path)
    code = main(
        [
            "serve",
            "status",
            "--config",
            str(config),
            "--port",
            str(_free_port()),
            "--json",
        ]
    )
    assert code == 1
    value = json.loads(capsys.readouterr().out)
    assert value["running"] is False
    assert value["healthy"] is False


def test_serve_stop_is_idempotent(tmp_path: Path, capsys):
    config = _write_config(tmp_path)
    code = main(
        [
            "serve",
            "stop",
            "--config",
            str(config),
            "--port",
            str(_free_port()),
        ]
    )
    assert code == 0
    assert "服务未运行" in capsys.readouterr().out


def test_serve_status_clears_stale_state(tmp_path: Path, capsys):
    config_path = _write_config(tmp_path)
    config = load_config(config_path)
    port = _free_port()
    state_path = config.resolved_work_dir / "server.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps(
            {
                "service": "epub2mp3",
                "pid": 999999,
                "process_start": 0,
                "host": "127.0.0.1",
                "port": port,
            }
        ),
        encoding="utf-8",
    )

    code = main(
        [
            "serve",
            "status",
            "--config",
            str(config_path),
            "--port",
            str(port),
            "--json",
        ]
    )

    assert code == 1
    value = json.loads(capsys.readouterr().out)
    assert value["running"] is False
    assert value["pid"] is None
    assert not state_path.exists()


def test_serve_status_rejects_conflicting_actions(tmp_path: Path, capsys):
    config = _write_config(tmp_path)
    code = main(
        [
            "serve",
            "--status",
            "--stop",
            "--config",
            str(config),
        ]
    )
    assert code == 2
    assert "不能同时使用" in capsys.readouterr().err


def _minimal_args(command: str) -> list[str]:
    if command in {"inspect", "extract", "convert"}:
        return [command, "book.epub"]
    if command == "cache":
        return [command, "prune"]
    if command in {"doctor", "serve"}:
        return [command]
    if command == "verify":
        return [command, "album"]
    if command == "repair":
        return [command, "album"]
    return [command, "job-id"]


def test_inspect_rejects_max_chars_above_hard_limit(tmp_path: Path, capsys):
    epub = write_epub3(tmp_path / "cli.epub")
    config = _write_config(tmp_path)
    code = main(["convert", str(epub), "--config", str(config), "--max-chars", "1001"])
    assert code == 2
    assert "1..1000" in capsys.readouterr().err


def test_cli_mock_conversion(tmp_path: Path, capsys):
    epub = write_epub3(tmp_path / "cli.epub")
    config = _write_config(tmp_path)
    code = main(
        [
            "convert",
            str(epub),
            "--config",
            str(config),
            "--provider",
            "mock",
            "--yes",
        ]
    )
    assert code == 0
    output = capsys.readouterr().out
    assert "专辑: 测试之书" in output
    files = list((tmp_path / "library" / "测试之书").glob("*.mp3"))
    assert len(files) == 2


def test_cli_inspect_json(tmp_path: Path, capsys):
    epub = write_epub3(tmp_path / "inspect.epub")
    code = main(["inspect", str(epub), "--json"])
    assert code == 0
    assert '"chapters": 2' in capsys.readouterr().out


def test_cli_delete_keeps_library_by_default(tmp_path: Path, capsys):
    epub = write_epub3(tmp_path / "delete-default.epub")
    config_path = _write_config(tmp_path)
    config = load_config(config_path)
    service = JobService(config)
    job = service.extract(epub)
    library_folder = config.resolved_library_dir / job.data.book_folder
    library_folder.mkdir(parents=True)
    (library_folder / "01.mp3").write_bytes(b"mp3")

    code = main(["delete", job.job_id, "--config", str(config_path), "--yes"])

    assert code == 0
    assert not job.root.exists()
    assert library_folder.is_dir()
    output = capsys.readouterr().out
    assert "已删除任务" in output
    assert "已生成图书和 MP3 未删除" in output
