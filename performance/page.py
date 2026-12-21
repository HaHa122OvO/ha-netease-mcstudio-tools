"开发菜单的本地性能监测页面"
from datetime import datetime
import os
from pathlib import Path
from queue import Empty, Queue
import threading
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed

from bedrock_ui.theme import MUTED
from performance.tracy import CaptureCancelled, capture_functions, find_targets, sample_fps, sample_performance


NO_BASELINE = "无"
ROW_LIMIT = 300


class PerformancePage:
    def __init__(self, panel, sessions):
        self.panel = panel
        self.sessions = sessions
        self.targets = {}
        self.captures = {}
        self.capture_id = 0
        self.sort_field = "own_ms"
        self.sort_reverse = True
        self.filter_job = None
        self.worker = None
        self.cancel = None
        self.messages = Queue()
        self.preferred_pid = None
        self.target = widgets.StringVar(panel)
        self.seconds = widgets.StringVar(panel, "10")
        self.current = widgets.StringVar(panel)
        self.baseline = widgets.StringVar(panel, NO_BASELINE)
        self.query = widgets.StringVar(panel)
        self.status = widgets.StringVar(panel, "请选择正在运行的测试游戏")
        self.fps_status = widgets.StringVar(panel)
        self.result_status = widgets.StringVar(panel)

        themed.Label(panel, text="性能监测", font=("Microsoft YaHei UI", 19, "bold")).pack(anchor="w", pady=(0, 14))
        options = themed.Frame(panel)
        options.pack(fill="x", pady=(0, 8))
        options.columnconfigure(1, weight=1)
        themed.Label(options, text="测试游戏").grid(row=0, column=0, padx=(0, 8))
        self.target_picker = themed.Combobox(options, textvariable=self.target, state="readonly", width=36)
        self.target_picker.grid(row=0, column=1, sticky="ew")
        self.target_picker.bind("<<ComboboxSelected>>", lambda _event: self.update_buttons())
        self.refresh_button = themed.Button(options, text="刷新游戏", command=self.refresh)
        self.refresh_button.grid(row=0, column=2, padx=8)
        themed.Label(options, text="采样秒数").grid(row=0, column=3, padx=(4, 7))
        self.duration = themed.Spinbox(options, from_=1, to=60, width=5, textvariable=self.seconds)
        self.duration.grid(row=0, column=4)

        actions = themed.Frame(panel)
        actions.pack(fill="x", pady=(0, 4))
        self.capture_button = themed.Button(actions, text="采样函数耗时", style="Action.TButton",
                                         command=lambda: self.sample(capture_functions))
        self.capture_button.pack(side="left")
        self.fps_button = themed.Button(actions, text="采样 FPS", command=lambda: self.sample(sample_fps))
        self.fps_button.pack(side="left", padx=7)
        self.stop_button = themed.Button(actions, text="停止采样", command=self.stop)
        self.stop_button.pack(side="left")
        themed.Button(actions, text="组件许可", command=self.open_license).pack(side="right")
        themed.Label(panel, textvariable=self.status, wraplength=580).pack(anchor="w", pady=(3, 0))
        themed.Label(panel, textvariable=self.fps_status, foreground=MUTED, wraplength=580).pack(anchor="w", pady=(3, 10))

        history = themed.Frame(panel)
        history.pack(fill="x", pady=(0, 8))
        for column in (1, 3):
            history.columnconfigure(column, weight=1)
        themed.Label(history, text="查看采样").grid(row=0, column=0, padx=(0, 7))
        self.capture_picker = self.build_picker(history, self.current, 1)
        themed.Label(history, text="对比基线").grid(row=0, column=2, padx=(12, 7))
        self.baseline_picker = self.build_picker(history, self.baseline, 3)
        themed.Label(history, text="筛选函数或源码").grid(row=1, column=0, sticky="w", pady=(6, 0))
        themed.Entry(history, textvariable=self.query).grid(row=1, column=1, columnspan=3, sticky="ew", pady=(6, 0))
        self.query.trace_add("write", self.schedule_render)

        table = themed.Frame(panel)
        table.pack(fill="both", expand=True)
        self.tree = themed.Treeview(table, columns=("name", "source", "own_ms", "total_ms", "calls", "avg", "delta"),
                                 show="headings", selectmode="browse")
        self.columns = tuple(self.tree["columns"])
        for field, title, width in (
            ("name", "函数 / 区域", 194), ("source", "源码", 165), ("own_ms", "自身 ms", 72),
            ("total_ms", "含子调用 ms", 86), ("calls", "次数", 67),
            ("avg", "平均自身 ms", 90), ("delta", "自身差值 ms", 88),
        ):
            self.tree.heading(field, text=title, command=lambda key=field: self.sort(key))
            self.tree.column(field, width=width, minwidth=60, stretch=field in ("name", "source"),
                             anchor="w" if field in ("name", "source") else "e")
        scroll = themed.Scrollbar(table, orient="vertical", command=self.tree.yview)
        scroll.pack(side="right", fill="y")
        xscroll = themed.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        xscroll.pack(side="bottom", fill="x")
        self.tree.configure(yscrollcommand=scroll.set, xscrollcommand=xscroll.set)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Control-c>", self.copy_row)
        themed.Label(panel, textvariable=self.result_status, foreground=MUTED, wraplength=580).pack(anchor="w", pady=(7, 0))
        self.render()
        self.update_buttons()

    def build_picker(self, parent, variable, column):
        picker = themed.Combobox(parent, textvariable=variable, state="readonly", width=20)
        picker.grid(row=0, column=column, sticky="ew")
        picker.bind("<<ComboboxSelected>>", lambda _event: self.render())
        return picker

    def activate(self, pid=None):
        if pid is not None:
            self.preferred_pid = pid
        if self.worker is None:
            self.refresh()

    def refresh(self):
        sessions = tuple(self.sessions())
        self.run(lambda _cancel, _notify: find_targets(sessions), self.show_targets, "正在查找本机游戏进程…")

    def show_targets(self, targets):
        selected = self.targets.get(self.target.get())
        pid = self.preferred_pid or (selected.pid if selected else None)
        self.preferred_pid = None
        self.targets = {target.label: target for target in targets}
        self.target_picker.configure(values=tuple(self.targets))
        label = next((target.label for target in targets if target.pid == pid), next(iter(self.targets), ""))
        self.target.set(label)
        self.status.set("请选择采样类型" if targets else "未发现游戏。请启动测试后刷新列表")

    def sample(self, operation):
        target = self.targets.get(self.target.get())
        if target is None:
            self.status.set("请选择测试游戏")
            return
        try:
            seconds = int(self.seconds.get())
            if not 1 <= seconds <= 60:
                raise ValueError
        except ValueError:
            self.status.set("采样秒数应为 1–60 的整数")
            return
        show_result = self.add_capture if operation is capture_functions else self.show_fps
        self.run(lambda cancel, notify: sample_performance(operation, target, seconds, cancel, notify),
                 show_result, "正在连接游戏…")

    def run(self, operation, on_finish, started):
        if self.worker is not None:
            return
        self.cancel = cancel = threading.Event()
        self.status.set(started)
        def work():
            try:
                result = operation(cancel, lambda status: self.messages.put(("status", status)))
            except CaptureCancelled:
                self.messages.put(("error", "已停止采样"))
            except Exception as error:
                self.messages.put(("error", str(error) or type(error).__name__))
            else:
                self.messages.put(("result", result))
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()
        self.update_buttons()
        self.panel.after(80, self.poll_result, on_finish)

    def poll_result(self, on_finish):
        while True:
            try:
                kind, value = self.messages.get_nowait()
            except Empty:
                self.panel.after(80, self.poll_result, on_finish)
                return
            if kind == "status":
                if not self.cancel.is_set():
                    self.status.set(value)
                continue
            self.worker = None
            self.cancel = None
            if kind == "result":
                on_finish(value)
            else:
                self.status.set(value)
            self.update_buttons()
            return

    def update_buttons(self):
        busy = self.worker is not None
        target = self.targets.get(self.target.get())
        self.refresh_button.configure(state="disabled" if busy else "normal")
        self.target_picker.configure(state="disabled" if busy else "readonly")
        self.duration.configure(state="disabled" if busy else "normal")
        self.capture_button.configure(state="normal" if target and not busy else "disabled")
        self.fps_button.configure(state="normal" if target and target.debug is not None and not busy else "disabled")
        self.stop_button.configure(state="normal" if busy else "disabled")

    def stop(self):
        if self.cancel is not None:
            self.cancel.set()
            self.status.set("正在停止…")
            self.stop_button.configure(state="disabled")

    def close(self):
        if self.cancel is not None:
            self.cancel.set()
        if self.worker is not None:
            self.worker.join(timeout=2)

    def open_license(self):
        path = Path(__file__).resolve().parents[1] / "docs" / "third_party" / "Tracy-LICENSES.txt"
        if path.is_file():
            os.startfile(path)

    def show_fps(self, samples):
        ordered = sorted(samples)
        size = len(ordered)
        self.status.set("FPS 采样完成")
        self.fps_status.set(f"FPS · 平均 {sum(samples)/size:.1f} · P5 {ordered[(size-1)*5//100]:.1f}"
                            f" · 最低 {ordered[0]:.1f} · 最高 {ordered[-1]:.1f} · {size} 个采样点")

    def add_capture(self, capture):
        self.capture_id += 1
        label = f"{self.capture_id} · {datetime.now():%H:%M:%S} · {capture.target.label} · {capture.seconds} 秒"
        self.captures[label] = capture
        if len(self.captures) > 12:
            del self.captures[next(iter(self.captures))]
        self.capture_picker.configure(values=tuple(self.captures))
        self.baseline_picker.configure(values=(NO_BASELINE, *self.captures))
        if self.baseline.get() not in self.captures:
            self.baseline.set(NO_BASELINE)
        self.current.set(label)
        self.status.set(f"采样完成 · PID {capture.target.pid} · Tracy {capture.port}")
        self.render()

    def schedule_render(self, *_):
        if self.filter_job is not None:
            self.panel.after_cancel(self.filter_job)
        self.filter_job = self.panel.after(130, self.render_filter)

    def render_filter(self):
        self.filter_job = None
        self.render()

    def sort(self, field):
        self.sort_reverse = not self.sort_reverse if field == self.sort_field else field not in ("name", "source")
        self.sort_field = field
        self.render()

    def render(self):
        self.tree.delete(*self.tree.get_children())
        capture = self.captures.get(self.current.get())
        baseline = self.captures.get(self.baseline.get())
        compare = baseline is not None and baseline is not capture and capture is not None
        self.tree.configure(displaycolumns=self.columns if compare else self.columns[:-1])
        if capture is None:
            return
        per_second = compare and baseline.seconds != capture.seconds
        self.tree.heading("delta", text="自身差值 ms/s" if per_second else "自身差值 ms")
        base_times = {(row.name, row.source, row.line): row.own_ms for row in baseline.rows} if compare else {}
        query = self.query.get().strip().casefold()
        rows = []
        for row in capture.rows:
            if query and query not in f"{row.name} {row.source}".casefold():
                continue
            source = f"{row.source}:{row.line}" if row.source and row.line else row.source
            base = base_times.get((row.name, row.source, row.line))
            delta = None
            if base is not None:
                delta = (row.own_ms / capture.seconds - base / baseline.seconds if per_second else row.own_ms - base)
            rows.append((row.name, source, row.own_ms, row.total_ms, row.calls,
                         row.own_ms / row.calls if row.calls else 0.0, delta))
        column = self.columns.index(self.sort_field)
        rows.sort(key=lambda row: (row[column] is not None, row[column]), reverse=self.sort_reverse)
        for name, source, own, total, calls, avg, delta in rows[:ROW_LIMIT]:
            mark = f"{delta:+.3f}" if delta is not None else "—"
            self.tree.insert("", "end", values=(name, source, f"{own:.3f}", f"{total:.3f}", calls, f"{avg:.4f}", mark))
        stats = [f"命中 {len(rows)} 项 · 显示 {min(len(rows), ROW_LIMIT)} 项"]
        if capture.frames is not None:
            stats.append(f"{capture.frames} 帧")
        if capture.zones is not None:
            stats.append(f"{capture.zones} 次计时")
        if per_second:
            stats.append("采样时长不同，差值按每秒归一")
        self.result_status.set(" · ".join(stats))

    def copy_row(self, _event):
        selected = self.tree.selection()
        if selected:
            values = self.tree.item(selected[0], "values")
            self.panel.clipboard_clear()
            self.panel.clipboard_append("\t".join(map(str, values)))
        return "break"
