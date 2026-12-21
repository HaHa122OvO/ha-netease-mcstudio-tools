"基岩风格的分页、搜索和筛选控件。"
from bedrock_ui.qt_api import ui as widgets

from bedrock_ui.theme import BG, CARD, FONT, MUTED
from bedrock_ui.widgets import button, dropdown, text_input


class PageNavigation(widgets.Frame):
    "分页栏，传出翻页步长，可选页码显示和直接跳页。"

    def __init__(self, parent, step, *, bg=BG, style="TButton", position=None,
                 on_jump=None, entry_style="TEntry"):
        super().__init__(parent, bg=bg)
        if on_jump is not None:
            self.page_number = widgets.StringVar(self, value="1")
            self.entry = text_input(self, width=5, textvariable=self.page_number, style=entry_style)
            self.entry.pack(side="left", padx=(0, 6))
            self.entry.bind("<Return>", lambda _: on_jump())
        self.previous = button(self, "上一页", lambda: step(-1), style=style)
        self.previous.pack(side="left", padx=(0, 6))
        if position is not None:
            widgets.Label(self, textvariable=position, bg=bg, fg=MUTED, font=(FONT, 10)).pack(side="left", padx=(3, 9))
        self.next = button(self, "下一页", lambda: step(1), style=style)
        self.next.pack(side="left")
        self.set_available(False, False)

    def set_available(self, has_previous, has_next):
        self.previous.state(("!disabled" if has_previous else "disabled",))
        self.next.state(("!disabled" if has_next else "disabled",))


class SearchField(widgets.Frame):
    "带标题的搜索输入框，支持上下布局和回车查询。"

    def __init__(self, parent, title, *, bg=BG, stacked=False, on_search=None, **entry_options):
        super().__init__(parent, bg=bg)
        self.caption = widgets.Label(self, text=title, bg=bg, fg=MUTED,
                                font=(FONT, 9, "bold") if stacked else (FONT, 10))
        self.entry = text_input(self, **entry_options)
        if stacked:
            self.caption.pack(anchor="w", pady=(0, 3))
            self.entry.pack(fill="x")
        else:
            self.caption.pack(side="left", padx=(0, 8))
            self.entry.pack(side="left", fill="x", expand=True)
        if on_search is not None:
            self.entry.bind("<Return>", lambda _: on_search())


def filter_choice(parent, title, values, width=11, *, bg=CARD, style="TCombobox", bold=False):
    "在筛选栏中添加一个带标题的只读下拉框。"
    group = widgets.Frame(parent, bg=bg)
    group.pack(side="left", padx=(0, 8))
    widgets.Label(group, text=title, bg=bg, fg=MUTED,
             font=(FONT, 9, "bold" if bold else "normal")).pack(anchor="w", pady=(0, 3))
    values = tuple(values)
    control = dropdown(group, values=values, width=width, style=style)
    if values:
        control.current(0)
    control.pack(fill="x")
    return control
