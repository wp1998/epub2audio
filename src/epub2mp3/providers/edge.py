from __future__ import annotations

import asyncio
from pathlib import Path

from ..errors import SynthesisError
from .base import SynthesisRequest, SynthesisResult


class EdgeTTSProvider:
    name = "edge"
    max_chars = 1000
    supports_ssml = False
    supports_speed = True

    def __init__(self, timeout_seconds: int = 60):
        self.timeout_seconds = timeout_seconds

    async def synthesize(self, request: SynthesisRequest) -> SynthesisResult:
        if len(request.text) > self.max_chars:
            raise SynthesisError(
                f"TTS 批次超过 {self.max_chars} 字符: {len(request.text)}"
            )
        try:
            import edge_tts
        except ImportError as exc:
            raise SynthesisError("未安装 edge-tts") from exc
        percentage = round((request.speed - 1.0) * 100)
        rate = f"{percentage:+d}%"
        output = Path(request.output_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        temp = output.with_name(f".{output.name}.part")
        temp.unlink(missing_ok=True)

        async def _save() -> None:
            communicate = edge_tts.Communicate(
                request.text,
                request.voice,
                rate=rate,
            )
            await communicate.save(str(temp))

        try:
            await asyncio.wait_for(_save(), timeout=self.timeout_seconds)
        except asyncio.TimeoutError as exc:
            temp.unlink(missing_ok=True)
            raise SynthesisError(
                f"edge-tts 请求超时（{self.timeout_seconds} 秒）"
            ) from exc
        except Exception as exc:
            temp.unlink(missing_ok=True)
            raise SynthesisError(f"edge-tts 合成失败: {exc}") from exc
        if not temp.is_file() or temp.stat().st_size == 0:
            temp.unlink(missing_ok=True)
            raise SynthesisError("edge-tts 未返回有效音频")
        temp.replace(output)
        return SynthesisResult(path=output, duration_ms=None, format="mp3")

