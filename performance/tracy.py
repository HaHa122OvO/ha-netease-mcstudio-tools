"使用本地 Tracy CLI 采样网易基岩版的函数耗时"
import csv
import os
import shutil
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
import re
import socket
import struct
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic

import pywintypes
import win32api
import win32con
import win32process


ADDRESS = "127.0.0.1"
PORTS = range(8086, 8106)
GAME_EXECUTABLE = "minecraft.windows.exe"
# Tracy 0.11.1 直接拼接字段，函数名与路径里的逗号不会转义。
EXPORT_SEPARATOR = "\x1f"
TCP_ROW = struct.Struct("=6I")
ACTIVE_SAMPLES = set()
SAMPLE_LOCK = Lock()


class CaptureCancelled(Exception):
    pass


@dataclass(frozen=True)
class GameTarget:
    label: str
    pid: int
    process: object = None
    debug: object = None


@dataclass(frozen=True)
class FunctionTime:
    name: str
    source: str
    line: str
    own_ms: float
    total_ms: float
    calls: int


@dataclass(frozen=True)
class Capture:
    target: GameTarget
    port: int
    seconds: int
    frames: int | None
    zones: int | None
    rows: tuple[FunctionTime, ...]


def game_listeners():
    "按监听者 PID 返回可从本机 IPv4 回环访问的候选端口"
    get_table = ctypes.windll.iphlpapi.GetExtendedTcpTable
    size = wintypes.DWORD()
    # TCP_TABLE_OWNER_PID_LISTENER
    for _ in range(4):
        buffer = ctypes.create_string_buffer(size.value) if size.value else None
        error = get_table(buffer, ctypes.byref(size), False, socket.AF_INET, 3, 0)
        if error == 122:  # ERROR_INSUFFICIENT_BUFFER
            continue
        if error != 0:
            raise ctypes.WinError(error)
        break
    else:
        raise OSError("无法读取 Windows TCP 监听列表")

    grouped = {}
    count = struct.unpack_from("=I", buffer)[0]
    for row in struct.iter_unpack(TCP_ROW.format, buffer[4:4 + count * TCP_ROW.size]):
        _, ip, local_port, _, _, pid = row
        port = socket.ntohs(local_port & 0xFFFF)
        if port in PORTS and ip in (0, int.from_bytes(socket.inet_aton(ADDRESS), "little")):
            grouped.setdefault(pid, set()).add(port)
    return grouped


def game_executable(pid):
    try:
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            path = Path(win32process.GetModuleFileNameEx(handle, 0))
        finally:
            handle.Close()
    except pywintypes.error:
        return None
    return path if path.name.casefold() == GAME_EXECUTABLE else None


def find_targets(sessions, listeners=None):
    listeners = game_listeners() if listeners is None else listeners
    candidates = {}
    for session in sessions:
        if session.exit_state != "closing" and session.process.poll() is None:
            pid = session.process.pid
            candidates[pid] = GameTarget(f"{session.name} · PID {pid}", pid, session.process, session.debug)
    for pid in sorted(listeners.keys() - candidates.keys()):
        path = game_executable(pid)
        if path is not None:
            candidates[pid] = GameTarget(f"Minecraft {path.parent.name} · PID {pid}", pid)
    return tuple(candidates.values())


def sample_performance(operation, target, seconds, cancel, notify):
    with SAMPLE_LOCK:
        if target.pid in ACTIVE_SAMPLES:
            raise ValueError("此游戏正在进行性能采样")
        ACTIVE_SAMPLES.add(target.pid)
    try:
        return operation(target, seconds, cancel, notify)
    finally:
        with SAMPLE_LOCK:
            ACTIVE_SAMPLES.remove(target.pid)


def ensure_running(target, cancel):
    if cancel.is_set():
        raise CaptureCancelled
    if target is not None and target.process is not None and target.process.poll() is not None:
        raise ValueError("游戏已退出")


def tracy_port(target, cancel):
    ensure_running(target, cancel)
    if game_executable(target.pid) is None:
        raise ValueError("找不到所选游戏进程，请刷新列表")
    ports = game_listeners().get(target.pid, ())
    if not ports:
        raise ValueError(f"PID {target.pid} 未在 8086–8105 开放 Tracy 监听端口")
    ready = []
    spent = False
    for port in sorted(ports):
        ensure_running(target, cancel)
        try:
            with socket.create_connection((ADDRESS, port), timeout=1) as connection:
                # 版本 0 只请求协议不匹配状态，探测时不会启动正式采样。
                connection.sendall(b"TracyPrf" + struct.pack("<I", 0))
                reply = connection.recv(1)
        except OSError:
            continue
        if reply == b"\x02":
            ready.append(port)
        elif reply == b"\x03":
            spent = True
    if len(ready) == 1:
        return ready[0]
    if spent and not ready:
        raise ValueError("此游戏的 Tracy 已完成一次连接，请重新启动测试再采样")
    if ready:
        raise ValueError(f"该游戏进程有多个 Tracy 端口：{ready}")
    raise ValueError("Tracy 暂不可用，请检查是否有其他分析器正在采样")


def _read_events(path):
    result = {}
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=EXPORT_SEPARATOR, quoting=csv.QUOTE_NONE)
        if not {"name", "counts", "total_ns"} <= set(reader.fieldnames or ()):
            raise ValueError("Tracy 导出的函数表格式无效")
        for row in reader:
            name = (row.get("name") or "").strip()
            if not name:
                continue
            key = (name, row.get("src_file") or "", row.get("src_line") or "")
            try:
                if None in row:
                    raise ValueError
                ns = float(row["total_ns"])
                calls = int(row["counts"])
                if not isfinite(ns) or calls < 0:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError(f"Tracy 导出的函数表第 {reader.line_num} 行耗时或次数无效") from None
            old_ns, old_calls = result.get(key, (0.0, 0))
            result[key] = old_ns + ns, old_calls + calls
    return result


def merge_events(own_path, total_path):
    own = _read_events(own_path)
    total = _read_events(total_path)
    rows = []
    for key in own.keys() | total.keys():
        own_ns, own_calls = own.get(key, (0.0, 0))
        total_ns, total_calls = total.get(key, (0.0, 0))
        rows.append(FunctionTime(*key, own_ns / 1e6, total_ns / 1e6, total_calls or own_calls))
    return tuple(sorted(rows, key=lambda row: (-row.own_ms, -row.total_ms, row.name, row.source, row.line)))


def _run_tool(command, output, errors, timeout, target, cancel):
    deadline = monotonic() + timeout
    with output.open("wb") as stdout, errors.open("wb") as stderr:
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            try:
                while process.poll() is None:
                    ensure_running(target, cancel)
                    if monotonic() >= deadline:
                        raise ValueError(f"{Path(command[0]).name} 运行超时")
                    cancel.wait(0.15)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
    if process.returncode:
        text = errors.read_bytes()[-900:] or output.read_bytes()[-900:]
        detail = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", text.decode("utf-8", "replace")).strip()
        raise ValueError(f"{Path(command[0]).name} 失败（{process.returncode}）\n{detail}")


def _counter(text, label):
    match = re.search(rf"\b{label}\s*:?\s*([\d,]+)", text)
    return int(match[1].replace(",", "")) if match else None


def capture_functions(target, seconds, cancel, notify):
    folder = os.environ.get("MCSTUDIO_TRACY_DIR")
    capture_tool = Path(folder) / "tracy-capture.exe" if folder else shutil.which("tracy-capture.exe")
    export_tool = Path(folder) / "tracy-csvexport.exe" if folder else shutil.which("tracy-csvexport.exe")
    if not all(tool and Path(tool).is_file() for tool in (capture_tool, export_tool)):
        raise ValueError("请将 Tracy 命令行工具目录加入 PATH，或设置 MCSTUDIO_TRACY_DIR")
    if type(seconds) is not int or not 1 <= seconds <= 60:
        raise ValueError("采样时长应为 1–60 秒")
    port = tracy_port(target, cancel)
    notify(f"正在采样 · PID {target.pid} · Tracy {port} · {seconds} 秒")
    with TemporaryDirectory(prefix="ha-tracy-") as folder:
        work = Path(folder)
        trace = work / "session.tracy"
        log, errors = work / "capture.log", work / "errors.log"
        _run_tool([str(capture_tool), "-o", str(trace), "-a", ADDRESS, "-p", str(port), "-s", str(seconds)],
                  log, errors, seconds + 25, target, cancel)
        if not trace.is_file() or not trace.stat().st_size:
            raise ValueError("Tracy 没有生成采样数据")
        stats = log.read_text(encoding="utf-8", errors="replace")
        notify("正在计算函数耗时…")
        own, total = work / "own.csv", work / "total.csv"
        export = [str(export_tool), "-s", EXPORT_SEPARATOR]
        _run_tool([*export, "-e", str(trace)], own, errors, 60, None, cancel)
        _run_tool([*export, str(trace)], total, errors, 60, None, cancel)
        rows = merge_events(own, total)
        if not rows:
            raise ValueError("采样期间没有记录到函数计时数据")
    return Capture(target, port, seconds, _counter(stats, "Frames"), _counter(stats, "Zones"), rows)


def sample_fps(target, seconds, cancel, notify):
    if target.debug is None or not target.debug.ready("client"):
        raise ValueError("FPS 采样需要菜单启动、启用本地调试并已进入测试世界")
    if type(seconds) is not int or not 1 <= seconds <= 60:
        raise ValueError("采样时长应为 1–60 秒")
    notify(f"正在采样 FPS · PID {target.pid} · {seconds} 秒")
    debug = target.debug
    deadline = monotonic() + seconds
    samples = []
    while monotonic() < deadline:
        ensure_running(target, cancel)
        if "client" in debug.pending:
            cancel.wait(0.25)
            continue
        try:
            request = debug.send("client", "read_fps")
        except ValueError:
            if "client" in debug.pending:
                continue
            raise
        while True:
            ensure_running(target, cancel)
            reply = debug.get_reply(request, wait=0.15)
            if reply["status"] == "completed":
                break
            if monotonic() >= deadline + 2:
                raise ValueError("等待游戏返回 FPS 超时")
        if not reply.get("success"):
            raise ValueError(reply.get("message") or "读取 FPS 失败")
        value = reply.get("data", {}).get("fps")
        if isinstance(value, (float, int)) and isfinite(value) and value >= 0:
            samples.append(float(value))
        cancel.wait(min(0.25, max(0.0, deadline - monotonic())))
    if not samples:
        raise ValueError("没有收到 FPS 数据，请等待游戏进入测试世界")
    return tuple(samples)
