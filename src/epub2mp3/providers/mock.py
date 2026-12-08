from __future__ import annotations

import subprocess
from pathlib import Path

from imageio_ffmpeg import get_ffmpeg_exe

from ..errors import SynthesisError
from .base import SynthesisRequest, SynthesisResult


class MockTTSProvider:
    """Deterministic local provider used by tests and offline smoke checks."""

    name = "mock"
    max_chars = 1000
    supports_ssml = False
    supports_speed = True

    async def synthesize(self, request: SynthesisRequest) -> SynthesisResult:
        if len(request.text) > self.max_chars:
            raise SynthesisError("Mock TTS 批次超过 1000 字符")
        output = Path(request.output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        duration = max(0.6, min(4.0, len(request.text) / 20))
        result = subprocess.run(
            [
                get_ffmpeg_exe(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=24000",
                "-t",
                f"{duration:.2f}",
                "-ac",
                "1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "48k",
                str(output),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0 or not output.is_file():
            raise SynthesisError(f"Mock TTS 生成失败: {result.stderr.strip()}")
        return SynthesisResult(
            path=output,
            duration_ms=int(duration * 1000),
            format="mp3",
        )

