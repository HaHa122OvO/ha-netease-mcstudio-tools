"基岩风格的滚动面板、列表和网格。"
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed

from bedrock_ui.skin import skin_for
from bedrock_ui.theme import ACCENT, BG, CARD, FIELD, RIM


class ScrollPanel(widgets.Frame):
    "可按鼠标滚轮滚动的面板，内容放在 body 容器中。"

    def __init__(self, parent, bg=BG):
        super().__init__(parent, bg=bg)
        self.canvas = widgets.Canvas(self, bg=bg, highlightthickness=0, takefocus=False, yscrollincrement=16)
        scrollbar = themed.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.body = widgets.Frame(self.canvas, bg=bg)
        tag = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(tag, width=event.width))
        self.body.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<MouseWheel>", self.wheel)
        self.body.bind("<MouseWheel>", self.wheel)

    def wheel(self, event):
        if event.delta:
            self.canvas.yview_scroll(-int(event.delta / abs(event.delta)) * 3, "units")
        return "break"

    def bind_wheel(self, widget):
        if widget.winfo_class() not in ("Text", "TCombobox", "Treeview", "Listbox"):
            widget.bind("<MouseWheel>", self.wheel)
        for child in widget.winfo_children():
            self.bind_wheel(child)


class ScrollList(widgets.Frame):
    "带滚动条的单选列表，可用 table 设置列、插入条目以及绑定选择事件。"

    def __init__(self, parent, columns, *, height=12, bg=CARD, border=RIM, alternate=None,
                 style="Treeview", show="headings"):
        super().__init__(parent, bg=bg, highlightbackground=border, highlightthickness=1)
        columns = tuple(columns)
        self.table = themed.Treeview(self, columns=[title for title, _ in columns], show=show,
                                  selectmode="browse", height=height, style=style)
        for index, (title, width) in enumerate(columns):
            self.table.heading(title, text=title, anchor="w")
            self.table.column(title, width=width, stretch=index == len(columns) - 1, minwidth=60)
        if alternate:
            self.table.tag_configure("alternate", background=alternate)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.table.grid(row=0, column=0, sticky="nsew")
        scrollbar = themed.Scrollbar(self, orient="vertical", command=self.table.yview)
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        self.table.configure(yscrollcommand=scrollbar.set)



class CheckList(themed.Treeview):
    "使用原版复选框图片的列表，整行可点击并支持键盘勾选。"

    def __init__(self, parent, title, is_checked, on_toggle, **options):
        super().__init__(parent, columns=("name",), show=("tree", "headings"), style="CheckList.Treeview",
                         selectmode="none", **options)
        self.is_checked = is_checked
        self.on_toggle = on_toggle
        self.hovered = ""
        self.pressed = ""
        self.focused = ""
        skin = skin_for(self)
        self.indicators = {
            (False, False): skin.image("checkbox_space", 2),
            (True, False): skin.image("checkbox_check", 2),
            (False, True): skin.image("checkbox_spaceHover", 2),
            (True, True): skin.image("checkbox_checkHover", 2),
        }
        self.heading("#0", text="启用")
        self.heading("name", text=title, anchor="w")
        self.column("#0", width=62, minwidth=62, stretch=False, anchor="center")
        self.column("name", width=238, minwidth=95, stretch=True, anchor="w")
        for tag, color in (("checked", "#344730"), ("hover", "#505455"), ("checked_hover", ACCENT),
                           ("pressed", FIELD), ("focus", "#484e49")):
            self.tag_configure(tag, background=color)
        self.bind("<Motion>", self.hover)
        self.bind("<Leave>", self.leave)
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<space>", self.toggle_focused)
        self.bind("<Return>", self.toggle_focused)
        for key in ("<Up>", "<Down>", "<FocusIn>", "<FocusOut>"):
            self.bind(key, self.schedule_focus, add="+")

    def replace(self, entries):
        active = self.focus()
        self.hovered = self.pressed = self.focused = ""
        self.configure(cursor="")
        self.delete(*self.get_children())
        for key, title in entries:
            self.insert("", "end", iid=key, values=(title,))
            self.paint(key)
        if active and self.exists(active):
            self.focus(active)
        self.show_focus()

    def paint(self, key):
        if not key or not self.exists(key):
            return
        checked = self.is_checked(key)
        hover = key == self.hovered
        if key == self.pressed:
            tag = "pressed"
        elif hover:
            tag = "checked_hover" if checked else "hover"
        elif checked:
            tag = "checked"
        elif key == self.focused:
            tag = "focus"
        else:
            tag = ""
        self.item(key, tags=(tag,) if tag else (), image=self.indicators[checked, hover])

    def pointer_row(self, event):
        return self.identify_row(event.y) if self.identify_region(event.x, event.y) in ("tree", "cell") else ""

    def hover(self, event):
        row = self.pointer_row(event) if not self.instate(["disabled"]) else ""
        if row != self.hovered:
            old, self.hovered = self.hovered, row
            self.configure(cursor="hand2" if row else "")
            self.paint(old)
            self.paint(row)

    def leave(self, _event=None):
        old, self.hovered = self.hovered, ""
        self.configure(cursor="")
        self.paint(old)

    def press(self, event):
        row = self.pointer_row(event)
        if row and not self.instate(["disabled"]):
            old, self.pressed = self.pressed, row
            self.focus(row)
            self.focus_set()
            self.paint(old)
            self.paint(row)
            return "break"

    def release(self, event):
        if not self.pressed:
            return
        row, self.pressed = self.pressed, ""
        if row == self.pointer_row(event) and not self.instate(["disabled"]):
            self.on_toggle(row)
        self.paint(row)
        self.show_focus()
        return "break"

    def toggle_focused(self, _event):
        row = self.focus()
        if not row:
            row = next(iter(self.get_children()), "")
            if row:
                self.focus(row)
        if row and not self.instate(["disabled"]):
            self.on_toggle(row)
            self.paint(row)
            self.show_focus()
        return "break"

    def schedule_focus(self, _event):
        self.after_idle(self.show_focus)

    def show_focus(self):
        if not self.winfo_exists():
            return
        old, self.focused = self.focused, self.focus() if self.focus_get() is self else ""
        self.paint(old)
        self.paint(self.focused)


class TileGrid(widgets.Frame):
    "等宽网格，将子控件按从左到右的顺序排列。"

    def __init__(self, parent, *, columns, gap=3, **options):
        super().__init__(parent, **options)
        self.columns = columns
        self.gap = gap
        self.columnconfigure(tuple(range(columns)), weight=1, uniform="tile")

    def place_tile(self, widget, index):
        row, column = divmod(index, self.columns)
        widget.grid(row=row, column=column, sticky="nsew", padx=self.gap, pady=self.gap)
