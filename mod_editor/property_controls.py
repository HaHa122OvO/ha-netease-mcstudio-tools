"属性检查器的选择、数值、颜色和文本输入控件。"
import re
import tkinter as tk
from tkinter import ttk

from bedrock_ui.dialogs import colorchooser
from bedrock_ui.theme import CARD, FIELD, INK
from bedrock_ui.widgets import button, dropdown, text_input
from .documents import parse_jsonc


def choice_input(parent, value, choices):
    labels = {f"{title} · {key}" if key != title else key: key
              for key, title in sorted(choices.items(), key=lambda item: str(item[0]).casefold())}
    current = next((label for label, key in labels.items() if key == value), None)
    if current is None:
        current = str(value)
        labels[current] = value
    control = dropdown(parent, values=tuple(labels), width=1)
    control.set(current)
    return control, lambda: labels[control.get()]


def number_input(parent, value, limits=None, *, strict=False):
    limits = limits or (-1000000000, 1000000000)
    control = ttk.Spinbox(parent, from_=min(limits[0], value), to=max(limits[1], value),
                          increment=0.1 if type(value) is float else 1, width=1)
    control.set(str(value))

    def read():
        result, _ = parse_jsonc(control.get())
        allowed = (int, float) if type(value) is float else (int,)
        if type(result) not in allowed:
            raise ValueError("请输入与字段类型相符的数字")
        if strict and not limits[0] <= result <= limits[1]:
            raise ValueError(f"数值应在 {limits[0]} 到 {limits[1]} 之间")
        return result

    return control, read


def text_input_modes(parent, value, multiline, apply, status):
    frame = tk.Frame(parent, bg=CARD)
    actions = tk.Frame(frame, bg=CARD)
    actions.pack(fill="x", pady=(0, 4))
    editor = tk.Frame(frame, bg=CARD)
    editor.pack(fill="x")
    single = text_input(editor, width=1)
    multi = tk.Text(editor, height=5, width=1, bg=FIELD, fg=INK, insertbackground=INK, wrap="word", undo=True)
    single.bind("<Return>", lambda _: apply())
    mode = None

    def read():
        return multi.get("1.0", "end-1c") if mode else single.get()

    def switch(next_mode, initial=None):
        nonlocal mode
        if next_mode == mode:
            return
        text = initial if initial is not None else read()
        if not next_mode and "\n" in text:
            status("文本包含换行。删去换行后可以切回单行")
            return
        single.pack_forget()
        multi.pack_forget()
        mode = next_mode
        if mode:
            multi.delete("1.0", "end")
            multi.insert("1.0", text)
            multi.pack(fill="x")
        else:
            single.delete(0, "end")
            single.insert(0, text)
            single.pack(fill="x")
        single_button.configure(style="Action.TButton" if not mode else "TButton")
        multi_button.configure(style="Action.TButton" if mode else "TButton")
        if initial is None:
            (multi if mode else single).focus_set()

    single_button = button(actions, "单行", lambda: switch(False), width=5)
    multi_button = button(actions, "多行", lambda: switch(True), width=5)
    single_button.pack(side="left")
    multi_button.pack(side="left", padx=(4, 0))
    switch(multiline or "\n" in value, initial=value)
    return frame, read


def color_input(parent, value, style):
    frame = tk.Frame(parent, bg=CARD)
    sample = tk.Button(frame, bg=CARD, activebackground=CARD, width=3, relief="solid", borderwidth=1)
    sample.pack(side="left", padx=(0, 5))

    if style == "rgb":
        controls = []
        for label, part in zip(("R", "G", "B"), value):
            ttk.Label(frame, text=label).pack(side="left", padx=(0, 2))
            control, read_number = number_input(frame, part, (0, 255), strict=True)
            control.pack(side="left", fill="x", expand=True, padx=(0, 5))
            controls.append((control, read_number))

        def read():
            return [read_number() for _, read_number in controls]

        def set_value(hex_code):
            for offset, (control, _) in enumerate(controls):
                control.set(str(int(hex_code[1 + 2 * offset:3 + 2 * offset], 16)))

        def preview():
            return "#{:02x}{:02x}{:02x}".format(*read())

    else:
        control = text_input(frame, width=1)
        control.insert(0, value)
        control.pack(side="left", fill="x", expand=True, padx=(0, 5))

        def read():
            return control.get()

        def set_value(hex_code):
            control.delete(0, "end")
            control.insert(0, hex_code)

        def preview():
            return read()

    def refresh(_event=None):
        try:
            candidate = preview()
        except ValueError:
            candidate = ""
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", candidate):
            candidate = CARD
        sample.configure(bg=candidate, activebackground=candidate)
        return candidate

    def choose():
        initial = refresh()
        _, result = colorchooser.askcolor(color=initial, parent=frame)
        if result:
            set_value(result)
            refresh()

    for widget in frame.winfo_children():
        if isinstance(widget, (ttk.Entry, ttk.Spinbox)):
            widget.bind("<KeyRelease>", refresh, add="+")
            widget.bind("<FocusOut>", refresh, add="+")
            if isinstance(widget, ttk.Spinbox):
                widget.configure(command=refresh)
    sample.configure(command=choose)
    button(frame, "调色盘…", choose, width=7).pack(side="right")
    refresh()
    return frame, read


BLOCK_FACES = (("up", "顶面"), ("down", "底面"), ("north", "北面"), ("south", "南面"), ("west", "西面"), ("east", "东面"))


def block_texture_input(parent, value, choices):
    frame = tk.Frame(parent, bg=CARD)
    mode = dropdown(frame, values=("六面贴图一致", "分别设置六面"), width=17)
    mode.pack(anchor="w", pady=(0, 5))
    area = tk.Frame(frame, bg=CARD)
    area.pack(fill="x")
    members = value.copy() if isinstance(value, dict) else {}
    uniform = value if isinstance(value, str) else members.get("all", next(iter(members.values()), ""))
    previous_mode = 1 if isinstance(value, dict) else 0
    mode.current(previous_mode)
    getters = {}

    def draw():
        for widget in area.winfo_children():
            widget.destroy()
        getters.clear()
        if mode.current() == 0:
            control, getters["all"] = choice_input(area, uniform, choices)
            control.pack(fill="x")
        else:
            for key, label in BLOCK_FACES:
                row = tk.Frame(area, bg=CARD)
                row.pack(fill="x", pady=1)
                ttk.Label(row, text=label, width=5).pack(side="left")
                fallback = members.get("side", uniform) if key not in ("up", "down") else uniform
                control, getters[key] = choice_input(row, members.get(key, members.get("all", fallback)), choices)
                control.pack(fill="x", expand=True)

    def change_mode(_event):
        nonlocal previous_mode, uniform
        if previous_mode == 0:
            uniform = getters["all"]()
            members.update({key: uniform for key, _ in BLOCK_FACES})
        else:
            members.update({key: read() for key, read in getters.items()})
            uniform = members["up"]
        previous_mode = mode.current()
        draw()

    def read():
        if mode.current() == 0:
            return getters["all"]()
        result = members.copy()
        for key, get in getters.items():
            current = get()
            fallback = members.get("all", members.get("side", uniform) if key not in ("up", "down") else uniform)
            if key in members or current != fallback:
                result[key] = current
        return result

    mode.bind("<<ComboboxSelected>>", change_mode)
    draw()
    return frame, read
