"查看本地测试客户端的输出，按游戏进程保存和显示"
from bisect import bisect_left
from collections import defaultdict, deque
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
import tkinter as tk
from tkinter import font, ttk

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
SUPPLEMENTARY_CHAR = re.compile(r"[\U00010000-\U0010FFFF]")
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
    startup_info = None if startup is None else {
        "stage": startup.stage, "detail": startup.detail, "ready": startup.ready,
        "launcher_timings": startup.prep_timings.copy(), "client_timings": startup.client_timings.copy(),
    }
    return {"id": session_id, "session_id": session_id, "project": session.name, "pid": session.process.pid,
            "startup": startup_info,
            "executable": str(session.process.args[0]), "running": code is None, "exit_code": code,
            "world": str(session.world), "log": str(session.path), "debug_enabled": session.debug is not None,
            "world_control": code is None and session.debug is not None and session.debug.ready(WORLD_SIDE),
            "world_connected": code is None and session.debug is not None and session.debug.ready("client"),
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


def log_insert_args(line, level, header, suffix=""):
    "构建一组 Tk 文本片段和标签，保留日志原文"
    if level == "ERROR":
        return [line + suffix + "\n", ("ERROR",)]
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
            parts.extend((line[cursor:start], (level,)))
        parts.extend((line[start:end], (tag,)))
        cursor = end
    if suffix:
        parts.extend((line[cursor:], (level,), suffix, (MUTED_LOG_TAG,), "\n", (level,)))
    else:
        parts.extend((line[cursor:] + "\n", (level,)))
    return parts


def insert_log_batch(widget, args, column_width):
    row, column = map(int, widget.index("end-1c").split("."))
    ranges = defaultdict(list)
    for value, (tag,) in zip(args[::2], args[1::2]):
        if value.endswith("\n"):
            next_row, next_column = row + 1, 0
        else:
            extra = sum(1 for _ in SUPPLEMENTARY_CHAR.finditer(value)) if column_width == 2 else 0
            next_row, next_column = row, column + len(value) + extra
        if value and tag != "INFO":
            ranges[tag].extend((f"{row}.{column}", f"{next_row}.{next_column}"))
        row, column = next_row, next_column
    widget.insert("end", "".join(args[::2]), ())
    for tag, indices in ranges.items():
        widget.tag_add(tag, *indices)


def is_python_json_log(line, previous=False, matcher=PYTHON_JSON_LOG):
    if matcher.search(line):
        return True
    return bool(previous and not LOG_RECORD.match(line) and SCRIPT_CONTINUATION.match(line))


class LogTab:
    def __init__(self, notebook, session):
        self.session = session
        self.monitor = ProcessMonitor(session.process)
        self.opened_at = monotonic()
        self.offset = 0
        self.cleared_until = 0
        self.pending = b""
        self.pending_lines = deque()
        self.level = "INFO"
        self.previous_source = False
        self.paused = tk.BooleanVar()
        self.replay_until = None
        self.query = tk.StringVar()
        self.case_sensitive = tk.BooleanVar()
        self.whole_word = tk.BooleanVar()
        self.use_regex = tk.BooleanVar()
        self.search_error = tk.StringVar()
        self.search_pattern = None
        self.search_job = None
        self.errors_only = tk.BooleanVar()
        self.source_mode = tk.StringVar(value=LOG_PYTHON)
        self.status = tk.StringVar()
        self.debug_status = tk.StringVar(value="等待测试世界连接…" if session.debug else
                                         "该会话未启用本地调试。请重新启动测试并勾选「启用本地调试」。")
        self.debug_connection = "等待测试世界连接…"
        self.debug_history = deque(maxlen=20)
        self.last_log_key = None
        self.log_count = 1
        self.repeat_suffix = ""
        self.send_updates = Queue()
        self.debug_actions = []
        self.sending = False
        self.automatic_reload = tk.BooleanVar()
        self.watch_stop = None
        self.watch_messages = Queue()
        self.panel = ttk.Frame(notebook, padding=10)
        full_title = font.Font(root=notebook, font=(FONT, 10))
        title = session.name
        while len(title) > 1 and full_title.measure(title + "…") > 220:
            title = title[:-1]
        notebook.add(self.panel, text=title + ("…" if title != session.name else ""))
        self.build_monitor()
        bar = ttk.Frame(self.panel)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Button(bar, text="打开日志文件", command=self.open_log).pack(side="right", padx=(8, 0))
        self.folder_icon = pixel_icon(self.panel, "storageIconColor", 18)
        ttk.Button(bar, text="日志目录", image=self.folder_icon or "", compound="left",
                   command=lambda: self.open_log(directory=True)).pack(side="right", padx=(8, 0))
        self.exit_icon = pixel_icon(self.panel, "icon_import", 18)
        self.exit_menu = PixelMenu(bar)
        self.exit_menu.add_command(label="优雅退出", command=lambda: self.session.request_window_exit())
        self.exit_menu.add_command(label="强制退出…", command=self.confirm_force_exit)
        self.exit_tools_button = ttk.Button(bar, text="退出选项", image=self.exit_icon or "",
                                            compound="left", command=self.open_exit_menu)
        self.exit_tools_button.pack(side="right", padx=(6, 0))
        icon_tooltip(self.exit_tools_button, "优雅退出或强制退出当前测试游戏")
        self.world_buttons = {}
        for action, label in reversed(tuple(WORLD_ACTIONS.items())):
            joining = action == "start_local_game"
            handler = self.choose_join_world if joining else lambda: self.send(WORLD_SIDE, "quit_local_game")
            control = ttk.Button(bar, text=label + ("…" if joining else ""), command=handler)
            control.state(("disabled",))
            control.pack(side="right", padx=(6, 0))
            self.world_buttons[action] = control
            icon_tooltip(control, "选择要加入的本地存档" if joining else "退出存档并保留游戏进程")
        if (session.world / PYCHARM_ATTACH).is_file():
            ttk.Button(bar, text="复制 PyCharm 附加配置", command=self.copy_pycharm_attach).pack(side="right", padx=(8, 0))
        search = ttk.Frame(self.panel)
        search.pack(fill="x", pady=(0, 8))
        SearchField(search, "搜索日志", textvariable=self.query, search=True).pack(
            side="left", fill="x", expand=True, padx=(0, 8))
        for label, variable in (("区分大小写", self.case_sensitive), ("整词", self.whole_word), ("正则", self.use_regex)):
            ttk.Checkbutton(search, text=label, variable=variable).pack(side="left", padx=(0, 6))
        self.search_error_label = ttk.Label(self.panel, textvariable=self.search_error,
                                            foreground=LOG_COLORS["ERROR"], wraplength=600)
        self.filters = filters = ttk.Frame(self.panel)
        filters.pack(fill="x", pady=(0, 8))
        ttk.Label(filters, text="日志来源").pack(side="left", padx=(0, 5))
        mode = ttk.Combobox(filters, textvariable=self.source_mode, state="readonly", width=15,
                            values=(LOG_PYTHON, LOG_JSON, LOG_PYTHON_JSON, LOG_ALL))
        mode.pack(side="left", padx=(0, 10))
        mode.bind("<<ComboboxSelected>>", lambda _: self.reset())
        ttk.Checkbutton(filters, text="仅警告和错误", variable=self.errors_only, command=self.reset).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(filters, text="暂停显示", variable=self.paused).pack(side="left")
        ttk.Button(filters, text="清空显示", command=self.clear_display).pack(side="right")
        ttk.Button(filters, text="复制", command=self.copy_visible).pack(side="right", padx=(0, 6))
        footer = ttk.Label(self.panel, textvariable=self.status, wraplength=900)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.build_debug_bar()
        log_panel = ttk.Frame(self.panel)
        log_panel.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(log_panel)
        scroll.pack(side="right", fill="y")
        self.text = tk.Text(log_panel, wrap="char", background=FIELD, foreground=LOG_COLORS["INFO"],
                            font=("Consolas", 10), relief="flat", padx=10, pady=8, state="disabled",
                            yscrollcommand=scroll.set)
        self.text.pack(fill="both", expand=True)
        scroll.configure(command=self.text.yview)
        self.supplementary_width = int(self.text.tk.call("string", "length", "\U0001f438"))
        for tag, color in LOG_COLORS.items():
            self.text.tag_configure(tag, foreground=color)
        self.text.tag_configure(MUTED_LOG_TAG, foreground="#a4a4a9")
        self.text.tag_configure(SEARCH_MATCH_TAG, background="#e6bd61", foreground=FIELD)
        self.text.tag_raise("sel")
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

    def add_search_indices(self, indices, row, line, spans):
        # Windows 上的 Tk 可能将增补字符按两列计数。
        extra_columns = (tuple(match.start() for match in SUPPLEMENTARY_CHAR.finditer(line))
                         if self.supplementary_width == 2 else ())
        for start, end in spans:
            if start != end:
                first = start + bisect_left(extra_columns, start)
                last = end + bisect_left(extra_columns, end)
                indices.extend((f"{row}.{first}", f"{row}.{last}"))

    def build_debug_bar(self):
        commands = ttk.Frame(self.panel)
        commands.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Label(commands, text="Python 2.7 测试代码").pack(anchor="w")
        ttk.Label(commands, textvariable=self.debug_status, wraplength=640).pack(anchor="w", pady=(0, 4))
        self.code = SyntaxText(commands, language="python27", height=4, background=FIELD, foreground=INK,
                            insertbackground=INK, font=("Consolas", 10))
        self.code.pack(fill="x", pady=(0, 6))
        execute_row = ttk.Frame(commands)
        execute_row.pack(fill="x", pady=(0, 4))
        reload_row = ttk.Frame(commands)
        reload_row.pack(fill="x")
        actions = ((execute_row, "client", "execute", "运行客户端代码"),
                   (execute_row, "server", "execute", "运行服务端代码"),
                   *((reload_row, "client", action, label)
                     for action, label in (("reload", "热更 Python"), ("restart", "重载存档"),
                                           (UI_RELOAD, UI_RELOAD_LABEL), *RENDER_RELOADS.items())))
        for row, side, action, label in actions:
            button = ttk.Button(row, text=label, state="disabled", style="GameLog.TButton",
                                command=lambda s=side, a=action: self.send(s, a))
            button.pack(side="left", padx=(0, 5))
            self.debug_actions.append((side, button))
        self.auto_button = ttk.Checkbutton(execute_row, text="自动热更", variable=self.automatic_reload,
                                           command=self.toggle_auto_reload)
        self.auto_button.pack(side="left", padx=(4, 0))
        if self.session.debug is None:
            self.auto_button.state(["disabled"])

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
        content = ttk.Frame(window, padding=14)
        content.pack(fill="both", expand=True)
        ttk.Label(content, text="选择本地存档").pack(anchor="w")
        choices = dropdown(content, width=57, values=[
            f"{name} ({level_id})" if name != level_id else level_id for level_id, name in saves])
        choices.pack(fill="x", pady=(6, 12))
        choices.current(0)

        def join(_event=None):
            index = choices.current()
            if index >= 0:
                level_id = saves[index][0]
                window.dismiss(lambda: self.send(WORLD_SIDE, "start_local_game", level_id=level_id))

        ttk.Button(content, text="加入", command=join, style="Action.TButton").pack(side="right")
        ttk.Button(content, text="取消", command=window.dismiss).pack(side="right", padx=(0, 6))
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
            self.debug_status.set(update or "等待游戏响应…")
        for side, button in self.debug_actions:
            available = (side in connected and not self.sending and side not in debug.pending
                         and WORLD_SIDE not in debug.pending
                         and self.session.exit_state != "closing")
            state = "!disabled" if available else "disabled"
            if not button.instate((state,)):
                button.state((state,))
        can_change_world = (world_controls and not self.sending and self.session.exit_state != "closing"
                            and not any(side in debug.pending for side in (WORLD_SIDE, "client", "server")))
        joined = debug.world_joined() if can_change_world else False
        for action, control in self.world_buttons.items():
            available = can_change_world and (joined == (action == "quit_local_game"))
            state = "!disabled" if available else "disabled"
            if not control.instate((state,)):
                control.state((state,))
        self.record_action_reports()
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
        if exit_code is not None:
            debug.close()
            self.record_action_reports()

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
        search_indices = []
        if self.search_pattern is not None:
            first_row = int(self.text.index("end-1c").split(".")[0])
            matched = False
            for row, line in enumerate(message.removesuffix("\n").split("\n"), first_row):
                spans = self.search_spans(line)
                matched |= bool(spans)
                if spans:
                    self.add_search_indices(search_indices, row, line, spans)
            if not matched:
                return
        self.text.configure(state="normal")
        self.text.insert("end", message, level)
        if search_indices:
            self.text.tag_add(SEARCH_MATCH_TAG, *search_indices)
        self.last_log_key = None
        self.log_count = 1
        self.repeat_suffix = ""
        self.text.configure(state="disabled")
        self.text.see("end")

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
        self.copy_menu.tk_popup(event.x_root, event.y_root)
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
        self.exit_menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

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
        self.offset = self.cleared_until
        self.replay_until = None
        self.pending = b""
        self.pending_lines.clear()
        self.level = "INFO"
        self.previous_source = False
        self.debug_history.clear()
        self.clear_text()

    def update_repeat_count(self, count):
        if count <= 1:
            return
        suffix = f"  ×{count}"
        if suffix == self.repeat_suffix:
            return
        if self.repeat_suffix:
            self.text.delete(f"end-{len(self.repeat_suffix) + 2}c", "end-2c")
        self.text.insert("end-2c", suffix, MUTED_LOG_TAG)
        self.repeat_suffix = suffix

    def clear_text(self):
        self.last_log_key = None
        self.log_count = 1
        self.repeat_suffix = ""
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def reset(self):
        try:
            size = self.session.path.stat().st_size
        except FileNotFoundError:
            size = 0
        except OSError as error:
            self.status.set(str(error))
            return
        if size < self.cleared_until:
            self.cleared_until = 0
        if self.paused.get():
            if self.replay_until is None:
                self.replay_until = self.offset
            self.replay_until = size = min(size, self.replay_until)
        self.offset = max(self.cleared_until, size - 750_000)
        self.pending = b""
        self.pending_lines.clear()
        self.level = "INFO"
        self.previous_source = False
        self.clear_text()
        for message, level in self.debug_history:
            self.show_debug_result(message, level)
        self.poll()

    def build_monitor(self):
        card = tk.Frame(self.panel, bg=CARD, padx=10, pady=7)
        card.pack(fill="x", pady=(0, 8))
        tk.Label(card, text=self.session.name, bg=CARD, fg=INK, anchor="w",
                 font=(FONT, 10, "bold")).pack(fill="x")
        self.startup_label = tk.Label(card, bg=CARD, fg=INK, anchor="w")
        self.startup_label.pack(fill="x")
        self.resource_label = tk.Label(card, bg=CARD, fg=MUTED, anchor="w")
        self.resource_label.pack(fill="x")
        self.timing_label = tk.Label(card, bg=CARD, fg=MUTED, anchor="w")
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

    def poll(self):
        exit_code = self.session.process.poll()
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
            self.session.startup.poll(self.session.path, exit_code)
            if exit_code is None and not closing and not self.session.exit_state and not self.session.startup.ready:
                state = self.session.startup.stage
        self.update_monitor(state, exit_code)
        self.poll_debug(exit_code)
        self.status.set(f"{state}  ·  {self.session.world.name}  ·  {self.session.path}")
        if not self.paused.get():
            self.replay_until = None
        elif self.replay_until is None:
            return
        if not self.pending_lines:
            read_size = 65536
            if self.replay_until is not None:
                read_size = min(read_size, self.replay_until - self.offset)
                if read_size <= 0:
                    return
            try:
                with self.session.path.open("rb") as source:
                    source.seek(self.offset)
                    data = source.read(read_size)
            except FileNotFoundError:
                return
            except OSError as error:
                self.status.set(str(error))
                return
            self.offset += len(data)
            lines = (self.pending + data).split(b"\n")
            self.pending = lines.pop()
            self.pending_lines.extend(lines)
            if len(self.pending) >= 262144 or (exit_code is not None and not data and self.pending):
                self.pending_lines.append(self.pending)
                self.pending = b""
        if not self.pending_lines:
            return

        matcher = LOG_MATCHERS.get(self.source_mode.get())
        warnings_only = self.errors_only.get()
        initial_count = self.log_count
        previous_count = initial_count
        current = None
        args = []
        search_indices = []
        row = int(self.text.index("end-1c").split(".")[0]) if self.search_pattern is not None else 0
        for _ in range(min(LOG_BATCH_LINES, len(self.pending_lines))):
            line_bytes = self.pending_lines.popleft()
            line = ANSI.sub("", read_log(line_bytes)).rstrip("\r")
            header = LOG_HEADER.match(line)
            self.level = log_level(line, self.level, header)
            self.previous_source = matcher is None or is_python_json_log(line, self.previous_source, matcher)
            if self.previous_source and (not warnings_only or self.level in ALERT_LEVELS):
                spans = self.search_spans(line)
                if self.search_pattern is not None and not spans:
                    continue
                match = LOG_TIMESTAMP.match(line)
                key = match[1] + line[match.end():] if match else None
                if key is not None and key == self.last_log_key:
                    self.log_count += 1
                    continue
                if current is None:
                    previous_count = self.log_count
                else:
                    suffix = f"  ×{self.log_count}" if self.log_count > 1 else ""
                    args.extend(log_insert_args(*current, suffix))
                current = (line, self.level, header)
                if spans:
                    self.add_search_indices(search_indices, row, line, spans)
                row += 1
                self.last_log_key = key
                self.log_count = 1
        if current is None and self.log_count == initial_count:
            return bool(self.pending_lines)
        at_end = self.text.yview()[1] >= 0.995
        self.text.configure(state="normal")
        if current is None:
            self.update_repeat_count(self.log_count)
        else:
            self.update_repeat_count(previous_count)
            self.repeat_suffix = f"  ×{self.log_count}" if self.log_count > 1 else ""
            args.extend(log_insert_args(*current, self.repeat_suffix))
            insert_log_batch(self.text, args, self.supplementary_width)
            if search_indices:
                self.text.tag_add(SEARCH_MATCH_TAG, *search_indices)
        displayed = int(self.text.index("end-1c").split(".")[0])
        if displayed > MAX_DISPLAY_LINES:
            self.text.delete("1.0", f"{displayed - MAX_DISPLAY_LINES + 1}.0")
        self.text.configure(state="disabled")
        if at_end:
            self.text.see("end")
        return bool(self.pending_lines)


def log_notebook(parent):
    style = ttk.Style(parent)
    close = "GameLog.close"
    background = "GameLog.tab"
    if close not in style.element_names():
        icon = tk.PhotoImage(master=parent, width=25, height=25)
        base = pixel_icon(parent, "close_button_default", 15)
        if base is not None:
            icon.tk.call(str(icon), "copy", str(base), "-to", 5, 5)
        else:
            for step in range(9):
                for x in (8 + step, 16 - step):
                    icon.put(PAPER_INK, to=(x, 8 + step, x + 1, 9 + step))
        parent._log_tab_close_image = icon
        style.element_create(close, "image", icon)
        skin_for(parent).element(style, background, "normal_normal",
                                 (("selected", "normal_hover"), ("active", "desktop_button_hover")),
                                 tile_size=(192, 48))
    style.configure("GameLogs.TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 5))
    style.configure("GameLogs.TNotebook.Tab", padding=(10, 5, 5, 5), font=(FONT, 10), foreground=PAPER_INK)
    style.map("GameLogs.TNotebook.Tab", foreground=[("selected", PAPER_INK), ("active", PAPER_INK)])
    style.layout("GameLogs.TNotebook.Tab", [
        (background, {"sticky": "nswe", "children": [
            ("Notebook.padding", {"sticky": "nswe", "children": [
                ("Notebook.focus", {"side": "left", "sticky": "w", "children": [
                    ("Notebook.label", {"side": "left", "sticky": "w"}),
                ]}),
                (close, {"side": "right", "sticky": ""}),
            ]}),
        ]}),
    ])
    return ttk.Notebook(parent, style="GameLogs.TNotebook")


class GameLogPage:
    def __init__(self, panel):
        self.panel = panel
        toolbar = ttk.Frame(panel)
        toolbar.pack(fill="x", pady=(0, 8))
        self.trash_icon = pixel_icon(panel, "icon_trash", 16)
        ttk.Button(toolbar, text="清空所有日志文件", image=self.trash_icon or "", compound="left",
                   command=self.clear_log_files).pack(side="right")
        self.placeholder = ttk.Label(panel, text="启动游戏测试后，此处会显示客户端日志")
        self.placeholder.pack(anchor="w")
        self.notebook = log_notebook(panel)
        self.tabs = {}
        self.close_pressed = None
        self.notebook.bind("<ButtonPress-1>", self.press_close)
        self.notebook.bind("<ButtonRelease-1>", self.release_close)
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
                tab.offset = 0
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
        self.show_tab(tab)

    def show_tab(self, tab):
        self.placeholder.pack_forget()
        if not self.notebook.winfo_manager():
            self.notebook.pack(fill="both", expand=True)
        self.notebook.add(tab.panel)
        self.notebook.select(tab.panel)

    def close_target(self, event):
        if self.notebook.identify(event.x, event.y).rsplit(".", 1)[-1] != "close":
            return None
        index = self.notebook.index(f"@{event.x},{event.y}")
        return self.notebook.tabs()[index]

    def press_close(self, event):
        self.close_pressed = self.close_target(event)
        if self.close_pressed is not None:
            return "break"

    def release_close(self, event):
        target, self.close_pressed = self.close_pressed, None
        if target is None:
            return
        if target == self.close_target(event):
            self.notebook.hide(target)
            if not any(self.notebook.tab(name, "state") != "hidden" for name in self.tabs):
                self.notebook.pack_forget()
                self.placeholder.configure(text="没有打开的日志页")
                self.placeholder.pack(anchor="w")
        return "break"

    def poll(self):
        active = self.notebook.select() if self.panel.winfo_ismapped() else ""
        backlog = False
        for panel, tab in self.tabs.items():
            tab.session.poll_exit()
            if panel == active:
                backlog = tab.poll()
            else:
                code = tab.session.process.poll()
                if tab.session.startup is not None:
                    tab.session.startup.poll(tab.session.path, code)
                tab.poll_debug(code)
        self.panel.after(35 if backlog else 200, self.poll)
