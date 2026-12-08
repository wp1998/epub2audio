from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import AppConfig
from .errors import ConfigError

SERVICE_NAME = "epub2mp3"
STATE_FILENAME = "server.json"
HEALTH_PATH = "/api/health"
DEFAULT_STOP_TIMEOUT = 5.0


def server_state_path(config: AppConfig) -> Path:
    return config.resolved_work_dir / STATE_FILENAME


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _connect_host(host: str) -> str:
    if not host or host in {"0.0.0.0", "*"}:
        return "127.0.0.1"
    if host in {"::", "[::]"}:
        return "::1"
    return host.strip("[]")


def _format_host(host: str) -> str:
    value = _connect_host(host)
    return f"[{value}]" if ":" in value else value


def server_url(host: str, port: int) -> str:
    return f"http://{_format_host(host)}:{port}/"


def read_server_state(config: AppConfig) -> dict[str, Any] | None:
    path = server_state_path(config)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(value, dict) or value.get("service") != SERVICE_NAME:
        return None
    return value


def _write_server_state(config: AppConfig, value: dict[str, Any]) -> None:
    path = server_state_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _clear_server_state(config: AppConfig, pid: int | None = None) -> None:
    path = server_state_path(config)
    if pid is not None:
        state = read_server_state(config)
        if state is not None:
            try:
                if int(state.get("pid", -1)) != pid:
                    return
            except (TypeError, ValueError):
                return
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _windows_pid_alive(pid: int) -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    process_query_limited_information = 0x1000
    still_active = 259
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = (
        ctypes.c_ulong,
        ctypes.c_bool,
        ctypes.c_ulong,
    )
    kernel32.GetExitCodeProcess.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ulong),
    )
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(
        process_query_limited_information,
        False,
        pid,
    )
    if not handle:
        return False
    try:
        exit_code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        return exit_code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


class _FileTime(ctypes.Structure):
    _fields_ = (
        ("low", ctypes.c_ulong),
        ("high", ctypes.c_ulong),
    )


def _windows_process_start(pid: int) -> int | None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = (
        ctypes.c_ulong,
        ctypes.c_bool,
        ctypes.c_ulong,
    )
    kernel32.GetProcessTimes.argtypes = (
        ctypes.c_void_p,
        ctypes.POINTER(_FileTime),
        ctypes.POINTER(_FileTime),
        ctypes.POINTER(_FileTime),
        ctypes.POINTER(_FileTime),
    )
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        created = _FileTime()
        exited = _FileTime()
        kernel = _FileTime()
        user = _FileTime()
        if not kernel32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return None
        return (created.high << 32) | created.low
    finally:
        kernel32.CloseHandle(handle)


def process_start_marker(pid: int) -> int | None:
    if pid <= 0:
        return None
    if os.name == "nt":
        return _windows_process_start(pid)
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        fields = text.rsplit(")", 1)[1].split()
        return int(fields[19])
    except (IndexError, ValueError):
        return None


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _state_pid(state: dict[str, Any] | None) -> int | None:
    if state is None:
        return None
    try:
        pid = int(state.get("pid"))
    except (TypeError, ValueError):
        return None
    return pid if pid > 0 else None


def _state_host(state: dict[str, Any] | None) -> str | None:
    if state is None:
        return None
    value = state.get("host")
    return value if isinstance(value, str) and value else None


def _state_port(state: dict[str, Any] | None) -> int | None:
    if state is None:
        return None
    try:
        value = int(state.get("port"))
    except (TypeError, ValueError):
        return None
    return value if 0 < value <= 65535 else None


def _state_pid_matches(state: dict[str, Any] | None) -> bool:
    pid = _state_pid(state)
    if pid is None or not pid_alive(pid):
        return False
    expected = state.get("process_start") if state else None
    actual = process_start_marker(pid)
    if expected is not None and actual is not None:
        return str(expected) == str(actual)
    return True


def probe_health(
    host: str,
    port: int,
    timeout: float = 1.0,
) -> dict[str, Any] | None:
    url = f"http://{_format_host(host)}:{port}{HEALTH_PATH}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as response:
            if getattr(response, "status", 200) != 200:
                return None
            value = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if isinstance(value, dict) and value.get("service") == SERVICE_NAME:
        return value
    return None


def server_status(
    config: AppConfig,
    host: str | None = None,
    port: int | None = None,
    timeout: float = 1.0,
) -> dict[str, Any]:
    state = read_server_state(config)
    state_host = _state_host(state)
    state_port = _state_port(state)
    pid: int | None = None
    managed = False
    if state is not None:
        pid = _state_pid(state)
        if _state_pid_matches(state):
            managed = True
        else:
            _clear_server_state(config)
            pid = None

    effective_host = host or state_host or config.server.host
    effective_port = port or state_port or config.server.port
    health = probe_health(effective_host, effective_port, timeout=timeout)
    return {
        "service": SERVICE_NAME,
        "running": managed or health is not None,
        "healthy": health is not None,
        "managed": managed,
        "pid": pid,
        "host": effective_host,
        "port": effective_port,
        "url": server_url(effective_host, effective_port),
        "started_at": state.get("started_at") if managed and state else None,
        "health": health,
        "state_path": str(server_state_path(config)),
    }


def _wait_for_exit(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + max(timeout, 0.0)
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.1)
    return not pid_alive(pid)


def _terminate_process(pid: int, timeout: float) -> bool:
    if not pid_alive(pid):
        return True
    if os.name == "nt":
        try:
            completed = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ConfigError(f"无法结束服务进程 PID {pid}: {exc}") from exc
        if completed.returncode != 0 and pid_alive(pid):
            detail = (completed.stderr or completed.stdout).strip()
            raise ConfigError(
                f"无法结束服务进程 PID {pid}"
                + (f": {detail}" if detail else "")
            )
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        if _wait_for_exit(pid, timeout):
            return True
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            return True
        return _wait_for_exit(pid, 2.0)
    return _wait_for_exit(pid, timeout)


def stop_server(
    config: AppConfig,
    host: str | None = None,
    port: int | None = None,
    timeout: float = DEFAULT_STOP_TIMEOUT,
) -> dict[str, Any]:
    state = read_server_state(config)
    state_host = _state_host(state)
    state_port = _state_port(state)
    pid = _state_pid(state)
    if _state_pid_matches(state):
        if not _terminate_process(pid, timeout):
            raise ConfigError(f"服务进程 PID {pid} 停止超时")
        _clear_server_state(config, pid=pid)
        return {
            "service": SERVICE_NAME,
            "stopped": True,
            "running": False,
            "managed": True,
            "pid": pid,
            "host": state_host or host or config.server.host,
            "port": state_port or port or config.server.port,
            "url": server_url(
                state_host or host or config.server.host,
                state_port or port or config.server.port,
            ),
            "message": "服务已停止",
        }

    _clear_server_state(config)
    effective_host = host or state_host or config.server.host
    effective_port = port or state_port or config.server.port
    health = probe_health(effective_host, effective_port, timeout=1.0)
    return {
        "service": SERVICE_NAME,
        "stopped": False,
        "running": health is not None,
        "managed": False,
        "pid": None,
        "host": effective_host,
        "port": effective_port,
        "url": server_url(effective_host, effective_port),
        "message": (
            "检测到服务由外部启动，CLI 未自动停止"
            if health is not None
            else "服务未运行"
        ),
    }


def run_server(
    config: AppConfig,
    host: str,
    port: int,
    app_factory: Callable[[AppConfig], Any],
) -> int:
    state = read_server_state(config)
    if state is not None:
        existing_pid = _state_pid(state)
        if _state_pid_matches(state):
            state_host = _state_host(state) or host
            state_port = _state_port(state) or port
            raise ConfigError(
                f"服务已在运行：PID {existing_pid}，"
                f"地址 {server_url(state_host, state_port)}。"
                "请先执行 epub2mp3 serve stop"
            )
        _clear_server_state(config)

    existing_health = probe_health(host, port)
    if existing_health is not None:
        raise ConfigError(
            f"端口 {port} 已有 Epub2Audio 服务在运行：{server_url(host, port)}"
        )

    _write_server_state(
        config,
        {
            "service": SERVICE_NAME,
            "pid": os.getpid(),
            "process_start": process_start_marker(os.getpid()),
            "host": host,
            "port": port,
            "url": server_url(host, port),
            "started_at": _now(),
        },
    )
    try:
        import uvicorn

        uvicorn.run(app_factory(config), host=host, port=port)
    finally:
        _clear_server_state(config, pid=os.getpid())
    return 0
