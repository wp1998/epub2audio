from __future__ import annotations

from ..config import TtsConfig
from ..errors import ConfigError
from .base import TTSProvider
from .edge import EdgeTTSProvider
from .mock import MockTTSProvider


def create_provider(name: str, config: TtsConfig) -> TTSProvider:
    normalized = name.strip().lower()
    if normalized == "edge":
        return EdgeTTSProvider(timeout_seconds=config.timeout_seconds)
    if normalized in {"mock", "test"}:
        return MockTTSProvider()
    raise ConfigError(f"不支持的 TTS 供应商: {name}（当前支持 edge、mock）")

