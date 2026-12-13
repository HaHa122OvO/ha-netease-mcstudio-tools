"开发者平台使用的桌面控件。"
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
import tkinter as tk
import webbrowser
from urllib.parse import urlsplit
from tkinter import ttk


from bedrock_ui.navigation import PageNavigation
from bedrock_ui.skin import PixelMenu, pixel_icon
from bedrock_ui.widgets import button as themed_button, dropdown
from creator_platform.media import ImagePreview, artwork_cover, image_url
from bedrock_ui.theme import (ACCENT, BG as BACKGROUND, CARD as SURFACE, FIELD, FONT, INK as TEXT, MUTED,
                        PAPER_INK, RIM as LINE, SIDEBAR as RAIL, configure_theme)

SURFACE_ALT = "#4c4d4e"
GREEN = "#b4e083"
PRIMARY = "#4eba6b"
PRIMARY_TEXT = PAPER_INK
CYAN = "#9bd9d3"
GOLD = "#f2cd8d"
RED = "#f3a498"


def configure_portal(parent):
    style = ttk.Style(parent)
    if "Bedrock.Button.border" not in style.element_names():
        configure_theme(parent.winfo_toplevel())
    for name, base in (("Portal.TButton", "TButton"), ("PortalPrimary.TButton", "Action.TButton"),
                       ("PortalQuiet.TButton", "TButton"),
                       ("Portal.TEntry", "TEntry"),
                       ("Portal.TCombobox", "TCombobox")):
        style.layout(name, style.layout(base))
        style.configure(name, **(style.configure(base) or {}))
        style.map(name, **style.map(base))
    style.configure("Portal.Treeview", rowheight=40, background=SURFACE, fieldbackground=SURFACE,
                    foreground=TEXT, borderwidth=0, font=(FONT, 10))
    style.configure("Portal.Treeview.Heading", padding=(8, 6), foreground=PAPER_INK,
                    font=(FONT, 9, "bold"))
    style.map("Portal.Treeview", background=[("selected", ACCENT)], foreground=[("selected", TEXT)])
    style.configure("Paged.Portal.Treeview", rowheight=32)
    style.configure("Portal.Horizontal.TProgressbar", background=PRIMARY, troughcolor=SURFACE,
                    bordercolor=SURFACE, lightcolor=PRIMARY, darkcolor=PRIMARY)


def label(parent, text="", *, size=10, bold=False, color=TEXT, bg=None, **options):
    return tk.Label(parent, text=text, fg=color, bg=bg or parent.cget("background"),
                    font=(FONT, size, "bold" if bold else "normal"), anchor="w", justify="left", **options)


def button(parent, text, command, *, primary=False, quiet=False):
    style = "PortalPrimary.TButton" if primary else "PortalQuiet.TButton" if quiet else "Portal.TButton"
    return themed_button(parent, text, command, style=style)


def heading(parent, title, subtitle=""):
    bar = tk.Frame(parent, bg=BACKGROUND)
    bar.pack(fill="x", pady=(0, 14))
    main = tk.Frame(bar, bg=BACKGROUND)
    main.pack(side="left", fill="x", expand=True)
    label(main, title, size=21, bold=True).pack(fill="x")
    if subtitle:
        label(main, subtitle, color=MUTED).pack(fill="x", pady=(3, 0))
    return bar


def portal_datetime(value):
    if not value:
        return None
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdecimal() and len(value) in (10, 13)):
            number = float(value)
            return datetime.fromtimestamp(number / 1000 if number >= 100000000000 else number).astimezone()
        return datetime.fromisoformat(str(value)).astimezone()
    except (OSError, OverflowError, ValueError):
        return None


def date_text(value):
    if not value:
        return "—"
    parsed = portal_datetime(value)
    return parsed.strftime("%Y-%m-%d %H:%M") if parsed else str(value).replace("T", " ")[:16]


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.hidden = True
        if tag in ("br", "li"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.hidden = False
        if tag in ("p", "div", "li"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain_text(value):
    if not isinstance(value, (str, int, float, bool)):
        return ""
    value = str(value)
    if "<" not in value:
        return unescape(value).strip()
    parser = PlainText()
    parser.feed(value)
    return "".join(parser.parts).strip()


class PageTree(ttk.Treeview):
    "按完整可见行数计算页容量的表格。"

    def __init__(self, parent, columns, resized, *, compact=()):
        self.weights = dict(columns)
        self.columns = tuple(self.weights)
        super().__init__(parent, columns=self.columns, show="headings", selectmode="browse",
                         height=1, style="Paged.Portal.Treeview")
        self.compact = compact or self.columns
        self.displayed = self.columns
        self.resized = resized
        self.measured = False
        self.capacity = 10
        self.size_job = None
        self.layout_width = 0
        for name in self.columns:
            self.heading(name, text=name, anchor="w")
            self.column(name, width=60, minwidth=0, stretch=False, anchor="w")
        self.tag_configure("alternate", background=SURFACE_ALT)
        self.bind("<Configure>", self.handle_size, add="+")
        self.bind("<MouseWheel>", lambda _: "break")

    def handle_size(self, event):
        if event.width != self.layout_width:
            self.layout_width = event.width
            self.displayed = self.columns if event.width >= 650 else self.compact
            self.configure(displaycolumns=self.displayed)
            available = max(1, event.width - 4)
            total = sum(self.weights[name] for name in self.displayed)
            used = 0
            for name in self.displayed[:-1]:
                size = available * self.weights[name] // total
                self.column(name, width=size)
                used += size
            self.column(self.displayed[-1], width=available - used)
        if self.size_job is not None:
            self.after_cancel(self.size_job)
        self.size_job = self.after(80, self.measure)

    def measure(self):
        self.size_job = None
        if not self.winfo_ismapped() or self.winfo_height() < 45:
            return
        row_height = int(ttk.Style(self).lookup("Paged.Portal.Treeview", "rowheight") or 32)
        header = max((y + 1 for y in range(2, 64) if self.identify_region(7, y) == "heading"), default=30)
        capacity = min(50, max(1, (self.winfo_height() - header - 3) // row_height))
        if not self.measured or capacity != self.capacity:
            self.measured = True
            self.capacity = capacity
            self.resized()


class WorkList(tk.Frame):
    def __init__(self, parent, open_row, edit_row, more_row, resized):
        super().__init__(parent, bg=SURFACE)
        self.open_row, self.edit_row, self.more_row = open_row, edit_row, more_row
        self.rows = {}
        self.table = PageTree(self, (("资源名称", 32), ("作品编号", 19), ("资源类别", 15),
                                     ("发布时间", 17), ("提审时间", 17), ("状态", 13),
                                     ("查看", 6), ("编辑", 6), ("更多", 7)), resized,
                              compact=("资源名称", "资源类别", "状态", "查看", "编辑", "更多"))
        self.table.pack(fill="both", expand=True)
        self.table.bind("<ButtonRelease-1>", self.click)
        self.table.bind("<Double-1>", self.open_selected)
        self.table.bind("<Return>", self.open_selected)
        self.table.bind("<F2>", lambda _: self.invoke("编辑", self.selected()))
        self.table.bind("<Shift-F10>", lambda _: self.invoke("更多", self.selected()))
        self.table.bind("<Button-3>", self.open_context)
        self.empty = label(self.table, "", color=MUTED, bg=SURFACE)
        self.show([], "请先登录以查看线上作品")

    def selected(self):
        selection = self.table.selection()
        return selection[0] if selection else ""

    def click(self, event):
        iid = self.table.identify_row(event.y)
        column = self.table.identify_column(event.x)
        if iid and column:
            index = int(column[1:]) - 1
            if 0 <= index < len(self.table.displayed):
                return self.invoke(self.table.displayed[index], iid, (event.x_root, event.y_root))

    def open_selected(self, event):
        if event.type == tk.EventType.ButtonPress:
            column = self.table.identify_column(event.x)
            if not column or int(column[1:]) > len(self.table.displayed) - 3:
                return
            return self.invoke("查看", self.table.identify_row(event.y))
        return self.invoke("查看", self.selected())

    def open_context(self, event):
        iid = self.table.identify_row(event.y)
        if iid:
            self.table.selection_set(iid)
            return self.invoke("更多", iid, (event.x_root, event.y_root))

    def invoke(self, action, iid, location=None):
        if iid not in self.rows:
            return
        item, editable = self.rows[iid]
        if action == "查看":
            self.open_row(item)
        elif action == "编辑" and editable:
            self.edit_row(item)
        elif action == "更多":
            self.more_row(self.table, item, editable, location=location)
        else:
            return
        return "break"

    def show(self, rows, empty="当前条件下没有作品"):
        self.table.delete(*self.table.get_children())
        self.rows.clear()
        for index, (name, identifier, category, published, reviewed, status, _tone, editable) in enumerate(rows):
            iid = self.table.insert("", "end", values=(name, identifier, category, published, reviewed,
                                                       status, "查看", "编辑" if editable else "—", "更多 ▾"),
                                    tags=("alternate",) if index % 2 else ())
            self.rows[iid] = ((name, identifier), editable)
        if rows:
            self.empty.place_forget()
        else:
            self.empty.configure(text=empty)
            self.empty.place(relx=.5, rely=.48, anchor="center")


def platform_link(value):
    if not isinstance(value, str):
        return False
    try:
        link = urlsplit(value)
        return link.scheme == "https" and bool(link.hostname) and not link.username and not link.password
    except ValueError:
        return False


DASHBOARD_RANK_LIMIT = 50


class Dashboard(tk.Frame):
    metrics = (
        ("本月钻石", "this_month_diamond", "上月", "last_month_diamond", "month_diamond_diff", GREEN),
        ("昨日钻石", "yesterday_diamond", "近 14 日均值", "days_14_average_diamond", "day_diamond_diff", GOLD),
        ("本月下载", "this_month_download", "上月", "last_month_download", "month_download_diff", CYAN),
        ("昨日下载", "yesterday_download", "近 14 日均值", "days_14_average_download", "day_download_diff", TEXT),
    )

    def __init__(self, parent, open_works, create, open_mail, refresh, ranks, *, open_notices,
                 open_insights, rank_changed, rank_types, rank_kinds, open_mobile, open_agreement, open_social):
        super().__init__(parent, bg=BACKGROUND)
        self.open_notices, self.rank_changed = open_notices, rank_changed
        self.rank_types, self.rank_kinds = rank_types, rank_kinds
        self.rank_dirty = False
        bar = heading(self, "工作台")
        bar.pack_configure(pady=(0, 8))
        button(bar, "刷新工作台", refresh).pack(side="right")

        self.deck = tk.Frame(self, bg=BACKGROUND)
        self.deck.pack(fill="both", expand=True)
        self.main = tk.Frame(self.deck, bg=BACKGROUND)
        self.side = tk.Frame(self.deck, bg=BACKGROUND)
        self.main.grid(row=0, column=0, sticky="nsew", padx=(0, 9))
        self.side.grid(row=0, column=1, sticky="nsew")
        self.deck.rowconfigure(0, weight=1)
        self.deck.columnconfigure(0, weight=3)
        self.deck.columnconfigure(1, weight=1, minsize=248)

        featured = tk.Frame(self.main, bg=BACKGROUND)
        featured.pack(fill="x", pady=(0, 7))
        featured.columnconfigure(0, weight=3)
        featured.columnconfigure(1, weight=2)
        self.hero = tk.Frame(featured, bg=RAIL, padx=10, pady=4)
        self.hero.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.featured = label(self.hero, "", size=10, bold=True, width=1)
        self.featured.pack(fill="x", pady=(0, 1))
        self.banner = ImagePreview(self.hero, width=980, height=410, bg=FIELD, color=MUTED, fallback="暂无推荐配图")
        self.banner.configure(width=1, height=155)
        self.banner.pack(fill="x", pady=(0, 4))
        self.banner.bind("<Button-1>", lambda event: self.read_feature())
        hero_actions = tk.Frame(self.hero, bg=RAIL)
        hero_actions.pack(fill="x", pady=(1, 0))
        self.open_feature = button(hero_actions, "查看", self.read_feature)
        self.open_feature.configure(width=5)
        self.open_feature.pack(side="left")
        self.prev_feature = button(hero_actions, "‹", lambda: self.advance_feature(-1))
        self.prev_feature.configure(width=3)
        self.prev_feature.pack(side="left", padx=(5, 2))
        self.next_feature = button(hero_actions, "›", lambda: self.advance_feature(1))
        self.next_feature.configure(width=3)
        self.next_feature.pack(side="left")
        self.feature_position = label(hero_actions, color=MUTED, size=9)
        self.feature_position.pack(side="left", padx=5)
        self.notices = []
        self.slides = []
        self.articles = []
        self.feature_index = 0

        news = self.news_card = tk.Frame(featured, bg=SURFACE, padx=10, pady=8)
        news.grid(row=0, column=1, sticky="nsew")
        self.news_head = self.panel_title(news, "新闻资讯")
        button(self.news_head, "更多公告", lambda: open_notices("")).pack(side="right")
        self.news = tk.Frame(news, bg=SURFACE)
        self.news.pack(fill="both", expand=True)
        self.news_rows = []

        sections = self.link_sections = tk.Frame(self.main, bg=BACKGROUND)
        sections.pack(fill="x", pady=(0, 7))
        sections.columnconfigure((0, 1), weight=1, uniform="sections")
        tools = tk.Frame(sections, bg=SURFACE, padx=10, pady=8)
        tools.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.panel_title(tools, "开发工具与教程")
        links = (
            ("开发者指南", "https://mc.163.com/dev/guide.html"),
            ("MCStudio 工具下载", "https://adl.netease.com/d/g/mc/c/dev"),
        )
        tool_links = tk.Frame(tools, bg=SURFACE)
        tool_links.pack(fill="x")
        tool_links.columnconfigure((0, 1), weight=1, uniform="tool")
        for index, (title, url) in enumerate(links):
            row, col = divmod(index, 2)
            button(tool_links, title, lambda link=url: webbrowser.open_new_tab(link)).grid(
                row=row, column=col, sticky="ew", padx=2, pady=2)
        button(tool_links, "手机版测试工具下载", open_mobile).grid(
            row=2, column=0, columnspan=2, sticky="ew", padx=2, pady=2)

        platform = tk.Frame(sections, bg=SURFACE, padx=10, pady=8)
        platform.grid(row=0, column=1, sticky="nsew")
        self.panel_title(platform, "平台信息")
        platform_actions = (("协议", open_agreement), ("开发者社媒账号汇总", open_social),
                            ("公告", lambda: open_notices("")))
        for title, action in platform_actions:
            button(platform, title, action).pack(fill="x", padx=2, pady=2)
        self.small_links = tk.Frame(self.main, bg=BACKGROUND)
        self.links_compact = False
        tool_actions = tuple((title, lambda link=url: webbrowser.open_new_tab(link)) for title, url in links)
        self.link_menu("开发工具与教程", (*tool_actions, ("手机版测试工具下载", open_mobile)))
        self.link_menu("平台信息", platform_actions)
        self.stats = tk.Frame(self.main, bg=SURFACE, padx=8, pady=3)
        self.stats.pack(fill="x")
        stats_head = self.panel_title(self.stats, "最新数据")
        button(stats_head, "查看数据分析", open_insights).pack(side="right")
        self.metrics_grid = tk.Frame(self.stats, bg=SURFACE)
        self.metrics_grid.pack(fill="x")
        self.cards, self.values, self.notes = [], [], []
        for index, (title, _, _, _, _, color) in enumerate(self.metrics):
            card = tk.Frame(self.metrics_grid, bg=FIELD, padx=6, pady=3)
            self.cards.append(card)
            icon = pixel_icon(card, "diamond" if index < 2 else "free_download_symbol", 18)
            label(card, title, size=9, color=MUTED, image=icon, compound="left").pack(fill="x")
            number = label(card, "—", size=17, bold=True, color=color)
            number.pack(fill="x", pady=(2, 0))
            self.values.append(number)
            note = label(card, "", size=9, color=MUTED)
            note.pack(fill="x")
            self.notes.append(note)
        self.last_columns = 0
        self.metrics_grid.bind("<Configure>", self.reflow)

        publishing = tk.Frame(self.side, bg=SURFACE, padx=12, pady=10)
        publishing.pack(fill="x", pady=(0, 10))
        self.panel_title(publishing, "资源发布")
        self.create = button(publishing, "发布新资源", create, primary=True)
        self.create.pack(fill="x", pady=(0, 7))
        actions = tk.Frame(publishing, bg=SURFACE)
        actions.pack(fill="x")
        button(actions, "管理作品", open_works).pack(side="left", fill="x", expand=True, padx=(0, 4))
        button(actions, "站内邮件", open_mail).pack(side="left", fill="x", expand=True)

        rank_panel = tk.Frame(self.side, bg=SURFACE, padx=12, pady=10)
        rank_panel.pack(fill="both", expand=True)
        rank_head = self.panel_title(rank_panel, "作品榜单")
        button(rank_head, "查看全部", ranks).pack(side="right")
        selectors = tk.Frame(rank_panel, bg=SURFACE)
        selectors.pack(fill="x", pady=(0, 6))
        self.board = dropdown(selectors, values=tuple(rank_types), width=12, style="Portal.TCombobox")
        self.board.current(0)
        self.board.pack(side="left", fill="x", expand=True, padx=(0, 5))
        self.kind = dropdown(selectors, values=tuple(rank_kinds), width=8, style="Portal.TCombobox")
        self.kind.current(0)
        self.kind.pack(side="left")
        self.board.bind("<<ComboboxSelected>>", self.change_rank)
        self.kind.bind("<<ComboboxSelected>>", self.change_rank)
        navigation = tk.Frame(rank_panel, bg=SURFACE)
        navigation.pack(side="bottom", fill="x", pady=(5, 0))
        self.rank_position = label(navigation, color=MUTED, size=9)
        self.rank_position.pack(side="left")
        self.rank_navigation = PageNavigation(navigation, self.change_rank_page, bg=SURFACE, style="PortalQuiet.TButton")
        self.rank_navigation.pack(side="right")
        self.rank_panel = tk.Frame(rank_panel, bg=SURFACE)
        self.rank_panel.pack(fill="both", expand=True)
        self.rank_panel.pack_propagate(False)
        self.ranking = ()
        self.rank_page = 0
        self.rank_capacity = 1
        self.rank_empty = ""
        self.rank_panel.bind("<Configure>", lambda event: self.fit_ranking(event.height))
        self.layout_job = None
        self.deck.bind("<Configure>", self.queue_layout)
        self.stats.bind("<Configure>", self.queue_layout)
        self.display({}, [])

    @staticmethod
    def panel_title(parent, text):
        header = tk.Frame(parent, bg=parent.cget("bg"))
        header.pack(fill="x", pady=(0, 3))
        label(header, text, size=10, bold=True).pack(side="left")
        return header

    def link_menu(self, title, actions):
        menu = PixelMenu(self.small_links)
        for label_text, command in actions:
            menu.add_command(label_text, command)
        control = button(self.small_links, title, lambda: menu.tk_popup(
            control.winfo_rootx(), control.winfo_rooty() + control.winfo_height()))
        control.pack(side="left", fill="x", expand=True, padx=(0, 4))

    def queue_layout(self, event=None):
        if self.layout_job is None:
            self.layout_job = self.after_idle(self.fit_panels)

    def fit_panels(self):
        self.layout_job = None
        height = self.deck.winfo_height()
        if height <= 1:
            return
        stats_height = self.stats.winfo_reqheight()
        banner_height = int(self.banner.cget("height"))
        hero_controls = self.hero.winfo_reqheight() - banner_height
        full_links = self.link_sections.winfo_reqheight()
        compact = (self.main.winfo_width() < 500
                   or height < stats_height + full_links + hero_controls + 110 + 21)
        if compact != self.links_compact:
            self.links_compact = compact
            if compact:
                self.link_sections.pack_forget()
                self.small_links.pack(fill="x", pady=(0, 7), before=self.stats)
            else:
                self.small_links.pack_forget()
                self.link_sections.pack(fill="x", pady=(0, 7), before=self.stats)

        links_height = self.small_links.winfo_reqheight() if compact else full_links
        feature_height = max(0, height - stats_height - links_height - 21)
        image_height = max(24, min(360, feature_height - hero_controls))
        if image_height != banner_height:
            self.banner.configure(height=image_height)

        if self.news_rows:
            available = max(0, feature_height - self.news_head.winfo_reqheight() - 23)
            row_height = max(button.winfo_reqheight() for button in self.news_rows) + 4
            visible = max(1, available // row_height)
            for index, button in enumerate(self.news_rows):
                if index < visible and not button.winfo_manager():
                    button.pack(fill="x", pady=(0, 4))
                elif index >= visible and button.winfo_manager():
                    button.pack_forget()

    def fit_ranking(self, height, *, force=False):
        capacity = max(1, height // 34)
        if capacity != self.rank_capacity:
            self.rank_page = self.rank_page * self.rank_capacity // capacity
            self.rank_capacity = capacity
            force = True
        if not force:
            return
        count = len(self.ranking)
        pages = max(1, (count + capacity - 1) // capacity)
        self.rank_page = min(self.rank_page, pages - 1)
        start = self.rank_page * capacity
        self.rank_position.configure(text=f"{count} 件 · {self.rank_page + 1} / {pages}" if count else "")
        self.rank_navigation.set_available(self.rank_page > 0, self.rank_page + 1 < pages)
        for widget in self.rank_panel.winfo_children():
            widget.destroy()
        if not count:
            label(self.rank_panel, self.rank_empty, color=MUTED).pack(fill="x", pady=6)
        for index, item in enumerate(self.ranking[start:start + capacity], start + 1):
            bg = SURFACE if index % 2 else SURFACE_ALT
            row = tk.Frame(self.rank_panel, bg=bg, padx=4, pady=3)
            row.pack(fill="x")
            rank = item.get("score_rank") or item.get("rank") or index
            label(row, str(rank), color=GREEN, width=4, bold=True).pack(side="left")
            preview = ImagePreview(row, width=26, height=26, bg=bg, color=MUTED,
                                   icon=pixel_icon(row, "icon_crafting", 22))
            preview.pack(side="left", padx=(0, 5))
            preview.show(artwork_cover(item))
            name = label(row, plain_text(item.get("res_name") or item.get("item_name") or item.get("content"))
                         or "未命名作品", bold=True)
            name.pack(side="left", fill="x", expand=True)

    def change_rank_page(self, step):
        self.rank_page = max(0, self.rank_page + step)
        self.fit_ranking(self.rank_panel.winfo_height(), force=True)

    def reflow(self, event):
        columns = 4 if event.width >= 352 else 2
        if columns == self.last_columns:
            return
        self.last_columns = columns
        for x in range(4):
            self.metrics_grid.columnconfigure(x, weight=int(x < columns), uniform="metrics")
        for i, card in enumerate(self.cards):
            row, col = divmod(i, columns)
            card.grid(row=row, column=col, sticky="nsew", padx=(0, 6) if col < columns - 1 else 0, pady=2)

    def rank_choice(self):
        board = self.rank_types[self.board.get()]
        return board, "mods" if board == "hot_search" else self.rank_kinds[self.kind.get()]

    def change_rank(self, event=None):
        self.kind.configure(state="disabled" if self.rank_choice()[0] == "hot_search" else "readonly")
        self.rank_dirty = True
        self.rank_changed()

    def advance_feature(self, direction):
        count = len(self.slides or self.notices)
        if count:
            self.feature_index = (self.feature_index + direction) % count
            self.display_feature()

    def read_feature(self):
        if self.slides:
            _, _, link = self.slides[self.feature_index]
            if platform_link(link):
                webbrowser.open_new_tab(link)
                return
        title = self.notices[self.feature_index][0] if not self.slides and self.notices else ""
        self.open_notices(title)

    def display_feature(self):
        count = len(self.slides or self.notices)
        self.feature_position.configure(text=f"{self.feature_index + 1} / {count}" if count else "")
        for control in (self.prev_feature, self.next_feature):
            control.state(["!disabled" if count > 1 else "disabled"])
        if self.slides:
            title, image, link = self.slides[self.feature_index]
            self.banner.configure(cursor="hand2" if platform_link(link) else "")
        else:
            title = self.notices[self.feature_index][0] if self.notices else "暂无平台公告"
            image = ""
            self.banner.configure(cursor="")
        self.featured.configure(text=title)
        self.banner.show(image)

    def banner_status(self, text):
        if not self.slides:
            self.banner.fallback = text
            self.banner.redraw()

    def display_feed(self, content, news):
        if isinstance(content, dict) and isinstance(content.get("data"), dict):
            rows = content["data"].get("banner")
            if isinstance(rows, list):
                self.slides = [
                    (plain_text(row.get("content_text") or row.get("content_category")) or "平台推荐",
                     image_url(row["content_pic"]), row.get("jump_target"))
                    for row in rows if isinstance(row, dict) and image_url(row.get("content_pic"))
                ][:16]
                self.feature_index = 0
                self.display_feature()
        if isinstance(news, dict) and isinstance(news.get("data"), list):
            self.articles = [
                (plain_text(row.get("title")), row["link"]) for row in news["data"]
                if isinstance(row, dict) and row.get("title") and platform_link(row.get("link"))
            ][:4]
            self.render_news("暂无新闻资讯")

    def display_notices(self, notices, empty):
        self.notices = []
        if not self.slides:
            self.feature_index = 0
        seen = set()
        for item in notices:
            title = plain_text(item.get("title") or item.get("subject"))
            if title and title not in seen:
                seen.add(title)
                self.notices.append((title, ""))
        self.render_news(empty)
        self.display_feature()

    def render_news(self, empty):
        for child in self.news.winfo_children():
            child.destroy()
        self.news_rows.clear()
        entries = self.articles or self.notices
        if not entries:
            label(self.news, empty, color=MUTED).pack(fill="x", pady=(3, 0))
        for title, link in entries:
            headline = title if len(title) <= 20 else title[:19] + "…"
            if link:
                action = lambda url=link: webbrowser.open_new_tab(url)
            else:
                action = lambda name=title: self.open_notices(name)
            self.news_rows.append(button(self.news, headline, action))
        self.queue_layout()

    def display_overview(self, overview):
        def number(value):
            return f"{value:,}" if type(value) in (int, float) else "—"

        for i, (_, key, caption, baseline, difference, color) in enumerate(self.metrics):
            value = overview.get(key)
            delta = overview.get(difference)
            marker = " ↑" if type(delta) in (int, float) and delta > 0 else " ↓" if type(delta) in (int, float) and delta < 0 else ""
            self.values[i].configure(text=number(value) + marker, fg=color)
            self.notes[i].configure(text=f"{caption}  {number(overview.get(baseline))}")

    def display_ranking(self, ranking, empty):
        self.ranking = tuple(ranking)[:DASHBOARD_RANK_LIMIT]
        self.rank_page = 0
        self.rank_empty = empty
        self.fit_ranking(self.rank_panel.winfo_height(), force=True)

    def display(self, overview, ranking, empty="登录后读取平台数据"):
        self.slides = []
        self.banner_status("暂无推荐配图")
        self.articles = []
        self.rank_dirty = False
        self.display_overview(overview)
        self.display_ranking(ranking, empty)
        self.display_notices([], empty)
