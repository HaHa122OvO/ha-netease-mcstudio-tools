"主窗口内居中的模态对话框及背景遮罩"
from functools import wraps
import re
import tkinter as tk
from tkinter import ttk
from tkinter import colorchooser as native_colorchooser, filedialog as native_filedialog, messagebox as native_messagebox
from types import SimpleNamespace

import win32con
import win32gui

from bedrock_ui.skin import pixel_icon, texture_frame
from bedrock_ui.motion import Motion
from bedrock_ui.theme import BG, EDGE, INK, PAPER, PAPER_INK
from bedrock_ui.widgets import button, text_input


def _show_owned(window, owner):
    window.deiconify()
    window.update_idletasks()
    frame = win32gui.GetAncestor(int(window.wm_frame(), 0), win32con.GA_ROOT)
    owner_frame = win32gui.GetAncestor(int(owner.wm_frame(), 0), win32con.GA_ROOT)
    # 在 Windows 上，Tk 不为无边框窗口设置所有者。
    style = win32gui.GetWindowLong(frame, win32con.GWL_STYLE)
    win32gui.SetWindowLong(frame, win32con.GWL_STYLE, (style & ~win32con.WS_CHILD) | win32con.WS_POPUP)
    win32gui.SetWindowLong(frame, win32con.GWL_HWNDPARENT, owner_frame)
    flags = (win32con.SWP_FRAMECHANGED | win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
             | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
    win32gui.SetWindowPos(frame, 0, 0, 0, 0, 0, flags)


class WindowBackdrop(tk.Toplevel):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.withdraw()
        self.overrideredirect(True)
        self.configure(background="#000000")
        self.attributes("-alpha", 0.62)

    def fit_owner(self):
        x, y = self.owner.winfo_rootx(), self.owner.winfo_rooty()
        width, height = self.owner.winfo_width(), self.owner.winfo_height()
        self.geometry(f"{width}x{height}+{x}+{y}")
        return x, y, width, height


def with_backdrop(show):
    @wraps(show)
    def open_dialog(*args, **kwargs):
        parent = kwargs.get("parent")
        if parent is None:
            return show(*args, **kwargs)
        owner = parent.winfo_toplevel()
        if isinstance(owner, CenteredDialog) or not owner.winfo_viewable():
            return show(*args, **kwargs)
        backdrop = WindowBackdrop(owner)
        backdrop.fit_owner()
        _show_owned(backdrop, owner)
        backdrop.lift()
        try:
            kwargs["parent"] = backdrop
            return show(*args, **kwargs)
        finally:
            backdrop.destroy()
    return open_dialog


filedialog = SimpleNamespace(
    askdirectory=with_backdrop(native_filedialog.askdirectory),
    askopenfilename=with_backdrop(native_filedialog.askopenfilename),
    askopenfilenames=with_backdrop(native_filedialog.askopenfilenames),
    asksaveasfilename=with_backdrop(native_filedialog.asksaveasfilename),
)


class CenteredDialog(tk.Toplevel):
    def __init__(self, parent, title, *, animate=True):
        super().__init__(parent)
        self.withdraw()
        self.owner = parent
        self.title(title)
        self.overrideredirect(True)
        self.configure(background=BG, padx=7, pady=7)
        self.frame_texture = texture_frame(self, "dialog_background_opaque")
        self.scrim = WindowBackdrop(parent)
        self.scrim.bind("<Button-1>", lambda _: self.focus_dialog())
        self.owner_binding = None
        self.animate = animate
        self.fade = Motion(self)
        self.dismissing = False
        self.close_action = self.dismiss
        self.protocol("WM_DELETE_WINDOW", self.request_close)

        title_bar = tk.Frame(self, bg=PAPER, highlightthickness=0)
        title_bar.pack(side="top", fill="x")
        close_icon = pixel_icon(title_bar, "close_button_default", 19)
        self.close_button = ttk.Button(title_bar, text="" if close_icon else "×", image=close_icon or "",
                                       command=self.request_close, style="Icon.TButton")
        self.close_button.pack(side="right", padx=(0, 5), pady=3)
        tk.Label(title_bar, text=title, bg=PAPER, fg=PAPER_INK,
                 font=("Microsoft YaHei UI", 11, "bold")).pack(side="left", padx=12, pady=5)
        tk.Frame(self, bg=EDGE, height=2).pack(side="top", fill="x")

    def request_close(self):
        if not self.dismissing:
            self.close_action()

    def show(self):
        self.owner.update_idletasks()
        self.update_idletasks()
        self.reposition()
        if self.animate:
            self.attributes("-alpha", 0.08)
            self.scrim.attributes("-alpha", 0.04)
        _show_owned(self.scrim, self.owner)
        _show_owned(self, self.scrim)
        self.reposition()
        self.owner_binding = self.owner.bind("<Configure>", self.owner_configured, add="+")
        self.grab_set()
        self.focus_dialog()
        if self.animate:
            self.fade_to(1.0, 0.18)

    def cancel_fade(self):
        self.fade.cancel()

    def fade_to(self, target, duration, on_finished=None):
        opacity_from = float(self.attributes("-alpha"))
        shade_from = float(self.scrim.attributes("-alpha"))

        def update(progress):
            self.attributes("-alpha", opacity_from + (target - opacity_from) * progress)
            self.scrim.attributes("-alpha", shade_from + (0.62 * target - shade_from) * progress)

        self.fade.play(duration, update, on_finished)

    def dismiss(self, on_closed=None):
        if self.dismissing:
            return
        self.dismissing = True

        def finish():
            self.destroy()
            if on_closed is not None:
                on_closed()

        if self.animate and self.winfo_viewable():
            self.attributes("-disabled", True)
            self.fade_to(0.0, 0.14, finish)
        else:
            finish()

    def owner_configured(self, event):
        if event.widget is self.owner:
            self.reposition()

    def reposition(self):
        x, y, width, height = self.scrim.fit_owner()
        # 窗口隐藏时，geometry() 仍会返回请求尺寸。
        requested_width, requested_height = map(int, re.match(r"(\d+)x(\d+)", self.geometry()).groups())
        dialog_width = max(requested_width, self.winfo_reqwidth())
        dialog_height = max(requested_height, self.winfo_reqheight())
        left = x + (width - dialog_width) // 2
        top = y + (height - dialog_height) // 2
        self.geometry(f"{dialog_width}x{dialog_height}+{left}+{top}")

    def focus_dialog(self):
        if self.dismissing:
            return
        self.focus_set()
        self.scrim.lift()
        self.lift(self.scrim)

    def destroy(self):
        if not self.winfo_exists():
            return
        self.cancel_fade()
        if self.owner_binding is not None:
            self.owner.unbind("<Configure>", self.owner_binding)
            self.owner_binding = None
        super().destroy()
        if self.scrim.winfo_exists():
            self.scrim.destroy()


def _wait_for_dialog(dialog, initial):
    owner = dialog.owner
    previous_grab = owner.grab_current()
    previous_focus = owner.focus_get()
    dialog.show()
    initial.focus_set()
    owner.wait_window(dialog)
    if previous_grab is not None and previous_grab.winfo_exists():
        previous_grab.grab_set()
    if previous_focus is not None and previous_focus.winfo_exists():
        previous_focus.focus_set()


def ask_text(title, prompt, *, parent, initialvalue="", show=""):
    "显示基岩风格输入弹窗，取消时返回 None。"
    dialog = CenteredDialog(parent.winfo_toplevel(), title)
    panel = tk.Frame(dialog, bg=BG, padx=14, pady=12)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text=prompt, wraplength=360).pack(anchor="w")
    entry = text_input(panel, width=40, show=show)
    entry.pack(fill="x", pady=(8, 0))
    if initialvalue:
        entry.insert(0, initialvalue)
        entry.selection_range(0, "end")

    result = None

    def accept_text():
        nonlocal result
        if not dialog.dismissing:
            result = entry.get()
            dialog.dismiss()

    footer = tk.Frame(panel, bg=BG)
    footer.pack(fill="x", pady=(12, 0))
    accept = button(footer, "确定", accept_text, style="Action.TButton", width=10)
    accept.pack(side="right")
    cancel = button(footer, "取消", dialog.request_close, width=10)
    cancel.pack(side="right", padx=(0, 6))

    def on_enter(event):
        (cancel if event.widget is cancel else accept).invoke()
        return "break"

    dialog.bind("<Escape>", lambda _: dialog.request_close())
    dialog.bind("<Return>", on_enter)
    _wait_for_dialog(dialog, entry)
    return result


def pixel_message(kind, title, message, *, parent=None, default=None, detail=None, **options):
    parent = parent or tk._default_root
    native = getattr(native_messagebox, kind)
    if parent is None or not parent.winfo_toplevel().winfo_viewable() or options:
        kwargs = dict(options)
        if parent is not None:
            kwargs["parent"] = parent
        if default is not None:
            kwargs["default"] = default
        if detail is not None:
            kwargs["detail"] = detail
        return native(title, message, **kwargs)
    owner = parent.winfo_toplevel()
    dialog = CenteredDialog(owner, title)
    question = kind == "askyesno"
    result = False if question else "ok"

    def close(value):
        nonlocal result
        if not dialog.dismissing:
            result = value
            dialog.dismiss()

    dialog.close_action = lambda: close(False if question else "ok")
    panel = tk.Frame(dialog, bg=BG, padx=16, pady=15)
    panel.pack(fill="both", expand=True)
    text = str(message) + ("\n\n" + str(detail) if detail else "")
    icon_name = "WarningGlyph" if kind in ("showwarning", "showerror") else "icon_book_writable"
    image = pixel_icon(panel, icon_name, 28)
    content = tk.Frame(panel, bg=BG)
    content.pack(fill="both", expand=True)
    if image:
        tk.Label(content, image=image, bg=BG).pack(side="left", anchor="n", padx=(0, 10))
    if len(text) > 760:
        body = tk.Text(content, width=46, height=12, wrap="word", relief="flat", bg=BG, fg=INK,
                       font=("Microsoft YaHei UI", 10))
        scrollbar = ttk.Scrollbar(content, command=body.yview)
        scrollbar.pack(side="right", fill="y")
        body.configure(yscrollcommand=scrollbar.set)
        body.insert("1.0", text)
        body.configure(state="disabled")
        body.pack(side="left", fill="both", expand=True)
    else:
        tk.Label(content, text=text, wraplength=410, justify="left", anchor="nw",
                 fg=INK, bg=BG, font=("Microsoft YaHei UI", 10)).pack(side="left", fill="both", expand=True)
    footer = tk.Frame(panel, bg=BG)
    footer.pack(fill="x", pady=(14, 0))
    accept_result = True if question else "ok"
    accept = ttk.Button(footer, text="确定", command=lambda: close(accept_result), style="Action.TButton", width=10)
    accept.pack(side="right")
    decline = None
    if question:
        decline = ttk.Button(footer, text="取消", command=lambda: close(False), width=10)
        decline.pack(side="right", padx=7)
    initial = decline if default == "no" and decline else accept
    def accept_on_enter(_event):
        focused = owner.focus_get()
        (focused if focused is not None and focused in (accept, decline) else initial).invoke()
        return "break"

    dialog.bind("<Escape>", lambda _: dialog.request_close())
    dialog.bind("<Return>", accept_on_enter)
    _wait_for_dialog(dialog, initial)
    return result


simpledialog = SimpleNamespace(askstring=ask_text)
colorchooser = SimpleNamespace(askcolor=with_backdrop(native_colorchooser.askcolor))

messagebox = SimpleNamespace(
    askyesno=lambda title, message, **options: pixel_message("askyesno", title, message, **options),
    showerror=lambda title, message, **options: pixel_message("showerror", title, message, **options),
    showinfo=lambda title, message, **options: pixel_message("showinfo", title, message, **options),
    showwarning=lambda title, message, **options: pixel_message("showwarning", title, message, **options),
)
