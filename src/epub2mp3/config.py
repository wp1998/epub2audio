from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 compatibility
    import tomli as tomllib  # type: ignore[no-redef]

from .errors import ConfigError


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    workers: int = 1
    uploads_dir: Path = Path("uploads")
    sse_heartbeat_seconds: int = 15


@dataclass(frozen=True)
class TtsConfig:
    provider: str = "edge"
    voice: str = "zh-CN-YunjianNeural"
    model: str = ""
    language: str = "zh-CN"
    speed: float = 1.0
    concurrency: int = 3
    max_chars_per_segment: int = 1000
    timeout_seconds: int = 60
    max_retries: int = 4


@dataclass(frozen=True)
class CoverConfig:
    mode: str = "auto"
    max_width: int = 400
    max_height: int = 600
    max_size_kb: int = 300
    jpeg_quality: int = 88
    font_path: Path | None = None


@dataclass(frozen=True)
class ReviewConfig:
    required: bool = True
    default_select_all: bool = True
    allow_partial: bool = True
    require_selected_approved: bool = True
    preview_chars: int = 120
    text_encoding: str = "utf-8"
    autosave_seconds: int = 2


@dataclass(frozen=True)
class AudioConfig:
    bitrate_kbps: int = 96
    sample_rate: int = 44100
    channels: int = 1
    loudness_lufs: float = -19.0
    true_peak_db: float = -3.0
    paragraph_gap_ms: int = 450
    chapter_gap_ms: int = 1500


@dataclass(frozen=True)
class CacheConfig:
    enabled: bool = True
    directory: Path = Path(".cache/tts")
    max_size_gb: float = 5.0


@dataclass(frozen=True)
class LimitsConfig:
    max_epub_mb: int = 200
    max_uncompressed_mb: int = 1024
    max_entries: int = 5000
    max_chars: int = 2_000_000


@dataclass(frozen=True)
class VerifyConfig:
    size_check_enabled: bool = True
    size_ratio_min: float = 0.4
    size_ratio_max: float = 2.5
    chars_per_second_zh: float = 4.0
    chars_per_second_en: float = 12.0
    chars_per_second_default: float = 6.0
    fixed_overhead_seconds: float = 2.0
    id3_overhead_bytes: int = 4096


@dataclass(frozen=True)
class AppConfig:
    root: Path
    server: ServerConfig = field(default_factory=ServerConfig)
    tts: TtsConfig = field(default_factory=TtsConfig)
    cover: CoverConfig = field(default_factory=CoverConfig)
    review: ReviewConfig = field(default_factory=ReviewConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    verify: VerifyConfig = field(default_factory=VerifyConfig)
    cache: CacheConfig = field(default_factory=CacheConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    work_dir: Path = Path(".work")
    library_dir: Path = Path("library")

    @property
    def uploads_dir(self) -> Path:
        path = self.server.uploads_dir
        return path if path.is_absolute() else self.root / path

    @property
    def resolved_work_dir(self) -> Path:
        return self.work_dir if self.work_dir.is_absolute() else self.root / self.work_dir

    @property
    def resolved_library_dir(self) -> Path:
        return self.library_dir if self.library_dir.is_absolute() else self.root / self.library_dir


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name, {})
    return value if isinstance(value, dict) else {}


def _path(value: Any, root: Path) -> Path | None:
    if value in (None, ""):
        return None
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else root / path


def load_config(path: str | Path | None = None) -> AppConfig:
    config_path = Path(path).expanduser().resolve() if path else None
    if config_path is None:
        candidate = Path.cwd() / "config.toml"
        config_path = candidate if candidate.exists() else None

    root = config_path.parent if config_path else Path.cwd().resolve()
    data: dict[str, Any] = {}
    if config_path:
        try:
            with config_path.open("rb") as handle:
                data = tomllib.load(handle)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"无法读取配置文件 {config_path}: {exc}") from exc

    server = _section(data, "server")
    tts = _section(data, "tts")
    cover = _section(data, "cover")
    review = _section(data, "review")
    audio = _section(data, "audio")
    verify = _section(data, "verify")
    cache = _section(data, "cache")
    limits = _section(data, "limits")
    library = _section(data, "library")
    work = _section(data, "work")

    try:
        result = AppConfig(
            root=root,
            server=ServerConfig(
                host=str(server.get("host", "127.0.0.1")),
                port=int(server.get("port", 8000)),
                workers=int(server.get("workers", 1)),
                uploads_dir=(
                    _path(server.get("uploads_dir", "uploads"), root)
                    or root / "uploads"
                ),
                sse_heartbeat_seconds=int(
                    server.get("sse_heartbeat_seconds", 15)
                ),
            ),
            tts=TtsConfig(
                provider=str(tts.get("provider", "edge")),
                voice=str(tts.get("voice", "zh-CN-YunjianNeural")),
                model=str(tts.get("model", "")),
                language=str(tts.get("language", "zh-CN")),
                speed=float(tts.get("speed", 1.0)),
                concurrency=int(tts.get("concurrency", 3)),
                max_chars_per_segment=int(tts.get("max_chars_per_segment", 1000)),
                timeout_seconds=int(tts.get("timeout_seconds", 60)),
                max_retries=int(tts.get("max_retries", 4)),
            ),
            cover=CoverConfig(
                mode=str(cover.get("mode", "auto")),
                max_width=int(cover.get("max_width", 400)),
                max_height=int(cover.get("max_height", 600)),
                max_size_kb=int(cover.get("max_size_kb", 300)),
                jpeg_quality=int(cover.get("jpeg_quality", 88)),
                font_path=_path(cover.get("font_path"), root),
            ),
            review=ReviewConfig(
                required=bool(review.get("required", True)),
                default_select_all=bool(review.get("default_select_all", True)),
                allow_partial=bool(review.get("allow_partial", True)),
                require_selected_approved=bool(review.get("require_selected_approved", True)),
                preview_chars=int(review.get("preview_chars", 120)),
                text_encoding=str(review.get("text_encoding", "utf-8")),
                autosave_seconds=int(review.get("autosave_seconds", 2)),
            ),
            audio=AudioConfig(
                bitrate_kbps=int(str(audio.get("bitrate", "96k")).rstrip("kK")),
                sample_rate=int(audio.get("sample_rate", 44100)),
                channels=int(audio.get("channels", 1)),
                loudness_lufs=float(audio.get("loudness_lufs", -19.0)),
                true_peak_db=float(audio.get("true_peak_db", -3.0)),
                paragraph_gap_ms=int(audio.get("paragraph_gap_ms", 450)),
                chapter_gap_ms=int(audio.get("chapter_gap_ms", 1500)),
            ),
            verify=VerifyConfig(
                size_check_enabled=bool(verify.get("size_check_enabled", True)),
                size_ratio_min=float(verify.get("size_ratio_min", 0.4)),
                size_ratio_max=float(verify.get("size_ratio_max", 2.5)),
                chars_per_second_zh=float(verify.get("chars_per_second_zh", 4.0)),
                chars_per_second_en=float(verify.get("chars_per_second_en", 12.0)),
                chars_per_second_default=float(verify.get("chars_per_second_default", 6.0)),
                fixed_overhead_seconds=float(verify.get("fixed_overhead_seconds", 2.0)),
                id3_overhead_bytes=int(verify.get("id3_overhead_bytes", 4096)),
            ),
            cache=CacheConfig(
                enabled=bool(cache.get("enabled", True)),
                directory=(
                    _path(cache.get("directory", ".cache/tts"), root)
                    or root / ".cache/tts"
                ),
                max_size_gb=float(cache.get("max_size_gb", 5)),
            ),
            limits=LimitsConfig(
                max_epub_mb=int(limits.get("max_epub_mb", 200)),
                max_uncompressed_mb=int(limits.get("max_uncompressed_mb", 1024)),
                max_entries=int(limits.get("max_entries", 5000)),
                max_chars=int(limits.get("max_chars", 2_000_000)),
            ),
            work_dir=_path(work.get("directory", ".work"), root) or root / ".work",
            library_dir=_path(library.get("root", "library"), root) or root / "library",
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"配置值无效: {exc}") from exc

    _validate(result)
    return result


def _validate(config: AppConfig) -> None:
    if not 1 <= config.tts.max_chars_per_segment <= 1000:
        raise ConfigError("tts.max_chars_per_segment 必须在 1..1000 之间")
    if config.tts.speed <= 0:
        raise ConfigError("tts.speed 必须大于 0")
    if config.tts.concurrency < 1:
        raise ConfigError("tts.concurrency 必须大于 0")
    if config.tts.timeout_seconds < 1:
        raise ConfigError("tts.timeout_seconds 必须大于 0")
    if config.tts.max_retries < 1:
        raise ConfigError("tts.max_retries 必须大于 0")
    if not 1 <= config.cover.max_width <= 400:
        raise ConfigError("cover.max_width 必须为 1..400")
    if not 1 <= config.cover.max_height <= 600:
        raise ConfigError("cover.max_height 必须为 1..600")
    if config.cover.max_height <= config.cover.max_width:
        raise ConfigError("封面必须为纵向，cover.max_height 应大于 cover.max_width")
    if not 16 <= config.cover.max_size_kb <= 300:
        raise ConfigError("cover.max_size_kb 必须在 16..300 之间")
    if not 1 <= config.review.preview_chars <= 500:
        raise ConfigError("review.preview_chars 必须在 1..500 之间")
    if config.verify.size_ratio_min <= 0:
        raise ConfigError("verify.size_ratio_min 必须大于 0")
    if config.verify.size_ratio_max <= config.verify.size_ratio_min:
        raise ConfigError("verify.size_ratio_max 必须大于 size_ratio_min")
    if not 1 <= config.server.port <= 65535:
        raise ConfigError("server.port 必须在 1..65535 之间")
    if config.server.sse_heartbeat_seconds < 1:
        raise ConfigError("server.sse_heartbeat_seconds 必须大于 0")
