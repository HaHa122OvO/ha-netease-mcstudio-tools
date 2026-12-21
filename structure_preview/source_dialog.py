"结构源文件的格式化文本编辑器。"
from queue import Empty, Queue
from threading import Thread
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed

from bedrock_ui.dialogs import CenteredDialog, messagebox
from bedrock_ui.theme import CARD, FIELD, FONT, INK, MUTED
from bedrock_ui.virtual_text import TextBuffer, VirtualText
from bedrock_ui.widgets import button, text_input


class StructureSourceDialog(CenteredDialog):
    def __init__(self, owner, document, on_saved, *, title="编辑结构源文件", detail=None):
        super().__init__(owner, title)
        self.document, self.on_saved = document, on_saved
        self.result = Queue()
        self.operation = self.job = self.initial = self.match = None
        self.query, self.lines = widgets.StringVar(self), widgets.StringVar(self)
        self.close_action = self.close_editor
        self.geometry("930x660")
        area = widgets.Frame(self, bg=CARD, padx=8, pady=8)
        area.pack(fill="both", expand=True)
        widgets.Label(area, text=detail or f"{document.path.name} · SNBT", bg=CARD, fg=INK, font=(FONT, 10),
                 anchor="w").pack(fill="x", pady=(0, 5))
        row = themed.Frame(area)
        row.pack(fill="x", pady=(0, 5))
        self.find_box = text_input(row, textvariable=self.query, search=True)
        self.find_box.pack(side="left", fill="x", expand=True)
        self.find_box.bind("<Return>", lambda _event: self.find())
        self.find_box.bind("<Shift-Return>", lambda _event: self.find(backwards=True))
        button(row, "上一个", lambda: self.find(backwards=True)).pack(side="left", padx=4)
        button(row, "下一个", self.find).pack(side="left")
        self.viewport = VirtualText(area, copy_all=self.copy_text, on_scroll=self.update_lines, language="snbt",
                                    bg=FIELD, fg=INK, insertbackground=INK, font=("Consolas", 11),
                                    width=44, height=12, padx=8, pady=7)
        self.viewport.pack(fill="both", expand=True)
        self.editor = self.viewport.editor
        actions = widgets.Frame(area, bg=CARD)
        actions.pack(fill="x", pady=(7, 0))
        self.save_button = button(actions, "保存", self.save, style="Action.TButton", state="disabled")
        self.save_button.pack(side="right", padx=(6, 0))
        button(actions, "关闭", self.close_editor).pack(side="right", padx=(6, 0))
        self.copy_button = button(actions, "复制 SNBT", self.copy_text, state="disabled")
        self.copy_button.pack(side="right")
        widgets.Label(actions, textvariable=self.lines, bg=CARD, fg=MUTED, font=(FONT, 9)).pack(side="right", padx=8)
        self.status = widgets.Label(actions, bg=CARD, fg=MUTED, anchor="w", font=(FONT, 9), wraplength=550,
                               justify="left")
        self.status.pack(side="left", fill="x", expand=True)
        self.editor.bind("<Control-s>", self.save)
        self.bind("<Control-f>", self.focus_query)
        self.bind("<Escape>", lambda _: self.close_editor())
        self.bind("<Destroy>", self.stop, add="+")
        self.query.trace_add("write", self.reset_match)
        self.submit("load", "正在建立 SNBT 行索引…", lambda: TextBuffer.open(document.text))

    def update_lines(self, first, total):
        self.lines.set(f"第 {first:,} / {total:,} 行")

    def focus_query(self, _event=None):
        self.find_box.focus_set()
        self.find_box.selection_range(0, "end")
        return "break"

    def reset_match(self, *_):
        self.match = None
        self.editor.tag_remove("find_match", "1.0", "end")

    def find(self, backwards=False):
        query = self.query.get()
        if not query or self.operation or self.initial is None:
            return "break"
        buffer = self.viewport.sync()
        row, _ = self.viewport.position()
        column = len(self.editor.get("insert linestart", "insert"))
        if self.match is not None and self.match[0] is buffer and self.match[1] == query:
            row, _, start, end = self.match[2]
            column = start if backwards else end
        self.submit("find", "正在查找全文…", lambda: (buffer, query, buffer.find(query, row, column, backwards)))
        return "break"

    def show_match(self, result):
        buffer, query, match = result
        if query != self.query.get():
            self.status.configure(text="")
            return
        self.reset_match()
        if match is None:
            self.status.configure(text="没有找到匹配文本")
            return
        self.match = buffer, query, match
        row, text, start, end = match
        left = len(text[:start].encode("utf-16-le")) // 2
        right = len(text[:end].encode("utf-16-le")) // 2
        self.viewport.center(row, left)
        local = row - self.viewport.first + 1
        self.editor.tag_add("find_match", f"{local}.{left}", f"{local}.{right}")
        self.status.configure(text=f"找到匹配 · 第 {row + 1:,} 行")

    def copy_text(self, *, cut=False):
        if self.operation is None and self.initial is not None:
            buffer = self.viewport.sync()
            self.submit("cut" if cut else "copy", "正在准备复制 SNBT…", buffer.text)

    def save(self, _event=None):
        if self.operation is None and self.initial is not None:
            buffer = self.viewport.sync()
            if buffer is self.initial:
                self.status.configure(text="没有待保存的修改")
            else:
                document = self.document
                self.submit("save", "正在校验并编码结构…", lambda: document.save(buffer.text()))
        return "break"

    def submit(self, operation, message, task):
        self.operation = operation
        self.set_locked(True)
        self.status.configure(text=message)
        queue = self.result

        def work():
            try:
                queue.put((task(), ""))
            except MemoryError:
                queue.put((None, "可用内存不足，无法处理此结构"))
            except (OSError, ValueError, TypeError, RecursionError, EOFError) as error:
                queue.put((None, str(error)))

        Thread(target=work, daemon=True).start()
        self.job = self.after(30, self.poll_result)

    def poll_result(self):
        self.job = None
        try:
            result, error = self.result.get_nowait()
        except Empty:
            self.job = self.after(30, self.poll_result)
            return
        operation, self.operation = self.operation, None
        if operation == "load":
            if not error:
                self.initial = result
                self.viewport.open(result)
                self.status.configure(text="")
            else:
                self.status.configure(text=error)
            self.set_locked(self.initial is None)
            return
        self.set_locked(False)
        if error:
            self.status.configure(text=error)
        elif operation == "find":
            self.show_match(result)
        elif operation == "save":
            if result:
                self.dismiss(self.on_saved)
            else:
                self.initial = self.viewport.buffer
                self.status.configure(text="没有待保存的修改")
        else:
            try:
                self.clipboard_clear()
                self.clipboard_append(result)
            except widgets.UiError as failure:
                self.status.configure(text=str(failure))
                return
            if operation == "cut":
                self.viewport.replace_all("")
            self.status.configure(text="已剪切 SNBT" if operation == "cut" else "已复制 SNBT")

    def set_locked(self, locked):
        self.viewport.set_locked(locked)
        for control in (self.save_button, self.copy_button):
            control.state(("disabled" if locked else "!disabled",))

    def close_editor(self):
        if self.operation in ("save", "copy", "cut"):
            return
        if self.initial is not None and self.viewport.sync() is not self.initial and not messagebox.askyesno(
                "关闭结构编辑器", "放弃未保存的修改？", parent=self):
            return
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None
        self.dismiss()

    def stop(self, event):
        if event.widget is self and self.job is not None:
            self.after_cancel(self.job)
            self.job = None
