from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class SynthesisRequest:
    text: str
    voice: str
    model: str | None
    speed: float
    output_path: Path


@dataclass(frozen=True)
class SynthesisResult:
    path: Path
    duration_ms: int | None
    format: str
    provider_request_id: str | None = None


class TTSProvider(Protocol):
    name: str
    max_chars: int
    supports_ssml: bool
    supports_speed: bool

    async def synthesize(self, request: SynthesisRequest) -> SynthesisResult:
        ...

