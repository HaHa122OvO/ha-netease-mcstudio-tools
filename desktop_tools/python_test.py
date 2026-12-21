"用菜单自带的 Python 在独立进程中运行本地测试代码"
import codecs
import msvcrt
import os
from pathlib import Path
from queue import Empty, Queue
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed
import traceback

import pywintypes
import win32pipe

from bedrock_ui.syntax_text import SyntaxText
from bedrock_ui.theme import ACCENT, FIELD, INK, RIM
from desktop_tools.windows_console import prepare_console


PYTHON_TEST_WORKER = "--internal-python-test"
OUTPUT_LIMIT = 120_000
PYTHON_VERSION = ".".join(map(str, sys.version_info[:3]))


def run_python_worker(script):
    prepare_console()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", write_through=True)
    sys.stderr.reconfigure(encoding="utf-8", errors="replace", write_through=True)
    sys.argv = [str(script)]
    sys.path.insert(0, str(script.parent))
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as error:
        if error.code is None:
            return 0
        if isinstance(error.code, int):
            return error.code
        print(error.code, file=sys.stderr)
        return 1
    except BaseException:
        traceback.print_exc()
        return 1
    return 0


def start_python_process(script):
    if getattr(sys, "frozen", False):
        args = [sys.executable, PYTHON_TEST_WORKER, str(script)]
    else:
        args = [sys.executable, "-u", str(script)]
    return subprocess.Popen(args, cwd=script.parent, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, bufsize=0, creationflags=subprocess.CREATE_NO_WINDOW,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def collect_python_output(script, timeout, capture_output=False):
    process = start_python_process(script)
    output = bytearray()
    truncated = timed_out = False
    deadline = monotonic() + timeout
    try:
        with process.stdout as stdout:
            pipe = msvcrt.get_osfhandle(stdout.fileno())
            while True:
                exit_code = process.poll()
                try:
                    _, available, _ = win32pipe.PeekNamedPipe(pipe, 0)
                except pywintypes.error as error:
                    if error.winerror not in (109, 232):
                        raise
                    available = 0
                if available:
                    output.extend(stdout.read(available))
                    if len(output) > OUTPUT_LIMIT:
                        del output[:-OUTPUT_LIMIT]
                        truncated = True
                if exit_code is not None:
                    break
                if monotonic() >= deadline and process.poll() is None:
                    timed_out = True
                    break
                if not available:
                    sleep(0.02)
    finally:
        if process.poll() is None:
            process.kill()
        exit_code = process.wait()
    if truncated:
        output = output.lstrip(bytes(range(128, 192)))
    text = output.decode("utf-8", errors="replace")
    result = {"success": not timed_out and exit_code == 0, "exit_code": exit_code,
              "timed_out": timed_out, "truncated": truncated, "python_version": PYTHON_VERSION, "output": text}
    if capture_output:
        result.update(output_lines=text.splitlines(), output_truncated=truncated)
    return result


def execute_local_python(code=None, path=None, timeout=20, *, capture_output=False):
    if (code is None) == (path is None):
        raise ValueError("请提供 code 或 path 中的一项")
    if type(timeout) is not int or not 1 <= timeout <= 120:
        raise ValueError("timeout 应为 1 到 120 秒")
    if type(capture_output) is not bool:
        raise ValueError("capture_output 应为布尔值")
    if path is not None:
        if not isinstance(path, (str, Path)) or not str(path).strip():
            raise ValueError("请提供本地 .py 文件路径")
        script = Path(path)
        if script.drive.startswith("\\\\") or script.suffix.lower() != ".py":
            raise ValueError("请提供本地磁盘上的 .py 文件")
        script = script.resolve(strict=True)
        if script.drive.startswith("\\\\") or not script.is_file():
            raise ValueError("请提供本地磁盘上的 .py 文件")
        return collect_python_output(script, timeout, capture_output)
    if not isinstance(code, str) or not code.strip():
        raise ValueError("请输入 Python 代码")
    if len(code.encode("utf-8")) > 32768:
        raise ValueError("内联代码最多 32 KiB，可通过 path 执行本地 .py 文件")
    with TemporaryDirectory(prefix="ha-python-test-") as directory:
        script = Path(directory) / "test_code.py"
        script.write_text(code, encoding="utf-8")
        return collect_python_output(script, timeout, capture_output)


def read_output(stream, queue):
    try:
        with stream:
            while chunk := stream.read(8192):
                queue.put(chunk)
    finally:
        queue.put(None)


class PythonTestPage:
    def __init__(self, panel):
        self.panel = panel
        self.process = None
        self.directory = None
        self.stopping = False
        self.version = PYTHON_VERSION
        self.status = widgets.StringVar(value=f"内置 Python {self.version}")
        toolbar = themed.Frame(panel)
        toolbar.pack(fill="x", pady=(0, 9))
        self.run_button = themed.Button(toolbar, text="运行", command=self.run, style="Action.TButton")
        self.run_button.pack(side="left")
        self.stop_button = themed.Button(toolbar, text="停止", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=6)
        themed.Button(toolbar, text="清空输出", command=self.clear_output).pack(side="left")
        themed.Label(toolbar, textvariable=self.status).pack(side="right")
        panes = themed.Panedwindow(panel, orient="vertical")
        panes.pack(fill="both", expand=True)
        editor = themed.LabelFrame(panes, text="Python 代码", padding=6)
        console = themed.LabelFrame(panes, text="运行输出", padding=6)
        panes.add(editor, weight=3)
        panes.add(console, weight=2)
        self.code = self.text_area(editor, height=12, wrap="none", editor=True)
        self.output = self.text_area(console, height=8, wrap="char")
        self.output.configure(state="disabled")
        self.code.bind("<Control-Return>", self.run)

    @staticmethod
    def text_area(parent, height, wrap, *, editor=False):
        scroll = themed.Scrollbar(parent)
        scroll.pack(side="right", fill="y")
        text_type = SyntaxText if editor else widgets.Text
        language = {"language": "python3"} if editor else {}
        field = text_type(parent, **language, height=height, wrap=wrap, font=("Consolas", 11),
                        background=FIELD, foreground=INK, insertbackground=INK,
                        selectbackground=ACCENT, selectforeground=INK, relief="flat",
                        highlightthickness=1, highlightbackground=RIM, highlightcolor=RIM,
                        padx=8, pady=6, undo=True, yscrollcommand=scroll.set)
        field.pack(side="left", fill="both", expand=True)
        scroll.configure(command=field.yview)
        return field

    def run(self, _event=None):
        if self.process is not None:
            return "break"
        code = self.code.get("1.0", "end-1c")
        if not code.strip():
            self.status.set("请输入 Python 代码")
            return "break"
        self.clear_output()
        self.directory = TemporaryDirectory(prefix="ha-python-test-")
        script = Path(self.directory.name) / "test_code.py"
        try:
            script.write_text(code, encoding="utf-8")
            self.process = start_python_process(script)
        except OSError as error:
            self.directory.cleanup()
            self.directory = None
            self.status.set(f"启动失败 · {error}")
            return "break"
        self.queue = Queue(maxsize=32)
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.received_eof = False
        self.stopping = False
        self.run_button.state(["disabled"])
        self.stop_button.state(["!disabled"])
        self.status.set(f"内置 Python {self.version} · 运行中")
        Thread(target=read_output, args=(self.process.stdout, self.queue), daemon=True).start()
        self.panel.after(60, self.poll)
        return "break"

    def clear_output(self):
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.configure(state="disabled")

    def poll(self):
        chunks = []
        for _ in range(16):
            try:
                chunk = self.queue.get_nowait()
            except Empty:
                break
            if chunk is None:
                self.received_eof = True
                chunks.append(self.decoder.decode(b"", final=True))
                break
            chunks.append(self.decoder.decode(chunk))
        if chunks:
            self.output.configure(state="normal")
            self.output.insert("end", "".join(chunks))
            length = self.output.count("1.0", "end-1c", "chars")
            if length and length[0] > OUTPUT_LIMIT:
                self.output.delete("1.0", f"1.0+{length[0] - OUTPUT_LIMIT}c")
            self.output.configure(state="disabled")
            self.output.see("end")
        exit_code = self.process.poll()
        if self.received_eof and exit_code is not None:
            self.directory.cleanup()
            self.directory = None
            self.process = None
            self.run_button.state(["!disabled"])
            self.stop_button.state(["disabled"])
            if self.stopping:
                self.status.set("已停止")
            elif exit_code:
                self.status.set(f"运行失败 · 退出码 {exit_code}")
            else:
                self.status.set("运行完成 · 退出码 0")
        else:
            self.panel.after(60, self.poll)

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            self.stopping = True
            self.stop_button.state(["disabled"])
            self.status.set("正在停止…")

    def close(self):
        self.stop()
        if self.process is not None:
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        if self.directory is not None:
            self.directory.cleanup()
            self.directory = None
