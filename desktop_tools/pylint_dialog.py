"在开发工具中选择检查目标并查看 Pylint 报告。"
import json
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

from bedrock_ui.dialogs import CenteredDialog, filedialog
from bedrock_ui.qt_api import themed, ui as widgets
from bedrock_ui.theme import FIELD, INK
from bedrock_ui.widgets import button, checkbox, text_input
from desktop_tools.pylint_check import check_python


class PylintDialog(CenteredDialog):
    def __init__(self, parent):
        super().__init__(parent, "Pylint 静态检查")
        self.geometry("850x590")
        self.path = widgets.StringVar(self)
        self.strict = widgets.BooleanVar(self)
        self.status = widgets.StringVar(self, "请选择检查目标。文件夹和压缩包内的子目录会递归检查。")
        self.results = Queue()
        self.report = ""
        body = themed.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        self.path_input = text_input(body, textvariable=self.path)
        self.path_input.pack(fill="x", pady=(0, 8))
        choices = themed.Frame(body)
        choices.pack(fill="x", pady=(0, 10))
        self.pick_buttons = [
            button(choices, "选择 .py 文件…", lambda: self.choose((("Python 脚本", "*.py"),))),
            button(choices, "选择文件夹…", self.choose),
            button(choices, "选择压缩包…", lambda: self.choose(
                (("ZIP 格式压缩包", "*.zip *.mcaddon *.mcpack *.mcworld"),))),
        ]
        for picker in self.pick_buttons:
            picker.pack(side="left", padx=(0, 6))
        self.strict_toggle = checkbox(choices, "完整 Pylint 检查", self.strict)
        self.strict_toggle.pack(side="left", padx=(6, 0))
        self.start_button = button(choices, "开始检查", self.start, style="Action.TButton")
        self.start_button.pack(side="right")
        themed.Label(body, textvariable=self.status, wraplength=770).pack(anchor="w", pady=(0, 5))
        self.preview = widgets.Text(body, wrap="none", height=15, background=FIELD, foreground=INK,
                                    font=("Consolas", 10), state="disabled")
        self.preview.pack(fill="both", expand=True)
        footer = themed.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        button(footer, "关闭", self.dismiss).pack(side="right")
        self.copy_button = button(footer, "复制 JSON", self.copy_report)
        self.copy_button.configure(state="disabled")
        self.copy_button.pack(side="right", padx=6)
        self.show()

    def choose(self, filetypes=None):
        if filetypes is None:
            path = filedialog.askdirectory(parent=self, title="选择要检查的文件夹")
        else:
            path = filedialog.askopenfilename(parent=self, title="选择要检查的文件", filetypes=filetypes)
        if path:
            self.path.set(path)

    def display_report(self, text):
        self.report = text
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", text)
        self.preview.configure(state="disabled")
        self.copy_button.configure(state="normal" if text else "disabled")

    def copy_report(self):
        self.clipboard_clear()
        self.clipboard_append(self.report)

    def start(self):
        source = self.path.get().strip()
        if not source:
            self.status.set("请选择要检查的 .py 文件、文件夹或压缩包")
            return
        self.display_report("")
        self.status.set("正在检查 Python 2.7 脚本…")
        strict = self.strict.get()
        controls = (self.path_input, self.start_button, self.strict_toggle, *self.pick_buttons)
        for control in controls:
            control.configure(state="disabled")
        results = self.results

        def work():
            try:
                report = check_python(Path(source), strict=strict)
                results.put((report, json.dumps(report, ensure_ascii=False, indent=2)))
            except ValueError as error:
                results.put((None, str(error)))

        Thread(target=work, daemon=True).start()
        self.after(45, lambda: self.receive(controls))

    def receive(self, controls):
        if self.dismissing:
            return
        try:
            report, text = self.results.get_nowait()
        except Empty:
            self.after(45, lambda: self.receive(controls))
            return
        for control in controls:
            control.configure(state="normal")
        if report is None:
            self.status.set(text)
            return
        self.status.set(f"检查完成，发现 {len(report[0]['code_check'])} 项错误")
        self.display_report(text)
