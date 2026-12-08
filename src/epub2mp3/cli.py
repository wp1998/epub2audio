from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path

from .config import AppConfig, load_config
from .errors import (
    ApprovalRequired,
    AudioError,
    CancelledError,
    Epub2Mp3Error,
    EpubError,
    ReviewError,
    SynthesisError,
    ConfigError,
)
from .library.validate import verify_album
from .pipeline.audio import ffmpeg_path
from .pipeline.job_service import JobService
from .server_control import run_server, server_status, stop_server
from .text import parse_chapter_selection


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", type=Path, help="TOML 配置文件")
    parser.add_argument("--work", type=Path, help="任务工作目录")
    parser.add_argument("--library", type=Path, help="MP3 专辑根目录")


def _synthesis_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--provider", help="TTS 供应商，默认 edge")
    parser.add_argument("--voice", help="TTS 音色")
    parser.add_argument("--language", help="语言代码")
    parser.add_argument("--speed", type=float, help="语速，默认 1.0")
    parser.add_argument(
        "--max-chars",
        type=int,
        help="单批 TTS 最大字符数，硬上限 1000",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="epub2mp3",
        description="将无 DRM EPUB 转换为按章节拆分的 MP3 有声书",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="启动本地 Web 应用")
    _common(serve)
    serve.add_argument(
        "action",
        nargs="?",
        choices=("start", "status", "stop"),
        default="start",
        help="服务动作：start（默认）、status 或 stop",
    )
    serve.add_argument("--host", help="监听地址")
    serve.add_argument("--port", type=int, help="监听端口")
    serve.add_argument(
        "--status",
        action="store_true",
        help="查询服务状态（等价于 serve status）",
    )
    serve.add_argument(
        "--stop",
        action="store_true",
        help="停止服务（等价于 serve stop）",
    )
    serve.add_argument("--json", action="store_true", help="以 JSON 输出服务状态")

    inspect = sub.add_parser("inspect", help="只解析 EPUB 并输出章节摘要")
    inspect.add_argument("epub", type=Path)
    inspect.add_argument("--json", action="store_true")
    _common(inspect)

    extract = sub.add_parser("extract", help="解析 EPUB 并生成审阅 TXT")
    extract.add_argument("epub", type=Path)
    _common(extract)

    review = sub.add_parser("review", help="显示任务章节、预览与字数")
    review.add_argument("job_id")
    _common(review)

    approve = sub.add_parser("approve", help="确认当前选择或指定章节")
    approve.add_argument("job_id")
    approve.add_argument("--chapters", help="章节列表，例如 1,3-5")
    approve.add_argument("--all", action="store_true", help="确认并选择全部章节")
    _common(approve)

    synthesize = sub.add_parser("synthesize", help="合成已确认的所选章节")
    synthesize.add_argument("job_id")
    _synthesis_options(synthesize)
    _common(synthesize)

    convert = sub.add_parser("convert", help="串联解析、确认和合成")
    convert.add_argument("epub", type=Path)
    _synthesis_options(convert)
    convert.add_argument("--book-folder", help="覆盖图书输出文件夹名")
    convert.add_argument("--chapters", help="要选择和确认的章节，例如 1,3-5")
    convert.add_argument("--interactive", action="store_true", default=False)
    convert.add_argument("--yes", action="store_true", help="自动确认当前选择")
    convert.add_argument("--dry-run", action="store_true", help="只解析和预估")
    _common(convert)

    verify = sub.add_parser("verify", help="只读校验专辑文件夹和 ID3")
    verify.add_argument("book_folder", type=Path)
    verify.add_argument("--json", action="store_true")
    _common(verify)

    status = sub.add_parser("status", help="显示任务状态")
    status.add_argument("job_id")
    status.add_argument("--json", action="store_true")
    _common(status)

    resume = sub.add_parser("resume", help="从检查点继续任务")
    resume.add_argument("job_id")
    _synthesis_options(resume)
    _common(resume)

    cancel = sub.add_parser("cancel", help="请求取消任务")
    cancel.add_argument("job_id")
    _common(cancel)

    delete = sub.add_parser("delete", help="按任务 ID 删除任务数据")
    delete.add_argument("job_id")
    delete.add_argument("--yes", action="store_true", help="跳过删除确认")
    _common(delete)

    repair = sub.add_parser("repair", help="修复专辑内可确定的 ID3 冲突")
    repair.add_argument("book_folder", type=Path)
    _common(repair)

    cache = sub.add_parser("cache", help="缓存管理")
    cache_sub = cache.add_subparsers(dest="cache_command", required=True)
    prune = cache_sub.add_parser("prune", help="按最久未使用清理 TTS 缓存")
    prune.add_argument("--max-size", default=None, help="例如 5G、500M")
    _common(prune)

    doctor = sub.add_parser("doctor", help="检查运行环境")
    _common(doctor)
    return parser


def _config_from_args(args: argparse.Namespace) -> AppConfig:
    config = load_config(args.config)
    changes = {}
    if getattr(args, "work", None):
        changes["work_dir"] = args.work.expanduser().resolve()
    if getattr(args, "library", None):
        changes["library_dir"] = args.library.expanduser().resolve()
    if changes:
        config = replace(config, **changes)
    max_chars = getattr(args, "max_chars", None)
    if max_chars is not None and not 1 <= max_chars <= 1000:
        raise ConfigError("--max-chars 必须在 1..1000 之间")
    speed = getattr(args, "speed", None)
    if speed is not None and speed <= 0:
        raise ConfigError("--speed 必须大于 0")
    return config


def _service(config: AppConfig) -> JobService:
    return JobService(config)


def _print_service_status(value: dict) -> None:
    if value["running"] and value["healthy"]:
        label = "运行中"
    elif value["running"]:
        label = "运行中（健康检查失败）"
    else:
        label = "未运行"
    print(f"服务状态: {label}")
    print(f"地址: {value['url']}")
    if value.get("pid") is not None:
        print(f"PID: {value['pid']}")
    if value.get("started_at"):
        print(f"启动时间: {value['started_at']}")
    print(f"健康检查: {'正常' if value['healthy'] else '不可用'}")
    if value["managed"]:
        print("管理方式: CLI 托管")
    elif value["running"]:
        print("管理方式: 外部启动（可查询，不能由 CLI 自动停止）")
    print(f"状态文件: {value['state_path']}")


def _print_service_stop(value: dict) -> None:
    if value["stopped"]:
        print(f"服务已停止 (PID {value['pid']})")
    elif value["running"]:
        print(value["message"])
        print(f"地址: {value['url']}")
    else:
        print("服务未运行")


def _run_serve(config: AppConfig, args: argparse.Namespace) -> int:
    if args.status and args.stop:
        raise ConfigError("--status 与 --stop 不能同时使用")
    action = "status" if args.status else "stop" if args.stop else args.action
    host = args.host or config.server.host
    port = args.port or config.server.port
    if action == "status":
        value = server_status(config, host=args.host, port=args.port)
        if args.json:
            print(json.dumps(value, ensure_ascii=False, indent=2))
        else:
            _print_service_status(value)
        return 0 if value["running"] and value["healthy"] else 1
    if action == "stop":
        value = stop_server(config, host=args.host, port=args.port)
        if args.json:
            print(json.dumps(value, ensure_ascii=False, indent=2))
        else:
            _print_service_stop(value)
        return 0 if value["stopped"] or not value["running"] else 1

    from .api.app import create_app

    return run_server(config, host, port, create_app)


def _print_job(job) -> None:
    print(f"任务 ID: {job.job_id}")
    print(f"图书: {job.data.title}")
    print(f"作者: {job.data.author or '作者未知'}")
    print(f"输出文件夹: {job.data.book_folder}")
    print(f"工作目录: {job.root}")


def _review_lines(service: JobService, job) -> None:
    print(f"任务 {job.job_id}: {job.data.title}")
    print(f"目录: {job.root}")
    print(f"TXT: {job.root / 'text'}")
    print(f"过滤报告: {job.root / 'reports' / 'removed-notes.txt'}")
    print("")
    for chapter in service.chapters(job):
        marker = "*" if chapter["selected"] else " "
        print(
            f"{marker} {chapter['track']:>3}/{chapter['total']} "
            f"[{chapter['approval_status']}] {chapter['title']} "
            f"({chapter['char_count']} 字, 过滤 {chapter['removed_notes']} 条)"
        )
        print(f"    开头: {chapter['preview_start']}")
        print(f"    结尾: {chapter['preview_end']}")


def _set_book_folder(service: JobService, job, value: str | None) -> None:
    if not value:
        return
    from .text import safe_filename

    folder = safe_filename(value, "book", 100)
    if folder != value:
        print(f"提示: 图书文件夹名已清理为 {folder}")
    job.data.book_folder = folder
    job.save()


def _parse_size(value: str) -> int:
    normalized = value.strip().upper()
    multipliers = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
    if normalized and normalized[-1] in multipliers:
        return int(float(normalized[:-1]) * multipliers[normalized[-1]])
    return int(float(normalized))


def _prune_cache(config: AppConfig, max_size: str | None) -> int:
    directory = config.cache.directory
    limit = (
        _parse_size(max_size)
        if max_size
        else int(config.cache.max_size_gb * 1024**3)
    )
    files = []
    if directory.exists():
        files = [path for path in directory.glob("*.mp3") if path.is_file()]
    total = sum(path.stat().st_size for path in files)
    removed = 0
    if total > limit:
        for path in sorted(files, key=lambda item: item.stat().st_mtime):
            size = path.stat().st_size
            path.unlink(missing_ok=True)
            total -= size
            removed += 1
            if total <= limit:
                break
    print(f"缓存目录: {directory}")
    print(f"目标大小: {limit} 字节；当前大小: {total} 字节；删除文件: {removed}")
    return 0


def _doctor(config: AppConfig) -> int:
    issues: list[str] = []
    print(f"Python: {sys.version.split()[0]}")
    print(f"项目根目录: {config.root}")
    ffmpeg = ffmpeg_path()
    print(f"FFmpeg: {ffmpeg}")
    if not Path(ffmpeg).is_file():
        issues.append("FFmpeg 不存在")
    try:
        import edge_tts

        print(f"edge-tts: {getattr(edge_tts, '__version__', '已安装')}")
    except ImportError:
        issues.append("edge-tts 未安装")
    try:
        from importlib.metadata import version
        from PIL import Image

        print(f"Pillow: {Image.__version__}")
        print(f"mutagen: {version('mutagen')}")
    except ImportError as exc:
        issues.append(f"图像或 ID3 依赖缺失: {exc}")
    for label, path in (
        ("工作目录", config.resolved_work_dir),
        ("图书库", config.resolved_library_dir),
        ("缓存", config.cache.directory),
    ):
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            print(f"{label}: {path} 可写")
        except OSError as exc:
            issues.append(f"{label}不可写: {exc}")
    print(f"默认供应商: {config.tts.provider}")
    print(f"默认音色: {config.tts.voice}")
    print(f"单批上限: {config.tts.max_chars_per_segment}")
    if issues:
        print("")
        for issue in issues:
            print(f"错误: {issue}")
        return 1
    print("环境检查通过")
    return 0


def _run(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    command = args.command
    if command == "serve":
        return _run_serve(config, args)
    service = _service(config)
    if command == "inspect":
        result = service.inspect(args.epub)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"图书: {result['title']}")
            print(f"作者: {result['author'] or '作者未知'}")
            print(f"语言: {result['language'] or '未指定'}")
            print(f"章节: {result['chapters']}，字符: {result['chars']}")
            print(f"封面: {result['cover_source']} {result['cover_width']}×{result['cover_height']}")
            for warning in result["warnings"]:
                print(f"警告: {warning}")
            for chapter in result["chapter_list"]:
                print(
                    f"  {chapter['track']:>3} {chapter['title']} "
                    f"({chapter['chars']} 字)"
                )
        return 0
    if command == "extract":
        job = service.extract(args.epub)
        _print_job(job)
        print(f"状态: {job.status().get('status')}")
        print("下一步: epub2mp3 review <job-id>，然后 approve 和 synthesize")
        return 0
    if command == "review":
        _review_lines(service, service.load(args.job_id))
        return 0
    if command == "approve":
        job = service.load(args.job_id)
        if args.all:
            selected = [chapter.chapter_id for chapter in job.data.chapters]
            service.set_selection(job, selected)
        elif args.chapters:
            numbers = parse_chapter_selection(args.chapters)
            selected = [
                chapter.chapter_id
                for chapter in job.data.chapters
                if chapter.track in numbers
            ]
            unknown = sorted(set(numbers) - {chapter.track for chapter in job.data.chapters})
            if unknown:
                raise ReviewError(f"未知章节号: {', '.join(map(str, unknown))}")
            service.set_selection(job, selected)
        else:
            selected = job.selection()
        result = service.approve(job, selected)
        print(f"已确认 {len(result['approved_chapter_ids'])} 章")
        return 0
    if command in {"synthesize", "resume"}:
        kwargs = {
            "provider": args.provider,
            "voice": args.voice,
            "speed": args.speed,
            "max_chars": args.max_chars,
        }
        if command == "resume":
            result = asyncio.run(service.resume(args.job_id, **kwargs))
        else:
            result = asyncio.run(service.synthesize(args.job_id, **kwargs))
        _print_result(result)
        return 0
    if command == "convert":
        if args.dry_run:
            result = service.inspect(args.epub)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        job = service.extract(args.epub)
        _set_book_folder(service, job, args.book_folder)
        if args.chapters:
            numbers = parse_chapter_selection(args.chapters)
            selected = [
                chapter.chapter_id
                for chapter in job.data.chapters
                if chapter.track in numbers
            ]
            service.set_selection(job, selected)
        _print_job(job)
        _review_lines(service, job)
        proceed = args.yes
        if not proceed:
            answer = input("确认所选章节并开始转换为 MP3？[y/N] ").strip().lower()
            proceed = answer in {"y", "yes"}
        if not proceed:
            print(f"已暂停审阅。完成任务后可运行: epub2mp3 synthesize {job.job_id}")
            return 0
        service.approve(job)
        result = asyncio.run(
            service.synthesize(
                job.job_id,
                provider=args.provider,
                voice=args.voice,
                speed=args.speed,
                max_chars=args.max_chars,
            )
        )
        _print_result(result)
        return 0
    if command == "verify":
        report = verify_album(
            args.book_folder,
            config.verify,
            max_width=config.cover.max_width,
            max_height=config.cover.max_height,
            ffmpeg_path=ffmpeg_path(),
            decode_check=True,
        )
        if args.json:
            print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        else:
            _print_result(report.to_dict())
        return 7 if report.errors else 0
    if command == "status":
        value = service.status(args.job_id)
        if args.json:
            print(json.dumps(value, ensure_ascii=False, indent=2))
        else:
            for key in (
                "job_id",
                "status",
                "phase",
                "progress",
                "message",
                "chapters_done",
                "chapters_total",
                "chapters_selected",
                "segments_done",
                "segments_total",
                "last_error",
            ):
                if key in value:
                    print(f"{key}: {value[key]}")
        return 0
    if command == "cancel":
        value = service.cancel(args.job_id)
        print(f"状态: {value.get('status')}")
        return 0
    if command == "delete":
        job = service.load(args.job_id)
        print(f"任务 ID: {job.job_id}")
        print(f"图书: {job.data.title}")
        print(f"任务目录: {job.root}")
        print(
            f"图书目录（保留）: "
            f"{config.resolved_library_dir / job.data.book_folder}"
        )
        if not args.yes:
            answer = input("确认删除该任务？[y/N] ").strip().lower()
            if answer not in {"y", "yes"}:
                print("已取消删除")
                return 0
        result = service.delete_job(args.job_id)
        print(f"已删除任务 {args.job_id}")
        print("已生成图书和 MP3 未删除")
        for path in result["deleted_paths"]:
            print(f"  - {path}")
        return 0
    if command == "repair":
        from .library.repair import repair_album

        messages = repair_album(args.book_folder)
        for message in messages:
            print(message)
        return 0
    if command == "cache":
        return _prune_cache(config, args.max_size)
    if command == "doctor":
        return _doctor(config)
    raise ConfigError(f"未知命令: {command}")


def _print_result(result: dict) -> None:
    print(f"专辑: {result.get('album', '')}")
    print(f"作者: {result.get('author', '')}")
    print(
        f"章节: {result.get('track_count', 0)}，"
        f"总时长: {result.get('total_duration_ms', 0) / 1000:.1f} 秒，"
        f"总大小: {result.get('total_bytes', 0)} 字节"
    )
    for warning in result.get("warnings", []):
        print(f"警告: {warning}")
    for error in result.get("errors", []):
        print(f"错误: {error}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except KeyboardInterrupt:
        print("已取消", file=sys.stderr)
        return 130
    except (ApprovalRequired, ReviewError) as exc:
        print(f"审阅/确认错误: {exc}", file=sys.stderr)
        return 8
    except EpubError as exc:
        print(f"EPUB 错误: {exc}", file=sys.stderr)
        return 3
    except SynthesisError as exc:
        print(f"TTS 合成失败: {exc}", file=sys.stderr)
        return 5
    except AudioError as exc:
        print(f"音频处理失败: {exc}", file=sys.stderr)
        return 6
    except CancelledError:
        print("任务已取消", file=sys.stderr)
        return 130
    except ConfigError as exc:
        print(f"配置或参数错误: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return 2
    except Epub2Mp3Error as exc:
        print(f"处理失败: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
