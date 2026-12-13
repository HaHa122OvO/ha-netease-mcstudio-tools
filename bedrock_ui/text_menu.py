"文本控件的像素风格右键菜单。"
import tkinter as tk

from bedrock_ui.skin import PixelMenu


def copy_text(widget, value):
    if value:
        widget.clipboard_clear()
        widget.clipboard_append(value)


def show_text_menu(widget, x, y):
    text = isinstance(widget, tk.Text)
    if not text and "show" in widget.keys() and widget.cget("show"):
        return
    value = widget.get("1.0", "end-1c") if text else widget.get()
    if text:
        selected = widget.get("sel.first", "sel.last") if widget.tag_ranges("sel") else ""
        select_all = lambda: widget.tag_add("sel", "1.0", "end-1c")
    else:
        selected = (widget.tk.call("string", "range", value, widget.index("sel.first"), widget.index("sel.last") - 1)
                    if widget.selection_present() else "")
        select_all = lambda: widget.selection_range(0, "end")
    menu = PixelMenu(widget, resume_selection=True)
    menu.add_command("复制选中内容", lambda: copy_text(widget, selected), state="normal" if selected else "disabled")
    menu.add_command("复制全部文字", lambda: copy_text(widget, value), state="normal" if value else "disabled")
    menu.add_command("全选", select_all, state="normal" if value else "disabled")
    if str(widget.cget("state")) == "normal":
        menu.add_separator()
        menu.add_command("剪切", lambda: widget.event_generate("<<Cut>>"), state="normal" if selected else "disabled")
        menu.add_command("粘贴", lambda: widget.event_generate("<<Paste>>"))
    menu.tk_popup(x, y)
    return "break"


def install_text_menus(root):
    if getattr(root, "_bedrock_text_menus", False):
        return
    root._bedrock_text_menus = True
    for kind in ("Text", "Entry", "TEntry", "TCombobox", "Spinbox", "TSpinbox"):
        root.bind_class(kind, "<ButtonRelease-3>", lambda e: show_text_menu(e.widget, e.x_root, e.y_root), add="+")
        root.bind_class(kind, "<Shift-F10>", lambda e: show_text_menu(
            e.widget, e.widget.winfo_rootx() + 8, e.widget.winfo_rooty() + 8), add="+")


def bind_label_copy(widget, text=None):
    def popup(event):
        value = text if text is not None else str(widget.cget("text"))
        if value:
            menu = PixelMenu(widget)
            menu.add_command("复制文字", lambda: copy_text(widget, value))
            menu.tk_popup(event.x_root, event.y_root)
            return "break"
    widget.bind("<ButtonRelease-3>", popup, add="+")
