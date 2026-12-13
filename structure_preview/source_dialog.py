"结构源文件的格式化文本编辑器。"
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import ttk

from bedrock_ui.dialogs import CenteredDialog, messagebox
from bedrock_ui.syntax_text import SyntaxText
from bedrock_ui.theme import CARD, FIELD, FONT, INK, MUTED
from bedrock_ui.widgets import button


class StructureSourceDialog(CenteredDialog):
    def __init__(self, owner, document, on_saved, *, title="编辑结构源文件", detail=None):
        super().__init__(owner, title)
        self.document, self.on_saved = document, on_saved
        self.result = Queue()
        self.saving = False
        self.close_action = self.close_editor
        self.geometry("930x660")
        area = tk.Frame(self, bg=CARD, padx=8, pady=8)
        area.pack(fill="both", expand=True)
        tk.Label(area, text=detail or f"{document.path.name} · SNBT", bg=CARD, fg=INK, font=(FONT, 10),
                 anchor="w").pack(fill="x", pady=(0, 5))
        panel = tk.Frame(area, bg=FIELD)
        panel.pack(fill="both", expand=True)
        self.editor = SyntaxText(panel, language="snbt", bg=FIELD, fg=INK, insertbackground=INK, font=("Consolas", 11),
                                 width=44, height=12, wrap="char", undo=True, padx=8, pady=7)
        scroll = ttk.Scrollbar(panel, command=self.editor.yview)
        self.editor.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.editor.pack(side="left", fill="both", expand=True)
        self.editor.insert("1.0", document.text)
        self.editor.edit_reset()
        actions = tk.Frame(area, bg=CARD)
        actions.pack(fill="x", pady=(7, 0))
        self.save_button = button(actions, "保存", self.save, style="Action.TButton")
        self.save_button.pack(side="right", padx=(6, 0))
        button(actions, "关闭", self.close_editor).pack(side="right", padx=(6, 0))
        button(actions, "复制 SNBT", self.copy_text).pack(side="right")
        self.status = tk.Label(actions, bg=CARD, fg=MUTED, anchor="w", font=(FONT, 9), wraplength=650,
                               justify="left")
        self.status.pack(side="left", fill="x", expand=True)
        self.editor.bind("<Control-s>", self.save)
        self.bind("<Escape>", lambda _: self.close_editor())

    def copy_text(self):
        self.clipboard_clear()
        self.clipboard_append(self.editor.get("1.0", "end-1c"))
        self.status.configure(text="已复制 SNBT")

    def close_editor(self):
        if self.saving:
            return
        if self.editor.get("1.0", "end-1c") != self.document.text and not messagebox.askyesno(
                "关闭结构编辑器", "放弃未保存的修改？", parent=self):
            return
        self.dismiss()

    def save(self, _event=None):
        if self.saving:
            return "break"
        source = self.editor.get("1.0", "end-1c")
        if source == self.document.text:
            self.status.configure(text="没有待保存的修改")
            return "break"
        self.saving = True
        self.editor.configure(state="disabled")
        self.save_button.state(("disabled",))
        self.status.configure(text="正在校验并编码结构…")
        document = self.document

        def write():
            try:
                self.result.put((document.save(source), ""))
            except (OSError, ValueError, TypeError, RecursionError, EOFError) as error:
                self.result.put((False, str(error)))

        Thread(target=write, daemon=True).start()
        self.after(60, self.poll_save)
        return "break"

    def poll_save(self):
        try:
            saved, error = self.result.get_nowait()
        except Empty:
            self.after(60, self.poll_save)
            return
        self.saving = False
        if saved:
            self.dismiss(self.on_saved)
        else:
            self.editor.configure(state="normal")
            self.save_button.state(("!disabled",))
            self.status.configure(text=error or "没有待保存的修改")
