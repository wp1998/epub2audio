from __future__ import annotations

import os
import subprocess
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe

from ..config import AudioConfig
from ..errors import AudioError


def ffmpeg_path() -> str:
    return get_ffmpeg_exe()


def _run(command: list[str], timeout: int = 300) -> None:
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        message = (result.stderr or "").strip()
        raise AudioError(f"FFmpeg 执行失败: {message[-1200:]}")


def _silence_file(work_dir: Path, milliseconds: int) -> Path:
    path = work_dir / f"silence-{milliseconds}ms.wav"
    if path.is_file() and path.stat().st_size > 44:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            ffmpeg_path(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=mono",
            "-t",
            f"{milliseconds / 1000:.3f}",
            "-c:a",
            "pcm_s16le",
            str(path),
        ]
    )
    return path


def _to_pcm(source: Path, target: Path) -> Path:
    if (
        target.is_file()
        and target.stat().st_size > 44
        and target.stat().st_mtime >= source.stat().st_mtime
    ):
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            ffmpeg_path(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-ar",
            "44100",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(target),
        ]
    )
    return target


def _concat_quote(path: Path) -> str:
    value = path.resolve().as_posix().replace("'", "'\\''")
    return f"file '{value}'"


def assemble_chapter(
    segment_paths: list[Path],
    output: Path,
    config: AudioConfig,
    work_dir: Path,
) -> Path:
    if not segment_paths:
        raise AudioError("章节没有可拼装的音频片段")
    work_dir.mkdir(parents=True, exist_ok=True)
    intro = _silence_file(work_dir, 250)
    paragraph = _silence_file(work_dir, config.paragraph_gap_ms)
    outro = _silence_file(work_dir, 600)
    pcm_dir = work_dir / "pcm"
    pcm_files: list[Path] = [intro]
    for index, source in enumerate(segment_paths):
        if not source.is_file() or source.stat().st_size == 0:
            raise AudioError(f"TTS 片段缺失或为空: {source}")
        pcm_files.append(_to_pcm(source, pcm_dir / f"{index:04d}.wav"))
        if index < len(segment_paths) - 1:
            pcm_files.append(paragraph)
    pcm_files.append(outro)
    list_path = work_dir / "concat.txt"
    list_path.write_text(
        "\n".join(_concat_quote(path) for path in pcm_files) + "\n",
        encoding="utf-8",
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_name(f".{output.stem}.part.mp3")
    base = [
        ffmpeg_path(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-map_metadata",
        "-1",
        "-ar",
        str(config.sample_rate),
        "-ac",
        str(config.channels),
        "-c:a",
        "libmp3lame",
        "-b:a",
        f"{config.bitrate_kbps}k",
    ]
    loudnorm = (
        f"loudnorm=I={config.loudness_lufs}:"
        f"TP={config.true_peak_db}:LRA=11"
    )
    try:
        _run([*base, "-af", loudnorm, str(temp)])
    except AudioError:
        _run([*base, str(temp)])
    if not temp.is_file() or temp.stat().st_size == 0:
        raise AudioError("FFmpeg 未生成有效 MP3")
    os.replace(temp, output)
    return output

