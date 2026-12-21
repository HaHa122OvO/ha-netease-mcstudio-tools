"""Anchor and per-axis length widgets for the JSON UI inspector."""
from decimal import Decimal, InvalidOperation
from functools import partial
import json
from bedrock_ui.qt_api import ui as widgets

from bedrock_ui.theme import CARD, FIELD, FONT, INK, MUTED
from bedrock_ui.widgets import checkbox, dropdown, text_input

from .layout import ANCHORS, SIZE_TOKEN


ANCHOR_LABELS = dict(zip(ANCHORS, ("左上", "上中", "右上", "左中", "居中", "右中", "左下", "下中", "右下")))
ANCHOR_GLYPHS = ("↖", "↑", "↗", "←", "·", "→", "↙", "↓", "↘")
FIXED_PERCENT = ("%sm", "%cm")


def follow_choices(axis):
    name, other = ("X", "Y") if axis == 0 else ("Y", "X")
    return {
        "无": "", f"父控件尺寸 {name}": "%", f"最大兄弟控件尺寸 {name}": "%sm",
        f"子控件尺寸 {name}": "%c", f"最大子控件尺寸 {name}": "%cm",
        f"自身尺寸 {other}": "%y" if axis == 0 else "%x",
    }


def split_length(value, references):
    """Return the pixel term, percentage term, and reference of a simple length."""
    if type(value) in (int, float):
        return (str(value), "0", "") if Decimal(str(value)).is_finite() else None
    if not isinstance(value, str):
        return None
    source = value.strip()
    pixels, percent, reference = None, None, ""
    index = 0
    while index < len(source):
        match = SIZE_TOKEN.match(source, index)
        if not match or (index and not match[1]):
            return None
        sign, number, unit = match.groups()
        number = ("-" if sign == "-" else "") + number
        if unit in (None, "px") and pixels is None:
            pixels = number
        elif unit in references and percent is None:
            if unit in FIXED_PERCENT and Decimal(number) != 100:
                return None
            percent, reference = number, unit
        else:
            return None
        index = match.end()
    return (pixels or "0", percent or "0", reference) if index else None


def length_number(text):
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        raise ValueError("请输入有效数字") from None
    if not value.is_finite() or abs(value) > 1_000_000 or value.as_tuple().exponent < -30:
        raise ValueError("请输入 −1000000 到 1000000 之间的数字")
    return value


def decimal_text(number):
    text = format(number, "f").lstrip("+") if number else "0"
    return text.rstrip("0").rstrip(".") if "." in text else text


def make_length(pixels, percent, reference):
    px = length_number(pixels)
    if not reference:
        return int(px) if px == int(px) else float(px)
    ratio = Decimal(100) if reference in FIXED_PERCENT else length_number(percent)
    relative = f"{decimal_text(ratio)}{reference}"
    return f"{relative} {'+' if px > 0 else '-'} {decimal_text(abs(px))}px" if px else relative


def inspector_label(parent, text, *, fg=INK):
    return widgets.Label(parent, text=text, bg=CARD, fg=fg, font=(FONT, 9), anchor="w")


class AnchorPicker(widgets.Frame):
    def __init__(self, parent, label, value, on_change, accent):
        super().__init__(parent, bg=CARD)
        self.value = widgets.StringVar(self, value=value if isinstance(value, str) else "")
        inspector_label(self, label).grid(row=0, column=0, columnspan=3, sticky="w")
        for index, (anchor, glyph) in enumerate(zip(ANCHOR_LABELS, ANCHOR_GLYPHS, strict=True)):
            control = widgets.Radiobutton(
                self, text=glyph, value=anchor, variable=self.value, indicatoron=False,
                width=2, height=1, bd=0, relief="flat", offrelief="flat", takefocus=True,
                bg=FIELD, fg=INK, activebackground=accent, activeforeground=INK, selectcolor=accent,
                highlightthickness=1, highlightcolor=MUTED, highlightbackground=CARD, font=(FONT, 10),
                command=partial(on_change, anchor),
            )
            control.grid(row=1 + index // 3, column=index % 3, padx=1, pady=1, sticky="nsew")
        name = ANCHOR_LABELS.get(value, value) if isinstance(value, str) else str(value)
        inspector_label(self, name, fg=MUTED).grid(
            row=4, column=0, columnspan=3, sticky="w"
        )


class LayoutAxis(widgets.Frame):
    """One axis, with structured inputs for common values and raw editing for expressions."""
    def __init__(self, parent, axis, value, *, adaptive, on_change, show_error):
        super().__init__(parent, bg=CARD)
        self.on_change, self.show_error = on_change, show_error
        self.adaptive = adaptive
        self.choices = follow_choices(axis)
        self.axis = "XY"[axis]
        self.columnconfigure((1, 3), weight=1, uniform="length")
        self.raw = None
        adapted = adaptive and value == "default"
        parts = ("0", "0", "") if adapted else split_length(value, self.choices.values())
        if parts is None:
            self.raw_json = not isinstance(value, str)
            self.raw = widgets.StringVar(self, value=json.dumps(value, ensure_ascii=False) if self.raw_json else value)
            entry = text_input(self, textvariable=self.raw, width=9)
            inspector_label(self, self.axis).grid(row=0, column=0, sticky="w", padx=(0, 4))
            entry.grid(row=0, column=1, columnspan=4, sticky="ew")
            inspector_label(self, "表达式", fg=MUTED).grid(row=1, column=1, columnspan=4, sticky="w")
            self.before = self.raw.get()
            entry.bind("<Return>", self.commit)
            entry.bind("<FocusOut>", self.commit)
            return

        pixels, percent, unit = parts
        initial = next(label for label, reference in self.choices.items() if reference == unit)
        self.pixels = widgets.StringVar(self, value=pixels)
        self.percent = widgets.StringVar(self, value=percent)
        self.follow = widgets.StringVar(self, value=initial)
        self.fit = widgets.BooleanVar(self, value=adapted)
        inspector_label(self, self.axis).grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.pixel_input = text_input(self, textvariable=self.pixels, width=6)
        self.percent_input = text_input(self, textvariable=self.percent, width=6)
        self.pixel_input.grid(row=0, column=1, sticky="ew")
        inspector_label(self, "PX", fg=MUTED).grid(row=0, column=2, padx=(3, 7))
        self.percent_input.grid(row=0, column=3, sticky="ew")
        inspector_label(self, "%", fg=MUTED).grid(row=0, column=4, padx=(3, 0))

        options = widgets.Frame(self, bg=CARD)
        options.grid(row=1, column=1, columnspan=4, sticky="ew", pady=(2, 0))
        if self.adaptive:
            checkbox(options, "适应", self.fit, command=self.changed, style="Property.TCheckbutton").pack(
                side="left", padx=(0, 5))
        inspector_label(options, "跟随", fg=MUTED).pack(side="left", padx=(0, 3))
        self.selector = dropdown(options, values=tuple(self.choices), textvariable=self.follow, width=8)
        self.selector.pack(side="left", fill="x", expand=True)
        self.selector.bind("<<ComboboxSelected>>", self.changed)
        for entry in (self.pixel_input, self.percent_input):
            entry.bind("<Return>", self.commit)
            entry.bind("<FocusOut>", self.commit)
        self.update_state()
        self.before = self.values()

    def values(self):
        return self.pixels.get(), self.percent.get(), self.choices[self.follow.get()], self.fit.get()

    def update_state(self):
        reference, fit = self.choices[self.follow.get()], self.fit.get()
        if reference in FIXED_PERCENT:
            self.percent.set("100")
        self.pixel_input.configure(state="disabled" if fit else "normal")
        self.percent_input.configure(state="normal" if not fit and reference and reference not in FIXED_PERCENT
                                     else "disabled")
        self.selector.configure(state="disabled" if fit else "readonly")

    def changed(self, _event=None):
        self.update_state()
        return self.commit()

    def commit(self, _event=None):
        if not self.winfo_exists():
            return
        values = self.raw.get() if self.raw is not None else self.values()
        if values == self.before:
            return
        try:
            if self.raw is not None:
                value = values.strip()
                if not value:
                    raise ValueError("请输入 JSON UI 尺寸表达式")
                if self.raw_json:
                    value = json.loads(value)
            else:
                pixels, percent, reference, fit = values
                value = "default" if fit else make_length(pixels, percent, reference)
        except ValueError as error:
            self.show_error(f"{self.axis} 轴 · {error}")
            return "break"
        if self.on_change(value):
            self.before = values
        return "break"
