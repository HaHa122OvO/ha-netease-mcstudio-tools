"查看本地测试客户端的输出，按游戏进程保存和显示"
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
from itertools import islice
import msvcrt
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import threading
from time import monotonic
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import font, themed
from bedrock_ui.qt_core import C, G
from bedrock_ui.qt_text import PlainText

import ntsecuritycon
import pywintypes
import win32con
import win32file
import win32gui
import win32process

from bedrock_ui.dialogs import CenteredDialog, messagebox
from bedrock_ui.navigation import SearchField
from bedrock_ui.syntax_text import SyntaxText
from bedrock_ui.skin import PixelMenu, icon_tooltip, pixel_icon, skin_for
from bedrock_ui.theme import BG, CARD, FIELD, FONT, INK, MUTED, PAPER_INK
from bedrock_ui.widgets import dropdown
from game_testing.debug import (ACTION_LABELS, RENDER_RELOADS, UI_RELOAD, UI_RELOAD_LABEL, WORLD_ACTIONS,
                                WORLD_SIDE, watch_python_changes)
from game_testing.startup import GameStartup, ProcessMonitor
from game_testing.ui_reload import reload_game_ui

LOG_ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "HaDeveloperMenu" / "logs"
PYCHARM_ATTACH = "pycharm_attach.json"
EXIT_WINDOW_WAIT = 20
EXIT_TERMINATE_WAIT = 10
EXIT_PHASE_LABELS = {"window": "正在请求关闭游戏窗口…",
                     "terminate": "正在强制结束游戏进程…"}
POST_MESSAGE_W = ctypes.WinDLL("user32", use_last_error=True).PostMessageW
POST_MESSAGE_W.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
POST_MESSAGE_W.restype = wintypes.BOOL
LEVEL_NAME = r"ERROR|FATAL|CRITICAL|WARN(?:ING)?|INFO|DEBUG|TRACE"
LOG_LEVEL = re.compile(rf"\b({LEVEL_NAME})\b", re.I)
LOG_COLORS = {
    "INFO": "#d5dded",
    "WARN": "#eed269",
    "ERROR": "#ff718d",
    "DEBUG": "#7dbdff",
    "timestamp": "#bea1ff",
    "source": "#a9df94",
    "info_label": "#8fdf79",
    "literal": "#bdad83",
    "number": "#c8a5ff",
    "scalar": "#87d8e0",
    "list_value": "#94dfbd",
    "dict_value": "#f3c27d",
    "tuple_value": "#a0c9fc",
    "set_value": "#cbdc8a",
    "object_value": "#ec9cde",
}
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
MAX_DISPLAY_LINES = 3500
LOG_BATCH_LINES = 256
LOG_PAINT_LINES = 48
LOG_PAINT_CHARS = 24000
LOG_PAINT_SECONDS = 0.010
LOG_READ_BYTES = 65536
LOG_REPLAY_BYTES = 750000
LOG_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="game-log")
MUTED_LOG_TAG = "repeat_count"
SEARCH_MATCH_TAG = "search_match"
LOG_ALL, LOG_PYTHON, LOG_JSON, LOG_PYTHON_JSON = "全部日志", "仅 Python", "仅 JSON", "Python / JSON"
PYTHON_SOURCE = r"\[(?:python|hatest)\]|\.py\b|traceback \(most recent call last\)"
JSON_SOURCE = r"\.json\b|\[json\]|\[ui\]\[(?:error|warning)\]|\b(?:json (?:ui|parse|error)|unpackZipJson)\b"
PYTHON_LOG = re.compile(PYTHON_SOURCE, re.IGNORECASE)
JSON_LOG = re.compile(JSON_SOURCE, re.IGNORECASE)
PYTHON_JSON_LOG = re.compile(PYTHON_SOURCE + "|" + JSON_SOURCE, re.IGNORECASE)
LOG_MATCHERS = {LOG_PYTHON: PYTHON_LOG, LOG_JSON: JSON_LOG, LOG_PYTHON_JSON: PYTHON_JSON_LOG}
LOG_NAME = re.compile(r"ha_test_[0-9a-f]{16}(?:\.debug)?\.log")
LOG_RECORD = re.compile(r"^\s*\[\d{4}-\d{2}-\d{2}\b|^\s*\[(?:INFO|WARN(?:ING)?|ERROR|DEBUG|TRACE)\]", re.I)
LOG_DATE = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[.,:]\d+"
LOG_TIMESTAMP = re.compile(rf"^((?:\[[^\[\]]+\]\s*)?\[){LOG_DATE}")
LOG_HEADER = re.compile(
    rf"^[ \t]*(?P<origin>\[(?:python|hatest|ui|json)\])?[ \t]*(?:"
    rf"(?P<native_time>\[{LOG_DATE})[ \t]+(?P<native_level>{LEVEL_NAME})\b"
    rf"(?:[ \t]+(?P<native_source>[\w.-]+))?[^]\r\n]*\][ \t]*"
    rf"|(?P<time>\[{LOG_DATE}\])?[ \t]*(?P<level>\[(?:{LEVEL_NAME})\])?"
    r"(?(level)(?P<source>\[(?!(?:true|false|none|null)\])[^\W\d][\w ./+:-]{0,63}\])?))",
    re.I,
)
LOG_LITERAL = re.compile(
    r"(?P<object_value><(?:(?:[\w.]+ (?:object|instance) at 0x[\da-f]+)"
    r"|(?:class|type|function|bound method|unbound method|built-in (?:function|method)|module|generator object)"
    r" (?:[^<>\r\n]|<[^<>\r\n]*>)+)>)"
    r"|(?P<literal>(?<!\w)(?:br|rb|u|b|r)?(?:\"(?:[^\"\\\r\n]|\\.)*\"|'(?:[^'\\\r\n]|\\.)*'))"
    r"|(?P<number>(?=[-\d])(?<!\w)(?:-?0x[\da-f]+L?|-?\d+(?:\.\d+)*(?:e[+-]?\d+)?L?)(?!\w))"
    r"|(?P<scalar>\b(?:none|null|true|false)\b)"
    r"|(?P<punctuation>[\[\]{}(),:])",
    re.I,
)
LOG_CONTAINERS = {"[": ("]", "list_value"), "{": ("}", "dict_value"), "(": (")", "tuple_value")}
LOG_CONTAINER_ENDS = frozenset(end for end, _ in LOG_CONTAINERS.values())
LOG_COLLECTION = re.compile(r"(?<![\w./\\])(?:set|frozenset|OrderedDict|defaultdict|deque)\Z")
LOG_COLOR_SCAN = 8192
LOG_COLOR_TOKENS = 128
ALERT_LEVELS = ("WARN", "ERROR")
SCRIPT_CONTINUATION = re.compile(
    r"^[ \t]+\S|^(?:(?:[\w.]*(?:Error|Exception|Warning)|KeyboardInterrupt|SystemExit|StopIteration)"
    r"(?:[:\s]|$)|During handling of|The above exception)"
)


def open_game_log(path):
    "以 Windows 追加权限创建日志，使进程在清空后继续从文件末尾写入"
    try:
        handle = win32file.CreateFile(str(path), ntsecuritycon.FILE_APPEND_DATA,
                                      win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
                                      None, win32con.CREATE_NEW, win32con.FILE_ATTRIBUTE_NORMAL, None)
    except pywintypes.error as error:
        raise OSError(error.winerror, error.strerror, str(path)) from error
    descriptor = msvcrt.open_osfhandle(int(handle), os.O_WRONLY | os.O_BINARY)
    handle.Detach()
    return os.fdopen(descriptor, "wb", buffering=0)


def post_game_window_close(process):
    windows = []

    def find_window(handle, _):
        if win32gui.IsWindowVisible(handle) and win32process.GetWindowThreadProcessId(handle)[1] == process.pid:
            windows.append(handle)
        return True

    win32gui.EnumWindows(find_window, None)
    sent = False
    error = None
    for handle in windows:
        if process.poll() is not None:
            break
        try:
            if win32process.GetWindowThreadProcessId(handle)[1] != process.pid:
                continue
            if not POST_MESSAGE_W(handle, win32con.WM_CLOSE, 0, 0):
                raise ctypes.WinError(ctypes.get_last_error())
        except (OSError, pywintypes.error) as failure:
            error = failure
        else:
            sent = True
    if not sent and error is not None:
        raise error
    return sent


@dataclass
class GameLogSession:
    name: str
    world: Path
    path: Path
    process: subprocess.Popen
    debug: object = None
    exit_state: str = ""
    exit_phase: str = ""
    exit_deadline: float = 0.0
    exit_window_sent: bool = False
    exit_error: str = ""
    startup: GameStartup | None = None

    def request_window_exit(self):
        if self.process.poll() is not None or self.exit_state == "closing":
            return
        self.exit_state = "closing"
        self.exit_phase = "window"
        self.exit_window_sent = False
        self.exit_error = ""
        self.exit_deadline = monotonic() + EXIT_WINDOW_WAIT

    def force_exit(self):
        if self.process.poll() is not None or (self.exit_state == "closing" and self.exit_phase == "terminate"):
            return
        self.exit_state = "closing"
        self.exit_phase = "terminate"
        self.exit_error = ""
        self.exit_deadline = monotonic() + EXIT_TERMINATE_WAIT
        try:
            self.process.terminate()
        except OSError as error:
            if self.process.poll() is None:
                self.exit_state = "unresponsive"
                self.exit_error = f"强制退出失败：{error}"

    def poll_exit(self):
        if self.exit_state != "closing":
            return
        if self.process.poll() is not None:
            self.exit_state = "closed"
            return
        now = monotonic()
        if self.exit_phase == "window":
            if not self.exit_window_sent:
                try:
                    self.exit_window_sent = post_game_window_close(self.process)
                except (OSError, pywintypes.error) as error:
                    self.exit_error = f"发送窗口关闭消息失败：{error}"
                else:
                    if self.exit_window_sent:
                        self.exit_error = ""
                        self.exit_deadline = now + EXIT_WINDOW_WAIT
            if now >= self.exit_deadline:
                self.exit_state = "unresponsive"
                if not self.exit_error:
                    self.exit_error = "游戏未响应窗口关闭请求"
        elif self.exit_phase == "terminate" and now >= self.exit_deadline:
            self.exit_state = "unresponsive"
            self.exit_error = "强制退出后，Windows 未在等待时间内结束进程"


def game_session_info(session):
    code = session.process.poll()
    session_id = session.world.name
    attach = session.world / PYCHARM_ATTACH
    startup = session.startup
    startup_info = None if startup is None else startup.progress_info()
    return {"id": session_id, "session_id": session_id, "project": session.name, "pid": session.process.pid,
            "startup": startup_info,
            "executable": str(session.process.args[0]), "running": code is None, "exit_code": code,
            "world": str(session.world), "log": str(session.path), "debug_enabled": session.debug is not None,
            "world_control": code is None and session.debug is not None and session.debug.ready(WORLD_SIDE),
            "world_connected": code is None and session.debug is not None and session.debug.ready("client"),
            "ui_initialized": code is None and session.debug is not None and session.debug.ui_initialized(),
            "pycharm_attach": str(attach) if attach.is_file() else None}


def read_session_log(session, source="game", limit=100, python_json_only=False, python_only=False):
    if source not in ("game", "debug"):
        raise ValueError("日志来源应为 game 或 debug")
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("日志行数应为 1 到 500")
    if not isinstance(python_json_only, bool) or not isinstance(python_only, bool):
        raise ValueError("日志筛选开关应为布尔值")
    path = session.path if source == "game" else session.path.with_suffix(".debug.log")
    if not path.is_file():
        return {"path": str(path), "lines": [], "truncated": False}
    with path.open("rb") as stream:
        size = stream.seek(0, os.SEEK_END)
        start = max(0, size - 262144)
        stream.seek(start)
        lines = stream.read(262144).splitlines()
    if start and lines:
        lines = lines[1:]
    relevant = False
    matcher = PYTHON_LOG if python_only else PYTHON_JSON_LOG
    matched = []
    for line in lines:
        line = ANSI.sub("", read_log(line))
        relevant = is_python_json_log(line, relevant, matcher)
        if source == "debug" or not (python_only or python_json_only) or relevant:
            matched.append(line)
    return {"path": str(path), "lines": matched[-limit:], "truncated": start > 0 or len(matched) > limit}


def read_log(text_bytes):
    try:
        return text_bytes.decode("utf-8")
    except UnicodeDecodeError as error:
        # 游戏输出的长 Python 日志可能在 2 KiB 边界后夹杂无效字节。
        if (text_bytes.startswith(b"[Python]") and error.end >= 2048
                and not text_bytes[:error.start].isascii()):
            return text_bytes.decode("utf-8", errors="replace")
        return text_bytes.decode("gb18030", errors="replace")


def log_level(line, previous, header):
    if "Traceback (most recent call last)" in line:
        return "ERROR"
    level = header["level"] or header["native_level"]
    if not level and header["time"] is None and header["native_time"] is None:
        body = line[header.end("origin"):].removeprefix(" ") if header["origin"] else line
        if SCRIPT_CONTINUATION.match(body):
            return previous
    if not level:
        match = LOG_LEVEL.search(line[:120])
        level = match[1] if match else None
    if level:
        level = level.strip("[]").upper()
        if level in ("ERROR", "FATAL", "CRITICAL"):
            return "ERROR"
        if level in ("WARN", "WARNING"):
            return "WARN"
        if level in ("DEBUG", "TRACE"):
            return "DEBUG"
        return "INFO"
    if not LOG_RECORD.match(line) and SCRIPT_CONTINUATION.match(line):
        return previous
    return "INFO"



def log_value_spans(line, start, level):
    "识别成对的容器符号，并为常见 Python 表示添加独立标签"
    matches = list(islice(LOG_LITERAL.finditer(line, start, start + LOG_COLOR_SCAN), LOG_COLOR_TOKENS))
    tags = [match.lastgroup if level == "INFO" or match.lastgroup == "object_value" else None
            for match in matches]
    opening = []
    separators = {}
    constructors = {}
    for index, match in enumerate(matches):
        if match.lastgroup != "punctuation":
            continue
        tags[index] = None
        symbol = match.group()
        if symbol in LOG_CONTAINERS:
            opening.append(index)
        elif symbol in (",", ":"):
            if opening:
                separators.setdefault(opening[-1], set()).add(symbol)
        elif symbol in LOG_CONTAINER_ENDS and opening:
            left = opening.pop()
            begin = matches[left]
            expected, tag = LOG_CONTAINERS[begin.group()]
            if symbol != expected:
                opening.clear()
                continue
            before = line[begin.start() - 1] if begin.start() > start else ""
            constructor = (LOG_COLLECTION.search(line, max(start, begin.start() - 14), begin.start())
                           if begin.group() == "(" and before and before.isalpha() else None)
            if before and (before.isalnum() or before in "_./\\]") and constructor is None:
                continue
            first = matches[left + 1]
            if line[begin.end():first.start()].strip():
                continue
            if left + 1 != index and first.lastgroup == "punctuation" and tags[left + 1] is None:
                continue
            marks = separators.get(left, ())
            if tag in ("list_value", "tuple_value") and ":" in marks:
                continue
            if tag == "tuple_value" and constructor is None and left + 1 != index and "," not in marks:
                continue
            if constructor is not None:
                tag = "set_value" if constructor.group() in ("set", "frozenset") else "object_value"
                constructors[left] = (constructor.start(), constructor.end(), tag)
            elif tag == "dict_value" and left + 1 != index and ":" not in marks:
                tag = "set_value"
            tags[left] = tags[index] = tag

    for index, (match, tag) in enumerate(zip(matches, tags)):
        if index in constructors:
            yield constructors[index]
        if tag:
            yield match.start(), match.end(), tag


def log_parts(line, level, header):
    """生成保留原文的日志颜色片段。"""
    if level == "ERROR":
        return [(line + "\n", level)]
    level_tag = "info_label" if level == "INFO" else level
    highlights = []
    for name, tag in (("origin", "source"), ("native_time", "timestamp"), ("native_level", level_tag),
                      ("native_source", "source"), ("time", "timestamp"), ("level", level_tag), ("source", "source")):
        start, end = header.span(name)
        if start >= 0:
            highlights.append((start, end, tag))
    highlights.extend(log_value_spans(line, header.end(), level))
    parts = []
    cursor = 0
    for start, end, tag in highlights:
        if start > cursor:
            parts.append((line[cursor:start], level))
        parts.append((line[start:end], tag))
        cursor = end
    parts.append((line[cursor:] + "\n", level))
    return parts


def search_log_parts(parts, spans):
    """在颜色片段上叠加搜索命中，避免依赖 Qt 的字符坐标。"""
    span_iter = iter((a, b) for a, b in spans if a < b)
    span = next(span_iter, None)
    offset = 0
    for value, tag in parts:
        end = offset + len(value)
        start = offset
        while span is not None and span[0] < end:
            left, right = max(start, span[0]), min(end, span[1])
            if left > start:
                yield value[start - offset:left - offset], tag
            if right > left:
                yield value[left - offset:right - offset], SEARCH_MATCH_TAG
            start = right
            if span[1] > end:
                break
            span = next(span_iter, None)
        if start < end:
            yield value[start - offset:], tag
        offset = end


def is_python_json_log(line, previous=False, matcher=PYTHON_JSON_LOG):
    if matcher.search(line):
        return True
    return bool(previous and not LOG_RECORD.match(line) and SCRIPT_CONTINUATION.match(line))


@dataclass(frozen=True)
class LogCursor:
    offset: int = 0
    pending: bytes = b""
    level: str = "INFO"
    previous_source: bool = False
    skip_fragment: bool = False


@dataclass
class LogRow:
    key: str | None
    parts: list
    length: int
    count: int = 1


def load_log_chunk(path, cursor, floor, limit, rewind, exited, matcher, warnings_only, pattern):
    """在工作线程读取、筛选并解析一批日志。"""
    try:
        source = path.open("rb")
    except FileNotFoundError:
        return (LogCursor() if rewind else cursor), [], False, floor
    with source:
        size = os.fstat(source.fileno()).st_size
        if size < cursor.offset:
            cursor = LogCursor()
        if size < floor:
            floor = 0
        if limit is not None:
            limit = min(limit, size)
        if rewind:
            start = max(floor, (size if limit is None else limit) - LOG_REPLAY_BYTES)
            skip_fragment = False
            if start > floor:
                source.seek(start - 1)
                skip_fragment = source.read(1) != b"\n"
            cursor = LogCursor(offset=start, skip_fragment=skip_fragment)
        offset, pending, level = cursor.offset, cursor.pending, cursor.level
        previous_source, skip_fragment = cursor.previous_source, cursor.skip_fragment
        if b"\n" not in pending and offset < size and (limit is None or offset < limit):
            count = min(LOG_READ_BYTES, (size if limit is None else limit) - offset)
            source.seek(offset)
            data = source.read(count)
            offset += len(data)
            pending += data
    chunks = pending.split(b"\n", LOG_BATCH_LINES)
    pending = chunks.pop()
    if not chunks and (len(pending) >= LOG_READ_BYTES * 4 or exited and offset >= size) and pending:
        chunks, pending = [pending], b""
    if skip_fragment and chunks:
        chunks.pop(0)
        skip_fragment = False
    rows = []
    for raw in chunks:
        line = ANSI.sub("", read_log(raw)).rstrip("\r")
        header = LOG_HEADER.match(line)
        level = log_level(line, level, header)
        previous_source = matcher is None or is_python_json_log(line, previous_source, matcher)
        if not previous_source or warnings_only and level not in ALERT_LEVELS:
            continue
        spans = [match.span() for match in pattern.finditer(line)] if pattern else ()
        if pattern and not spans:
            continue
        stamp = LOG_TIMESTAMP.match(line)
        key = stamp[1] + line[stamp.end():] if stamp else None
        if key is not None and rows and rows[-1].key == key:
            rows[-1].count += 1
            continue
        parts = log_parts(line, level, header)
        rows.append(LogRow(key, list(search_log_parts(parts, spans)) if spans else parts, len(line) + 1))
    backlog = b"\n" in pending or offset < (size if limit is None else limit) or (
        exited and offset >= size and bool(pending))
    return LogCursor(offset, pending, level, previous_source, skip_fragment), rows, backlog, floor


class GameLogText(PlainText):
    """用 Qt 字符格式追加日志，避免每次重算已有行的标签。"""

    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.document().setMaximumBlockCount(MAX_DISPLAY_LINES + 1)
        for tag, color in LOG_COLORS.items():
            self.tag_configure(tag, foreground=color)
        self.tag_configure(MUTED_LOG_TAG, foreground="#a4a4a9")
        self.tag_configure(SEARCH_MATCH_TAG, background="#e6bd61", foreground=FIELD)
        self.formats = {tag: self._format(tag) for tag in self.tag_styles}

    def cursor_at_end(self):
        return self.cursor_at(self.end())

    def append_parts(self, cursor, parts):
        for value, tag in parts:
            if value:
                cursor.insertText(value, self.formats[tag])


class LogTab:
    def __init__(self, notebook, session):
        self.session = session
        self.monitor = ProcessMonitor(session.process)
        self.opened_at = monotonic()
        self.log_cursor = LogCursor()
        self.cleared_until = 0
        self.log_reader = None
        self.log_rows = deque()
        self.rewind_log = False
        self.next_log_read = 0.0
        self.next_status_update = 0.0
        self.paused = widgets.BooleanVar()
        self.replay_until = None
        self.query = widgets.StringVar()
        self.case_sensitive = widgets.BooleanVar()
        self.whole_word = widgets.BooleanVar()
        self.use_regex = widgets.BooleanVar()
        self.search_error = widgets.StringVar()
        self.search_pattern = None
        self.search_job = None
        self.errors_only = widgets.BooleanVar()
        self.source_mode = widgets.StringVar(value=LOG_PYTHON)
        self.status = widgets.StringVar()
        self.debug_status = widgets.StringVar(value="等待测试世界连接…" if session.debug else
                                         "该会话未启用本地调试。请重新启动测试并勾选「启用本地调试」。")
        self.debug_connection = "等待测试世界连接…"
        self.debug_history = deque(maxlen=20)
        self.last_log_key = None
        self.log_count = 1
        self.repeat_suffix = ""
        self.send_updates = Queue()
        self.debug_actions = []
        self.sending = False
        self.automatic_reload = widgets.BooleanVar()
        self.watch_stop = None
        self.watch_messages = Queue()
        self.panel = themed.Frame(notebook, padding=10)
        full_title = font.Font(root=notebook, font=(FONT, 10))
        title = session.name
        while len(title) > 1 and full_title.measure(title + "…") > 220:
            title = title[:-1]
        notebook.add(self.panel, text=title + ("…" if title != session.name else ""))
        self.build_monitor()
        bar = themed.Frame(self.panel)
        bar.pack(fill="x", pady=(0, 8))
        themed.Button(bar, text="打开日志文件", command=self.open_log).pack(side="right", padx=(8, 0))
        self.folder_icon = pixel_icon(self.panel, "storageIconColor", 18)
        themed.Button(bar, text="日志目录", image=self.folder_icon or "", compound="left",
                   command=lambda: self.open_log(directory=True)).pack(side="right", padx=(8, 0))
        self.exit_icon = pixel_icon(self.panel, "icon_import", 18)
        self.exit_menu = PixelMenu(bar)
        self.exit_menu.add_command(label="优雅退出", command=lambda: self.session.request_window_exit())
        self.exit_menu.add_command(label="强制退出…", command=self.confirm_force_exit)
        self.exit_tools_button = themed.Button(bar, text="退出选项", image=self.exit_icon or "",
                                            compound="left", command=self.open_exit_menu)
        self.exit_tools_button.pack(side="right", padx=(6, 0))
        icon_tooltip(self.exit_tools_button, "优雅退出或强制退出当前测试游戏")
        self.world_buttons = {}
        for action, label in reversed(tuple(WORLD_ACTIONS.items())):
            joining = action == "start_local_game"
            handler = self.choose_join_world if joining else lambda: self.send(WORLD_SIDE, "quit_local_game")
            control = themed.Button(bar, text=label + ("…" if joining else ""), command=handler)
            control.state(("disabled",))
            control.pack(side="right", padx=(6, 0))
            self.world_buttons[action] = control
            icon_tooltip(control, "选择要加入的本地存档" if joining else "退出存档并保留游戏进程")
        if (session.world / PYCHARM_ATTACH).is_file():
            themed.Button(bar, text="复制 PyCharm 附加配置", command=self.copy_pycharm_attach).pack(side="right", padx=(8, 0))
        search = themed.Frame(self.panel)
        search.pack(fill="x", pady=(0, 8))
        SearchField(search, "搜索日志", textvariable=self.query, search=True).pack(
            side="left", fill="x", expand=True, padx=(0, 8))
        for label, variable in (("区分大小写", self.case_sensitive), ("整词", self.whole_word), ("正则", self.use_regex)):
            themed.Checkbutton(search, text=label, variable=variable).pack(side="left", padx=(0, 6))
        self.search_error_label = themed.Label(self.panel, textvariable=self.search_error,
                                            foreground=LOG_COLORS["ERROR"], wraplength=600)
        self.filters = filters = themed.Frame(self.panel)
        filters.pack(fill="x", pady=(0, 8))
        themed.Label(filters, text="日志来源").pack(side="left", padx=(0, 5))
        mode = themed.Combobox(filters, textvariable=self.source_mode, state="readonly", width=15,
                            values=(LOG_PYTHON, LOG_JSON, LOG_PYTHON_JSON, LOG_ALL))
        mode.pack(side="left", padx=(0, 10))
        mode.bind("<<ComboboxSelected>>", lambda _: self.reset())
        themed.Checkbutton(filters, text="仅警告和错误", variable=self.errors_only, command=self.reset).pack(side="left", padx=(0, 10))
        themed.Checkbutton(filters, text="暂停显示", variable=self.paused).pack(side="left")
        themed.Button(filters, text="清空显示", command=self.clear_display).pack(side="right")
        themed.Button(filters, text="复制", command=self.copy_visible).pack(side="right", padx=(0, 6))
        footer = themed.Label(self.panel, textvariable=self.status, wraplength=900)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.build_debug_bar()
        log_panel = themed.Frame(self.panel)
        log_panel.pack(fill="both", expand=True)
        scroll = themed.Scrollbar(log_panel)
        scroll.pack(side="right", fill="y")
        self.text = GameLogText(log_panel, wrap="char", background=FIELD, foreground=LOG_COLORS["INFO"],
                            font=("Consolas", 10), relief="flat", padx=10, pady=8, state="disabled",
                            yscrollcommand=scroll.set)
        self.text.pack(fill="both", expand=True)
        scroll.configure(command=self.text.yview)
        self.copy_menu = PixelMenu(self.text, resume_selection=True)
        self.copy_menu.add_command(label="复制")
        self.copy_menu.add_command(label="复制全部可见日志", command=lambda: self.copy_log(all_visible=True))
        self.text.bind("<ButtonRelease-3>", self.open_copy_menu)
        for variable in (self.query, self.case_sensitive, self.whole_word, self.use_regex):
            variable.trace_add("write", self.schedule_search)

    def schedule_search(self, *_):
        if self.search_job is not None:
            self.panel.after_cancel(self.search_job)
        self.search_job = self.panel.after(180, self.apply_search)

    def apply_search(self):
        self.search_job = None
        query = self.query.get()
        pattern = None
        if query:
            expression = query if self.use_regex.get() else re.escape(query)
            flags = 0 if self.case_sensitive.get() else re.IGNORECASE
            try:
                pattern = re.compile(expression, flags)
                if self.whole_word.get():
                    # 将全组内联标志保留在非捕获组之外。
                    expression = re.sub(r"^(?:\(\?[aiLmsux]+\))+", "", expression)
                    end_group = "\n)" if pattern.flags & re.VERBOSE else ")"
                    pattern = re.compile(r"(?<!\w)(?:" + expression + end_group + r"(?!\w)", pattern.flags)
            except (re.error, OverflowError, RecursionError) as error:
                self.search_error.set(f"正则表达式无效：{error}")
                self.search_error_label.pack(before=self.filters, anchor="w", pady=(0, 5))
                return
        self.search_error_label.pack_forget()
        if pattern != self.search_pattern:
            self.search_pattern = pattern
            self.reset()

    def search_spans(self, line):
        if self.search_pattern is None:
            return ()
        return [match.span() for match in self.search_pattern.finditer(line)]

    def build_debug_bar(self):
        commands = themed.Frame(self.panel)
        commands.pack(side="bottom", fill="x", pady=(8, 0))
        themed.Label(commands, text="Python 2.7 测试代码").pack(anchor="w")
        themed.Label(commands, textvariable=self.debug_status, wraplength=640).pack(anchor="w", pady=(0, 4))
        self.code = SyntaxText(commands, language="python27", height=4, background=FIELD, foreground=INK,
                            insertbackground=INK, font=("Consolas", 10))
        self.code.pack(fill="x", pady=(0, 6))
        execute_row = themed.Frame(commands)
        execute_row.pack(fill="x", pady=(0, 4))
        reload_row = themed.Frame(commands)
        reload_row.pack(fill="x")
        actions = ((execute_row, "client", "execute", "运行客户端代码"),
                   (execute_row, "server", "execute", "运行服务端代码"),
                   *((reload_row, "client", action, label)
                     for action, label in (("reload", "热更 Python"), ("restart", "重载存档"),
                                           (UI_RELOAD, UI_RELOAD_LABEL), *RENDER_RELOADS.items())))
        for row, side, action, label in actions:
            button = themed.Button(row, text=label, state="disabled", style="GameLog.TButton",
                                command=lambda s=side, a=action: self.send(s, a))
            button.pack(side="left", padx=(0, 5))
            self.debug_actions.append((side, action, button))
        self.inspector = themed.Button(reload_row, text="UI调试", state="disabled",
                                  style="GameLog.TButton", command=self.inspect_ui)
        self.inspector.pack(side="left", padx=(0, 5))
        self.auto_button = themed.Checkbutton(execute_row, text="自动热更", variable=self.automatic_reload,
                                           command=self.toggle_auto_reload)
        self.auto_button.pack(side="left", padx=(4, 0))
        if self.session.debug is None:
            self.auto_button.state(["disabled"])

    def inspect_ui(self):
        from json_ui_editor.runtime_dialog import open_runtime_ui

        open_runtime_ui(self.panel.winfo_toplevel(), self.session)

    def toggle_auto_reload(self):
        if self.watch_stop is not None:
            self.watch_stop.set()
            self.watch_stop = None
        debug = self.session.debug
        if not self.automatic_reload.get() or debug is None or self.session.process.poll() is not None:
            return
        stop = self.watch_stop = threading.Event()
        self.debug_status.set("正在监听 Python 文件修改")
        threading.Thread(target=watch_python_changes,
                         args=(debug, stop, lambda: self.session.process.poll() is None,
                               lambda error: self.watch_messages.put((stop, error))), daemon=True).start()

    def choose_join_world(self):
        try:
            saves = self.session.debug.local_worlds()
        except OSError as error:
            self.debug_status.set(f"无法读取本地存档：{error}")
            return
        if not saves:
            self.debug_status.set("游戏数据目录里没有可加入的存档")
            return

        window = CenteredDialog(self.panel.winfo_toplevel(), "加入游戏")
        content = themed.Frame(window, padding=14)
        content.pack(fill="both", expand=True)
        themed.Label(content, text="选择本地存档").pack(anchor="w")
        choices = dropdown(content, width=57, values=[
            f"{name} ({level_id})" if name != level_id else level_id for level_id, name in saves])
        choices.pack(fill="x", pady=(6, 12))
        choices.current(0)

        def join(_event=None):
            index = choices.current()
            if index >= 0:
                level_id = saves[index][0]
                window.dismiss(lambda: self.send(WORLD_SIDE, "start_local_game", level_id=level_id))

        themed.Button(content, text="加入", command=join, style="Action.TButton").pack(side="right")
        themed.Button(content, text="取消", command=window.dismiss).pack(side="right", padx=(0, 6))
        window.bind("<Return>", join)
        window.bind("<Escape>", lambda _: window.dismiss())
        window.show()

    def send(self, side, action, **options):
        if (self.session.debug is None or self.sending or self.session.process.poll() is not None
                or self.session.exit_state == "closing"):
            return
        code = self.code.get("1.0", "end-1c") if action == "execute" else ""
        if action == "execute" and not code.strip():
            return
        self.sending = True
        if action == UI_RELOAD:
            self.debug_status.set("正在同步界面 JSON 并重载…")
        else:
            self.debug_status.set("正在同步模组包…" if action in ("restart", *RENDER_RELOADS) else "正在提交…")
        threading.Thread(target=self.send_request, args=(side, action, code, options), daemon=True).start()

    def send_request(self, side, action, code, options):
        message = None
        try:
            if action == UI_RELOAD:
                message = reload_game_ui(self.session)["message"]
            else:
                self.session.debug.send(side, action, code, **options)
        except (OSError, ValueError) as error:
            message = str(error)
        self.send_updates.put(message)

    def poll_debug(self, exit_code):
        debug = self.session.debug
        if debug is None:
            return
        connected = {side for side in ("client", "server") if exit_code is None and debug.ready(side)}
        world_controls = exit_code is None and debug.ready(WORLD_SIDE)
        if exit_code is not None:
            connection = f"测试进程已退出（{exit_code}）"
        elif connected:
            client = "已连接" if "client" in connected else "等待连接"
            server = "已连接" if "server" in connected else "等待连接"
            connection = f"本地调试  ·  客户端{client}  ·  服务端{server}"
        elif world_controls and debug.foreign_world_requested():
            connection = "已请求加入其他存档，可在游戏里查看，也可点击「退出存档」"
        elif world_controls:
            connection = "测试存档未连接，可点击「加入游戏」"
        else:
            connection = "等待测试世界连接…"
        if connection != self.debug_connection:
            self.debug_connection = connection
            self.debug_status.set(connection)
        if exit_code is not None:
            self.auto_button.state(["disabled"])
            self.automatic_reload.set(False)
            if self.watch_stop is not None:
                self.watch_stop.set()
                self.watch_stop = None
        try:
            stop, watch_error = self.watch_messages.get_nowait()
        except Empty:
            pass
        else:
            if self.watch_stop is stop:
                self.debug_status.set(watch_error or "检测到脚本变化，已提交热更…")
        try:
            update = self.send_updates.get_nowait()
        except Empty:
            pass
        else:
            self.sending = False
            if update or debug.pending:
                self.debug_status.set(update or "等待游戏响应…")
        ui_ready = "client" in connected and debug.ui_initialized()
        for side, action, button in self.debug_actions:
            available = (side in connected and not self.sending and side not in debug.pending
                         and WORLD_SIDE not in debug.pending
                         and (action != UI_RELOAD or ui_ready)
                         and self.session.exit_state != "closing")
            state = "!disabled" if available else "disabled"
            if not button.instate((state,)):
                button.state((state,))
        inspect_ready = (ui_ready and not self.sending
                         and "client" not in debug.pending and WORLD_SIDE not in debug.pending
                         and self.session.exit_state != "closing")
        state = "!disabled" if inspect_ready else "disabled"
        if not self.inspector.instate((state,)):
            self.inspector.state((state,))
        can_change_world = (world_controls and not self.sending and self.session.exit_state != "closing"
                            and not any(side in debug.pending for side in (WORLD_SIDE, "client", "server")))
        joined = debug.world_joined() if can_change_world else False
        for action, control in self.world_buttons.items():
            available = can_change_world and (joined == (action == "quit_local_game"))
            state = "!disabled" if available else "disabled"
            if not control.instate((state,)):
                control.state((state,))
        self.record_action_reports()
        self.collect_debug_results()
        if exit_code is not None:
            debug.close()
            self.record_action_reports()

    def collect_debug_results(self):
        debug = self.session.debug
        for side in ("client", "server", WORLD_SIDE):
            try:
                result = debug.take_result(side)
            except (OSError, ValueError) as error:
                self.debug_status.set(str(error))
                continue
            if result and not result.get("quiet"):
                success = bool(result.get("success"))
                label = ACTION_LABELS.get(result.get("action")) or WORLD_ACTIONS.get(result.get("action"))
                detail = result.get("message", "")
                if label:
                    outcome = "成功" if success else "失败"
                    if side == WORLD_SIDE and success and detail.startswith("已提交"):
                        outcome = "已提交"
                    self.record_debug(f"[{side}] {label}{outcome}：{detail}", "INFO" if success else "ERROR")
                    if result.get("action") == "reload" and result.get("request_id"):
                        summary = debug.get_reply(result["request_id"])
                        if summary.get("status") == "submitted":
                            self.debug_status.set("等待另一端的热更结果…")
                        else:
                            self.debug_status.set("双端热更已处理，结果见日志" if summary.get("success")
                                                  else "有脚本热更失败，详情见日志")
                    else:
                        self.debug_status.set(detail or f"{label}{outcome}")
                else:
                    self.record_debug(f"[{side}] {detail}", "INFO" if success else "ERROR")
                    self.debug_status.set("已完成" if success else "执行失败")

    def record_action_reports(self):
        for level, message in self.session.debug.take_action_reports():
            self.record_debug(message, level)

    def record_debug(self, message, level):
        line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [{level}][调试] {message.rstrip()}\n"
        self.debug_history.append((line, level))
        self.show_debug_result(line, level)
        try:
            with self.session.path.with_suffix(".debug.log").open("a", encoding="utf-8") as log:
                log.write(line)
        except OSError as error:
            self.debug_status.set(f"无法保存执行日志：{error}")

    def show_debug_result(self, message, level):
        if self.errors_only.get() and level == "INFO":
            return
        parts = [(message, level)]
        if self.search_pattern is not None:
            matched = False
            parts = []
            lines = message.removesuffix("\n").split("\n")
            for index, line in enumerate(lines):
                spans = self.search_spans(line)
                matched |= bool(spans)
                ending = "\n" if index < len(lines) - 1 or message.endswith("\n") else ""
                parts.extend(search_log_parts(((line + ending, level),), spans))
            if not matched:
                return
        cursor = self.text.cursor_at_end()
        cursor.beginEditBlock()
        try:
            self.text.append_parts(cursor, parts)
        finally:
            cursor.endEditBlock()
        self.last_log_key = None
        self.log_count = 1
        self.repeat_suffix = ""
        scrollbar = self.text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def copy_visible(self):
        self.copy_log(all_visible=not self.text.tag_ranges("sel"))

    def copy_log(self, clicked=None, all_visible=False):
        if all_visible:
            value = self.text.get("1.0", "end-1c")
        elif self.text.tag_ranges("sel"):
            value = self.text.get("sel.first", "sel.last")
        elif clicked is not None:
            value = self.text.get(f"{clicked} linestart", f"{clicked} lineend")
        else:
            return
        if value:
            self.text.clipboard_clear()
            self.text.clipboard_append(value)

    def open_copy_menu(self, event):
        clicked = self.text.index(f"@{event.x},{event.y}")
        self.copy_menu.entryconfigure(0, command=lambda: self.copy_log(clicked))
        self.copy_menu.popup(event.x_root, event.y_root)
        return "break"

    def copy_pycharm_attach(self):
        try:
            config = (self.session.world / PYCHARM_ATTACH).read_text(encoding="utf-8")
        except OSError as error:
            messagebox.showerror("PyCharm 附加", str(error), parent=self.panel)
            return
        self.panel.clipboard_clear()
        self.panel.clipboard_append(config)

    def open_exit_menu(self):
        if self.session.process.poll() is not None:
            return
        button = self.exit_tools_button
        self.exit_menu.popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

    def confirm_force_exit(self):
        if self.session.process.poll() is None and messagebox.askyesno(
            "强制退出游戏", f"立即结束「{self.session.name}」？游戏可能来不及保存本次更改。",
            parent=self.panel, default="no",
        ):
            self.session.force_exit()

    def open_log(self, directory=False):
        try:
            os.startfile(self.session.path.parent if directory else self.session.path)
        except OSError as error:
            messagebox.showerror("打开游戏日志", str(error), parent=self.panel)

    def clear_display(self):
        try:
            self.cleared_until = self.session.path.stat().st_size
        except OSError as error:
            self.status.set(str(error))
            return
        self.replay_until = None
        self.log_cursor = LogCursor(offset=self.cleared_until)
        self.rewind_log = False
        self.cancel_log_read()
        self.debug_history.clear()
        self.clear_text()

    def update_repeat_count(self, cursor, count):
        suffix = f"  ×{count}" if count > 1 else ""
        if suffix == self.repeat_suffix:
            return
        cursor.movePosition(G.QTextCursor.End)
        end = cursor.position() - 1
        cursor.setPosition(end - len(self.repeat_suffix))
        cursor.setPosition(end, G.QTextCursor.KeepAnchor)
        cursor.insertText(suffix, self.text.formats[MUTED_LOG_TAG])
        cursor.movePosition(G.QTextCursor.End)
        self.repeat_suffix = suffix

    def clear_text(self):
        self.last_log_key = None
        self.log_count = 1
        self.repeat_suffix = ""
        self.text.clear()

    def cancel_log_read(self):
        if self.log_reader is not None:
            self.log_reader.cancel()
            self.log_reader = None
        self.log_rows.clear()
        self.next_log_read = 0.0

    def reset(self):
        if self.paused.get() and self.replay_until is None:
            self.replay_until = self.log_cursor.offset
        self.rewind_log = True
        self.cancel_log_read()
        self.clear_text()
        for message, level in self.debug_history:
            self.show_debug_result(message, level)
        self.poll()

    def build_monitor(self):
        card = widgets.Frame(self.panel, bg=CARD, padx=10, pady=7)
        card.pack(fill="x", pady=(0, 8))
        widgets.Label(card, text=self.session.name, bg=CARD, fg=INK, anchor="w",
                 font=(FONT, 10, "bold")).pack(fill="x")
        self.startup_label = widgets.Label(card, bg=CARD, fg=INK, anchor="w")
        self.startup_label.pack(fill="x")
        self.resource_label = widgets.Label(card, bg=CARD, fg=MUTED, anchor="w")
        self.resource_label.pack(fill="x")
        self.timing_label = widgets.Label(card, bg=CARD, fg=MUTED, anchor="w")
        self.timing_label.pack(fill="x")

    def update_monitor(self, state, exit_code):
        now = monotonic()
        self.monitor.sample(now)
        startup = self.session.startup
        if (startup is not None and not self.session.exit_state
                and (exit_code is None or (not startup.ready and startup.finished is not None))):
            headline = startup.summary()
            if startup.finished is None and now - startup.changed >= 15:
                headline += f" · 当前阶段 {now - startup.changed:.0f} 秒"
        else:
            headline = state
        self.startup_label.configure(text=headline)
        began = startup.process_started if startup is not None else self.opened_at
        runtime = max(0, int(now - (began if began is not None else self.opened_at)))
        hours, remainder = divmod(runtime, 3600)
        minutes, seconds = divmod(remainder, 60)
        parts = [f"PID {self.session.process.pid}", f"窗口 {self.monitor.window}"]
        if exit_code is None:
            parts.append(f"已运行 {hours:02}:{minutes:02}:{seconds:02}")
        if metrics := self.monitor.resources:
            if exit_code is not None:
                parts.append("最后采样")
            parts.append(f"内存 {metrics.working_set / 1048576:,.0f} MiB / 峰值 {metrics.peak_working_set / 1048576:,.0f} MiB")
            if metrics.cpu is not None:
                parts.append(f"CPU {metrics.cpu:.1f}%")
                parts.append(f"进程 I/O 读 {metrics.read_rate / 1048576:.2f} / 写 {metrics.write_rate / 1048576:.2f} MiB/s")
        self.resource_label.configure(text="  ·  ".join(parts))
        self.timing_label.configure(text=startup.timings() if startup is not None else "")

    def poll(self, visible=True):
        now = monotonic()
        exit_code = self.session.process.poll()
        if now >= self.next_status_update:
            self.next_status_update = now + 0.2
            if visible:
                self.poll_status(exit_code)
            else:
                if self.session.startup is not None:
                    self.session.startup.poll(self.session.path, exit_code, self.session.debug)
                self.poll_debug(exit_code)
        return self.poll_output(now, exit_code) if visible else False

    def poll_status(self, exit_code):
        closing = self.session.exit_state == "closing"
        exit_phase = getattr(self.session, "exit_phase", "")
        self.exit_tools_button.state(["disabled"] if exit_code is not None or (closing and exit_phase == "terminate")
                                     else ["!disabled"])
        if exit_code is not None:
            state = f"{'已强制退出' if exit_phase == 'terminate' else '已退出'}（{exit_code}）"
        elif closing:
            state = EXIT_PHASE_LABELS.get(exit_phase, "正在退出游戏…")
        elif self.session.exit_state == "unresponsive":
            state = self.session.exit_error or "游戏未响应退出请求"
        else:
            state = "运行中"
        if self.session.startup is not None:
            self.session.startup.poll(self.session.path, exit_code, self.session.debug)
            if exit_code is None and not closing and not self.session.exit_state and not self.session.startup.ready:
                state = self.session.startup.stage
        self.update_monitor(state, exit_code)
        self.poll_debug(exit_code)
        self.status.set(f"{state}  ·  {self.session.world.name}  ·  {self.session.path}")

    def poll_output(self, now, exit_code):
        if not self.paused.get():
            self.replay_until = None
        elif self.replay_until is None:
            return False
        if self.log_reader is not None and self.log_reader.done():
            try:
                cursor, rows, backlog, floor = self.log_reader.result()
            except OSError as error:
                self.status.set(str(error))
                self.next_log_read = now + 0.2
            else:
                self.log_cursor, self.cleared_until = cursor, floor
                self.log_rows.extend(rows)
                self.next_log_read = now if backlog else now + 0.2
                self.rewind_log = False
            self.log_reader = None
        if self.log_rows:
            self.paint_log_rows()
        if not self.log_rows and self.log_reader is None and now >= self.next_log_read:
            self.log_reader = LOG_WORKERS.submit(
                load_log_chunk, self.session.path, self.log_cursor, self.cleared_until, self.replay_until,
                self.rewind_log, exit_code is not None, LOG_MATCHERS.get(self.source_mode.get()),
                self.errors_only.get(), self.search_pattern)
        return bool(self.log_rows or self.log_reader)

    def paint_log_rows(self):
        scrollbar = self.text.verticalScrollBar()
        at_end = scrollbar.value() >= scrollbar.maximum() - 2
        cursor = self.text.cursor_at_end()
        cursor.beginEditBlock()
        try:
            painted = 0
            deadline = monotonic() + LOG_PAINT_SECONDS
            for _ in range(min(LOG_PAINT_LINES, len(self.log_rows))):
                if painted and (painted >= LOG_PAINT_CHARS or monotonic() >= deadline):
                    break
                row = self.log_rows.popleft()
                if row.key is not None and row.key == self.last_log_key:
                    self.log_count += row.count
                else:
                    self.text.append_parts(cursor, row.parts)
                    self.last_log_key, self.log_count = row.key, row.count
                    self.repeat_suffix = ""
                if self.log_count > 1:
                    self.update_repeat_count(cursor, self.log_count)
                painted += row.length
        finally:
            cursor.endEditBlock()
        if at_end:
            scrollbar.setValue(scrollbar.maximum())


def log_notebook(parent):
    notebook = themed.Notebook(parent, style="GameLogs.TNotebook")
    notebook.setTabsClosable(True)
    return notebook


class GameLogPage:
    def __init__(self, panel):
        self.panel = panel
        toolbar = themed.Frame(panel)
        toolbar.pack(fill="x", pady=(0, 8))
        self.trash_icon = pixel_icon(panel, "icon_trash", 16)
        themed.Button(toolbar, text="清空所有日志文件", image=self.trash_icon or "", compound="left",
                   command=self.clear_log_files).pack(side="right")
        self.placeholder = themed.Label(panel, text="启动游戏测试后，此处会显示客户端日志")
        self.placeholder.pack(anchor="w")
        self.notebook = log_notebook(panel)
        self.tabs = {}
        self.debug_watches = {}
        self.reply_watcher = C.QFileSystemWatcher(panel)
        self.reply_watcher.directoryChanged.connect(self.read_debug_reply)
        self.notebook.tabCloseRequested.connect(self.close_tab)
        self.panel.after(200, self.poll)

    def clear_log_files(self):
        paths = [path for path in LOG_ROOT.glob("*.log")
                 if LOG_NAME.fullmatch(path.name) and not path.is_symlink() and path.is_file()]
        if not paths:
            messagebox.showinfo("清空所有日志文件", "没有可清理的游戏日志", parent=self.panel)
            return
        if not messagebox.askyesno("清空所有日志文件",
                                   f"删除菜单生成的 {len(paths)} 个游戏和调试日志文件？"
                                   "正在写入的日志会清空内容并继续记录。",
                                   parent=self.panel, default="no"):
            return

        active = {tab.session.path for tab in self.tabs.values() if tab.session.process.poll() is None}
        deleted, truncated, failures = set(), set(), []
        for path in paths:
            try:
                if path not in active:
                    try:
                        path.unlink(missing_ok=True)
                    except PermissionError as error:
                        if getattr(error, "winerror", None) != 32:
                            raise
                    else:
                        deleted.add(path)
                        continue
                with path.open("r+b") as stream:
                    stream.truncate(0)
                truncated.add(path)
            except OSError as error:
                failures.append(f"{path.name}  {error.strerror}")

        cleared = deleted | truncated
        for tab in self.tabs.values():
            game_cleared = tab.session.path in cleared
            debug_cleared = tab.session.path.with_suffix(".debug.log") in cleared
            if debug_cleared:
                tab.debug_history.clear()
            if game_cleared:
                tab.cleared_until = 0
                tab.log_cursor = LogCursor()
                tab.replay_until = None
            if game_cleared or debug_cleared:
                tab.reset()

        result = f"已删除 {len(deleted)} 个日志文件，已清空 {len(truncated)} 个正在使用的日志。"
        if failures:
            details = "\n".join(failures[:5])
            messagebox.showwarning("清空所有日志文件", f"{result}\n失败 {len(failures)} 个。\n{details}",
                                   parent=self.panel)
        else:
            messagebox.showinfo("清空所有日志文件", result, parent=self.panel)

    def add(self, session):
        tab = LogTab(self.notebook, session)
        self.tabs[str(tab.panel)] = tab
        if session.debug is not None:
            directory = str(session.debug.root)
            if self.reply_watcher.addPath(directory):
                self.debug_watches[directory] = tab
        self.show_tab(tab)

    def read_debug_reply(self, directory):
        tab = self.debug_watches.get(directory)
        if tab is None:
            return
        debug = tab.session.debug
        if debug.closed:
            self.unwatch_debug_replies(directory)
        elif debug.pending:
            tab.collect_debug_results()

    def unwatch_debug_replies(self, directory):
        if self.debug_watches.pop(directory, None) is not None:
            self.reply_watcher.removePath(directory)

    def show_tab(self, tab):
        self.placeholder.pack_forget()
        if not self.notebook.winfo_manager():
            self.notebook.pack(fill="both", expand=True)
        self.notebook.add(tab.panel)
        self.notebook.select(tab.panel)

    def close_tab(self, index):
        self.notebook.setTabVisible(index, False)
        if not any(self.notebook.isTabVisible(index) for index in range(self.notebook.count())):
            self.notebook.pack_forget()
            self.placeholder.configure(text="没有打开的日志页")
            self.placeholder.pack(anchor="w")

    def poll(self):
        active = self.notebook.select() if self.panel.winfo_ismapped() else ""
        backlog = False
        for panel, tab in self.tabs.items():
            tab.session.poll_exit()
            if tab.session.debug is not None and tab.session.process.poll() is not None:
                self.unwatch_debug_replies(str(tab.session.debug.root))
            backlog |= tab.poll(panel == active)
        self.panel.after(15 if backlog else 200, self.poll)
