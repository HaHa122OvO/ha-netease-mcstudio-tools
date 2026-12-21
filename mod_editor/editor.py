"作品库的模组配置编辑窗口。"
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
import os
import re
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from uuid import uuid4

from PIL import Image
from bedrock_ui.qt_api import pil_pixmap
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import font, themed

from bedrock_ui.collections import ScrollList
from bedrock_ui.dialogs import CenteredDialog, ask_text, colorchooser, messagebox
from bedrock_ui.navigation import SearchField
from bedrock_ui.skin import PixelMenu
from bedrock_ui.syntax_text import SOURCE_EDIT_IDLE_MS, SyntaxText
from bedrock_ui.theme import BG, CARD, EDGE, FIELD, FONT, INK, MUTED
from bedrock_ui.widgets import button, checkbox, dropdown, text_input
from .assets import ProjectAssets, walk_files
from .catalog import Component, ComponentCatalog, NAMES, array_default, field_defaults, is_legacy
from .field_metadata import (SOUND_CATEGORIES, accepts_decimal, can_append_array, book_fields,
                             color_style, command_arg, enum_choices, field_hint, field_name, numeric_range)
from .property_controls import bind_value_input, block_texture_input, choice_input, color_input, number_input, text_input_modes
from .documents import (BODY_KEYS, CATEGORIES, CHINESE_LANGUAGE, CONFIG_LABELS, FIXED_NAMES, IDENTIFIER, MUSIC, NEW_OPTIONS, PYTHON,
                         RESOURCE, Configuration, Document, config_display_name, creation_sides, new_configuration,
                         parse_jsonc, scan_project)

PAIRED_KINDS = ("实体", "物品", "方块")
SOURCE_ORDER = {"行为": 0, "资源": 1, "书本封面": 0, "目录": 1, "章节": 2}
TITLES = {dict: "对象", list: "数组", str: "文字", bool: "开关", int: "整数", float: "小数", type(None): "空值"}
DEFAULTS = {"JSON 值": None, "对象": {}, "数组": [], "文字": "", "开关": False, "整数": 0, "小数": 0.0, "空值": None}


def configuration_group(record):
    "按配置标识或书本目录查找同一配置的源文件。"
    if record.kind in PAIRED_KINDS and IDENTIFIER.fullmatch(record.identifier):
        return record.kind, record.identifier
    if record.kind == "书本":
        parts = record.path.relative_to(record.pack).parts
        if len(parts) >= 3:
            return record.kind, record.pack, parts[1]
    return None


def text_value(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=4)


def source_area(parent, height=6):
    panel = widgets.Frame(parent, bg=CARD)
    panel.rowconfigure(0, weight=1)
    panel.columnconfigure(0, weight=1)
    editor = SyntaxText(panel, language="json", height=height, wrap="none", undo=True, background=FIELD,
                        foreground=INK, insertbackground=INK, font=("Consolas", 11), padx=8, pady=6)
    ybar = themed.Scrollbar(panel, command=editor.yview)
    xbar = themed.Scrollbar(panel, orient="horizontal", command=editor.xview)
    editor.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
    editor.grid(row=0, column=0, sticky="nsew")
    ybar.grid(row=0, column=1, sticky="ns")
    xbar.grid(row=1, column=0, sticky="ew")
    return panel, editor


class EditorDialog(CenteredDialog):
    "编辑器子弹窗关闭后恢复父窗口的模态状态。"

    def __init__(self, owner, title):
        super().__init__(owner.winfo_toplevel(), title)

    def show(self):
        self.previous_grab = self.owner.grab_current()
        super().show()

    def destroy(self):
        parent = getattr(self, "previous_grab", None)
        super().destroy()
        if parent is not None and parent.winfo_exists() and parent.grab_current() is None:
            parent.grab_set()


class ChoiceDialog(EditorDialog):
    "可搜索的组件或字段选择器。"

    def __init__(self, owner, title, options, add):
        super().__init__(owner, title)
        self.options, self.add = options, add
        self.geometry("740x490")
        self.pattern = widgets.StringVar(self)
        search = SearchField(self, "搜索", textvariable=self.pattern, search=True)
        search.pack(fill="x", padx=10, pady=8)
        footer = themed.Frame(self)
        footer.pack(side="bottom", fill="x", padx=10, pady=8)
        button(footer, "关闭", self.dismiss).pack(side="right")
        self.accept = button(footer, "添加选中项", self.submit, style="Action.TButton")
        self.accept.pack(side="right", padx=7)
        panel = ScrollList(self, (("键名", 245), ("名称", 122), ("类型", 61), ("说明", 268)), height=9)
        panel.pack(fill="both", expand=True, padx=10)
        self.table = panel.table
        self.table.configure(selectmode="extended")
        self.keys = {}
        self.table.bind("<<TreeviewSelect>>", self.update_accept)
        self.table.bind("<Double-1>", lambda _: self.submit())
        self.table.bind("<Return>", lambda _: self.submit())
        self.pattern.trace_add("write", lambda *_: self.filter())
        self.bind("<Escape>", lambda _: self.dismiss())
        self.filter()
        self.show()
        search.entry.focus_set()

    def filter(self):
        self.table.delete(*self.table.get_children())
        self.keys.clear()
        query = self.pattern.get().strip().casefold()
        for key, option in sorted(self.options.items()):
            if query in f"{key} {option.name} {option.description}".casefold():
                row = self.table.insert("", "end", values=(key, option.name, TITLES.get(type(option.default), ""),
                                                           " ".join(option.description.split())))
                self.keys[row] = key
        self.update_accept()

    def update_accept(self, event=None):
        self.accept.configure(state="normal" if self.table.selection() else "disabled")

    def submit(self):
        selected = [self.keys[row] for row in self.table.selection()]
        if selected:
            self.dismiss(lambda: self.add(selected))


class ModEditor(widgets.Frame):
    "在主窗口内并排显示作品文件、源码和属性。"

    def __init__(self, parent, project, on_close, switch=None, structure=None):
        super().__init__(parent, bg=BG)
        self.project = project
        self.on_close = on_close
        self.switch, self.structure = switch, structure
        self.document = self.record = self.data = None
        self.documents, self.load_errors, self.sections = {}, {}, {}
        self.parse_errors, self.inspected_sources, self.parsed = {}, {}, {}
        self.source_positions = {}
        self.catalog = ComponentCatalog()
        self.assets = ProjectAssets()
        self.texture_thumbnails = {}
        self.files = self.group = self.source_records = self.packs = ()
        self.configurations = {}
        self.visible, self.paths, self.reverse_paths = {}, {}, {}
        self.results = Queue()
        self.scan_job = self.source_job = self.initial_layout_job = None
        self.status = widgets.StringVar(self)
        self.search = widgets.StringVar(self)
        self.category = "全部"
        self.build()
        self.start_scan()

    def build(self):
        toolbar = widgets.Frame(self, bg=BG)
        toolbar.pack(fill="x", padx=12, pady=(10, 8))
        button(toolbar, "‹ 作品库", self.close_editor).pack(side="left", padx=(0, 12))
        if self.switch:
            button(toolbar, "模组配置", lambda: None, style="CategorySelected.TButton").pack(side="left", padx=2)
            button(toolbar, "JSON UI", self.switch, style="Category.TButton").pack(side="left", padx=2)
        if self.structure:
            button(toolbar, "结构预览", self.structure, style="Category.TButton").pack(side="left", padx=(2, 8))
        title = widgets.Label(toolbar, text=self.project.name, anchor="w", width=1, bg=BG, fg=INK,
                         font=(FONT, 14, "bold"))
        title.pack(side="left", fill="x", expand=True)
        self.save_button = button(toolbar, "保存", self.save, style="Action.TButton", width=8, state="disabled")
        self.save_button.pack(side="right")
        for label, operation in (("校验", self.validate), ("重做", self.redo), ("撤销", self.undo),
                                 ("重新载入", self.reload), ("打开目录", self.open_folder)):
            button(toolbar, label, operation, width=8).pack(side="right", padx=(0, 5))
        self.tools_button = button(toolbar, "工具 ▾", self.open_model_tools, width=8)
        self.tools_button.pack(side="right", padx=(0, 5))

        footer = widgets.Frame(self, bg=BG)
        footer.pack(side="bottom", fill="x", padx=12, pady=(5, 7))
        themed.Label(footer, textvariable=self.status, width=1, anchor="w").pack(fill="x")

        self.panes = widgets.PanedWindow(self, orient="horizontal", bg=EDGE, sashwidth=7, bd=0, relief="flat")
        self.panes.pack(fill="both", expand=True, padx=12)
        left = widgets.Frame(self.panes, bg=CARD, padx=9, pady=9)
        middle = widgets.Frame(self.panes, bg=FIELD)
        self.properties = widgets.Frame(self.panes, bg=CARD, padx=9, pady=9)
        self.panes.add(left, minsize=231, width=285, stretch="always")
        self.panes.add(middle, minsize=245, width=435, stretch="always")
        self.panes.add(self.properties, minsize=325, width=376, stretch="always")
        self.build_files(left)
        self.build_source(middle)
        self.build_properties()
        self.panes_arranged = False
        self.panes.bind("<Configure>", self.request_layout)
        window = self.winfo_toplevel()
        self.keys = {"<Control-s>": window.bind("<Control-s>", self.save_visible, add="+")}

    def request_layout(self, _event=None):
        if self.initial_layout_job is None:
            self.initial_layout_job = self.after_idle(self.fit_panes)

    def fit_panes(self):
        self.initial_layout_job = None
        width = self.panes.winfo_width()
        if width < 231 + 245 + 325 + 14:
            return
        if self.panes_arranged:
            first, second = (self.panes.sash_coord(index)[0] for index in (0, 1))
        else:
            first = min(440, int(width * 0.24))
            second = width - max(325, int(width * 0.34)) - 7
            self.panes_arranged = True
        # 窗口缩小时会按比例压缩分栏，需要重新约束两条分隔线。
        first = max(231, min(first, width - 245 - 325 - 14))
        second = max(first + 245 + 7, min(second, width - 325 - 7))
        self.panes.sash_place(0, first, 0)
        self.panes.sash_place(1, second, 0)

    def build_files(self, left):
        heading = widgets.Frame(left, bg=CARD)
        heading.pack(fill="x", pady=(0, 8))
        widgets.Label(heading, text="配置文件", bg=CARD, fg=INK, font=(FONT, 11, "bold")).pack(side="left")
        self.new_button = button(heading, "新建…", self.new_file, state="disabled", style="Action.TButton", width=6)
        self.new_button.pack(side="right")
        search = SearchField(left, "搜索", search=True, textvariable=self.search, bg=CARD, width=1)
        search.pack(fill="x", pady=(0, 8))
        self.search.trace_add("write", lambda *_: self.refresh_files())
        button(left, "重新扫描", self.start_scan, width=8).pack(side="bottom", anchor="w", pady=(7, 0))
        browser = widgets.Frame(left, bg=CARD)
        browser.pack(fill="both", expand=True)
        categories = widgets.Frame(browser, bg=CARD, width=106)
        categories.pack(side="left", fill="y", padx=(0, 5))
        categories.pack_propagate(False)
        themed.Label(categories, text="类型").pack(fill="x", pady=(0, 4))
        scrollbar = themed.Scrollbar(categories)
        scrollbar.pack(side="right", fill="y")
        self.kind = themed.Treeview(categories, show="tree", selectmode="browse", yscrollcommand=scrollbar.set)
        self.kind.column("#0", width=77, minwidth=35)
        scrollbar.configure(command=self.kind.yview)
        self.kind.pack(fill="both", expand=True)
        for kind in ("全部", *CATEGORIES):
            self.kind.insert("", "end", iid=kind, text=CONFIG_LABELS.get(kind, kind))
        self.kind.selection_set("全部")
        self.kind.bind("<<TreeviewSelect>>", self.choose_category)
        listing = ScrollList(browser, (("标识或文件名", 135), ("来源", 81)), height=10)
        listing.pack(side="right", fill="both", expand=True)
        self.file_table = listing.table
        self.file_font = font.Font(root=self, font=(FONT, 10))
        horizontal = themed.Scrollbar(listing, orient="horizontal", command=self.file_table.xview)
        horizontal.grid(row=1, column=0, sticky="ew")

        def scroll(first, last):
            horizontal.set(first, last)
            if float(first) == 0 and float(last) == 1:
                horizontal.grid_remove()
            else:
                horizontal.grid()

        self.file_table.configure(xscrollcommand=scroll)
        self.file_table.column("标识或文件名", minwidth=50, stretch=True)
        self.file_table.column("来源", stretch=False, minwidth=59, width=73)
        self.file_table.bind("<Configure>", self.fit_file_columns, add="+")
        self.file_table.tag_configure("error", foreground="#ff9a9a")
        self.file_table.bind("<<TreeviewSelect>>", self.open_selected)
        self.file_table.bind("<Button-3>", self.file_context_menu)

    def fit_file_columns(self, event):
        columns = ("标识或文件名", "来源") if event.width >= 212 else ("标识或文件名",)
        if self.file_table.cget("displaycolumns") != columns:
            self.file_table.configure(displaycolumns=columns)

    def build_source(self, middle):
        header = widgets.Frame(middle, bg=CARD, padx=9, pady=8)
        header.pack(fill="x")
        self.source_heading = widgets.Label(header, text="源码", bg=CARD, fg=INK, font=(FONT, 11, "bold"))
        self.source_heading.pack(side="left")
        self.source_choice = dropdown(header, state="disabled", width=14)
        self.source_choice.pack(side="right", padx=(4, 0))
        self.source_choice.bind("<<ComboboxSelected>>", self.open_source)
        self.location = widgets.Label(middle, text="从左侧选择配置文件", bg=BG, fg=MUTED, anchor="w",
                                 padx=9, pady=5, width=1, font=(FONT, 9))
        self.location.pack(fill="x")
        area, self.editor = source_area(middle, height=12)
        area.pack(fill="both", expand=True)
        self.editor.configure(width=1, state="disabled")
        self.editor.tag_configure("invalid", background="#713848")
        self.editor.document().contentsChange.connect(self.source_modified)
        self.editor.bind("<Control-z>", self.undo)
        self.editor.bind("<Control-y>", self.redo)

    def build_properties(self):
        widgets.Label(self.properties, text="属性检查器", bg=CARD, fg=INK,
                 font=(FONT, 11, "bold")).pack(anchor="w", pady=(0, 8))
        finder = SearchField(self.properties, "查找", bg=CARD, search=True, on_search=self.find_field, width=1)
        finder.pack(fill="x", pady=(0, 7))
        self.field_search = finder.entry
        self.companions = dropdown(self.properties, state="disabled", width=1)
        self.companions.pack(fill="x", pady=(0, 6))
        self.companions.bind("<<ComboboxSelected>>", self.open_companion)
        self.name_target = None
        self.name_record = None
        self.syncing_name = False
        self.name_value = widgets.StringVar(self)
        self.name_panel = themed.Frame(self.properties)
        self.name_panel.columnconfigure(1, weight=1)
        themed.Label(self.name_panel, text="游戏内名称").grid(row=0, column=0, padx=(0, 6))
        self.name_input = text_input(self.name_panel, textvariable=self.name_value, width=1)
        self.name_input.grid(row=0, column=1, sticky="ew")
        self.name_value.trace_add("write", self.name_changed)
        self.name_path = themed.Label(self.name_panel, wraplength=260)
        self.name_path.grid(row=1, column=0, columnspan=2, sticky="w", pady=(3, 0))
        actions = widgets.Frame(self.properties, bg=CARD)
        self.property_actions = actions
        actions.pack(fill="x", pady=(0, 8))
        self.property_buttons = []
        self.property_columns = 0
        for label, operation in (("添加组件", self.add_component), ("添加属性", self.add_property),
                                 ("添加数组项", self.add_array), ("移除所选", self.remove_property)):
            self.property_buttons.append(button(actions, label, operation, width=7, state="disabled"))
        actions.bind("<Configure>", self.fit_property_buttons)

        lower = widgets.Frame(self.properties, bg=CARD, pady=7)
        lower.pack(side="bottom", fill="x")
        self.field_help = widgets.Label(lower, text="", bg=CARD, fg=MUTED, justify="left", anchor="w",
                                   width=1, font=(FONT, 9), wraplength=290)
        self.field_help.pack(fill="x", pady=(0, 4))
        lower.bind("<Configure>", lambda event: self.field_help.configure(wraplength=max(80, event.width - 4)))
        self.value_row = widgets.Frame(lower, bg=CARD)
        self.value_row.pack(fill="x")

        frame = widgets.Frame(self.properties, bg=CARD)
        frame.pack(fill="both", expand=True)
        self.tree = themed.Treeview(frame, show=("tree", "headings"), columns=("value",), selectmode="browse")
        self.tree.heading("#0", text="属性", anchor="w")
        self.tree.heading("value", text="值", anchor="w")
        self.tree.column("#0", width=186, minwidth=135)
        self.tree.column("value", width=105, minwidth=68)
        bar = themed.Scrollbar(frame, command=self.tree.yview)
        bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.property_previews = {}
        self.inline_editor = None
        self.inline_flush = self.field_flush = None
        self.preview_job = None
        def update_scroll(first, last):
            bar.set(first, last)
            self.schedule_property_previews()
        self.tree.configure(yscrollcommand=update_scroll)
        self.tree.bind("<Configure>", self.schedule_property_previews, add="+")
        self.tree.bind("<ButtonRelease-1>", self.schedule_property_previews, add="+")
        self.tree.bind("<<TreeviewOpen>>", self.open_property_branch)
        self.tree.bind("<<TreeviewClose>>", self.schedule_property_previews, add="+")
        self.tree.tag_configure("section", background=BG, foreground=INK, font=(FONT, 10, "bold"))
        self.tree.bind("<<TreeviewSelect>>", self.show_field)
        self.tree.bind("<Double-1>", self.edit_cell)
        self.field_path = None

    def fit_property_buttons(self, event):
        columns = 4 if event.width >= 384 else 2
        if columns == self.property_columns:
            return
        self.property_columns = columns
        for column in range(4):
            event.widget.columnconfigure(column, weight=int(column < columns))
        for index, control in enumerate(self.property_buttons):
            row, column = divmod(index, columns)
            control.grid(row=row, column=column, sticky="ew", padx=(0, 3) if column + 1 < columns else 0,
                         pady=(3 if row else 0, 0))

    def start_scan(self):
        if self.scan_job is not None:
            return
        self.status.set("正在读取当前作品的配置与组件资料…")
        project = Path(self.project.folder)

        def run():
            try:
                catalog = ComponentCatalog()
                catalog.load_local()
                packs, files = scan_project(project, catalog.collect)
                self.results.put((packs, files, catalog, ProjectAssets(packs, files), None))
            except (OSError, ValueError, RecursionError) as error:
                self.results.put(((), (), None, None, str(error)))

        Thread(target=run, daemon=True).start()
        self.scan_job = self.after(80, self.finish_scan)

    def finish_scan(self):
        try:
            packs, files, catalog, assets, error = self.results.get_nowait()
        except Empty:
            self.scan_job = self.after(80, self.finish_scan)
            return
        self.scan_job = None
        if error:
            self.status.set(error)
            return
        self.files, self.catalog, self.assets = files, catalog, assets
        self.texture_thumbnails.clear()
        self.index_configurations()
        self.packs = packs
        self.refresh_files()
        totals = Counter(identity[0] for identity in self.configurations)
        self.status.set(f"{len(packs)} 个包 · {totals['实体']} 个实体 · {totals['物品']} 个物品 · "
                        f"{totals['书本']} 本书 · {len(files)} 份文件"
                        if packs else "作品中没有可读取的模组包")

    def new_file(self):
        if self.category == "声音":
            self.new_sound()
            return
        project = Path(self.project.folder).resolve()
        available_sides = {side for _, side in self.packs}
        options = tuple(kind for kind in NEW_OPTIONS if available_sides.intersection(creation_sides(kind)))
        if not options:
            return
        dialog = EditorDialog(self, "新建配置")
        form = themed.Frame(dialog, padding=10)
        form.pack(fill="both", expand=True)
        listing = ScrollList(form, (("配置类型", 410),), height=9)
        listing.pack(fill="both", expand=True, pady=(0, 8))
        kind = listing.table
        for option in options:
            kind.insert("", "end", iid=option, values=(CONFIG_LABELS.get(option, option),))
        first = self.category if self.category in options else options[0]
        kind.selection_set(first)
        kind.focus(first)
        kind.see(first)
        themed.Label(form, text="模组包").pack(anchor="w")
        pack = dropdown(form)
        pack.pack(fill="x", pady=(3, 6))
        themed.Label(form, text="标识或文件名").pack(anchor="w")
        name = text_input(form)
        name.pack(fill="x", pady=(3, 6))
        hint = themed.Label(form, wraplength=450)
        hint.pack(fill="x")
        packs = []

        def choose_kind(_event=None):
            selection = kind.selection()
            if not selection:
                return
            selected = selection[0]
            packs[:] = [(path, side) for path, side in self.packs if side in creation_sides(selected)]
            pack.configure(values=[f"{path.relative_to(project).as_posix()} · {'资源包' if side == RESOURCE else '行为包'}"
                                   for path, side in packs])
            pack.current(next((i for i, (path, _) in enumerate(packs) if self.record and path == self.record.pack), 0))
            name.configure(state="normal")
            name.delete(0, "end")
            fixed = FIXED_NAMES.get(selected)
            if fixed:
                name.insert(0, fixed)
                name.configure(state="readonly")
            elif selected == "声音":
                name.configure(state="disabled")
            examples = {
                "维度": "例如 overworld、nether 或 the_end",
                "自定义维度": "例如 dm22",
                "生物群系": "例如 dm22/plains，继承对应原版群系",
                "界面": "保存后可在 JSON UI 中打开并按需注册",
                "物品分组": "自定义分组至少需要两个物品，图标从组内物品选择。",
                "结构池": "输入命名空间标识符，随后添加候选结构。",
                "大型特征生成": "输入命名空间标识符，随后选择起始结构池。",
                "声音": "继续后可选择资源包中的音频文件。",
                MUSIC: "设置背景音乐播放场景。若已有配置，将打开现有文件。",
            }
            hint.configure(text=examples.get(selected, ""))

        kind.bind("<<TreeviewSelect>>", choose_kind)
        choose_kind()

        def create():
            if not kind.selection() or pack.current() < 0:
                hint.configure(text="请选择配置类型和模组包")
                return
            selected = kind.selection()[0]
            destination, side = packs[pack.current()]
            if selected == "声音":
                dialog.dismiss(lambda: self.new_sound(destination))
                return
            if selected == MUSIC:
                path = destination / "sounds" / "music_definitions.json"
                if path.is_file():
                    record = Configuration(path, destination, project, MUSIC, "资源包", path.stem)
                    dialog.dismiss(lambda: self.open_record(record))
                    return
            try:
                record, source = new_configuration(project, destination, selected, name.get().strip(), side)
            except (ValueError, OSError) as error:
                hint.configure(text=str(error))
            else:
                dialog.dismiss(lambda: self.open_record(record, initial=source))

        actions = themed.Frame(form)
        actions.pack(fill="x", pady=(6, 0))
        button(actions, "开始编辑", create, style="Action.TButton").pack(side="right")
        button(actions, "取消", dialog.dismiss).pack(side="right", padx=(0, 6))
        dialog.geometry("510x580")
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        name.bind("<Return>", lambda _: create())
        kind.bind("<Return>", lambda _: create())
        dialog.show()
        kind.focus_set()

    def new_sound(self, preferred=None):
        packs = tuple(path for path, side in self.packs if side == "resource_packs")
        if not packs:
            self.status.set("作品中没有可写入音效定义的资源包")
            return
        project = Path(self.project.folder).resolve()
        dialog = EditorDialog(self, "新增音效")
        form = themed.Frame(dialog, padding=12)
        form.pack(fill="both", expand=True)

        def place(label, control):
            themed.Label(form, text=label).pack(anchor="w")
            control.pack(fill="x", pady=(3, 8))
            return control

        pack = place("资源包", dropdown(form, values=[path.relative_to(project).as_posix() for path in packs]))
        selected = preferred or (self.record.pack if self.record else None)
        pack.current(packs.index(selected) if selected in packs else 0)
        name = place("音效 ID", text_input(form))
        categories = tuple(SOUND_CATEGORIES)
        category = place("分类", dropdown(form, values=[f"{SOUND_CATEGORIES[key]} · {key}" for key in categories]))
        category.current(categories.index("neutral"))
        audio = place("音频文件", dropdown(form))
        hint = themed.Label(form, wraplength=440)
        hint.pack(fill="x")
        paths = {}

        def choose_pack(_event=None):
            folder = packs[pack.current()]
            paths.clear()
            paths.update((path.relative_to(folder).as_posix(), path)
                         for path in walk_files(folder / "sounds")
                         if path.suffix.lower() in (".ogg", ".wav", ".fsb", ".mp3"))
            audio.configure(values=tuple(paths), state="readonly" if paths else "disabled")
            audio.set(next(iter(paths), ""))
            hint.configure(text="" if paths else "这个资源包的 sounds 目录中还没有音频文件。")

        def add():
            sound_id = name.get().strip()
            if not re.fullmatch(r"[A-Za-z0-9_.:-]+", sound_id):
                hint.configure(text="请输入音效 ID，例如 ha.ui.click")
                return
            path = paths.get(audio.get())
            if path is None or not path.is_file():
                hint.configure(text="请选择资源包中存在的音频文件")
                return
            folder = packs[pack.current()]
            source = path.relative_to(folder).with_suffix("").as_posix()
            definition = {"category": categories[category.current()], "sounds": [source]}
            target = folder / "sounds" / "sound_definitions.json"
            record = next((item for item in self.files if item.path == target and not item.entry),
                          Configuration(target, folder, project, "声音", "资源包", target.stem))
            dialog.dismiss(lambda: self.add_sound_definition(record, sound_id, definition))

        pack.bind("<<ComboboxSelected>>", choose_pack)
        choose_pack()
        actions = themed.Frame(form)
        actions.pack(fill="x", pady=(6, 0))
        button(actions, "新增音效", add, style="Action.TButton").pack(side="right")
        button(actions, "取消", dialog.dismiss).pack(side="right", padx=(0, 6))
        name.bind("<Return>", lambda _: add())
        dialog.geometry("490x350")
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        dialog.show()
        name.focus_set()

    def add_sound_definition(self, record, sound_id, definition):
        if record.path not in self.documents and not record.path.exists():
            source = {"format_version": "1.14.0", "sound_definitions": {sound_id: definition}}
            return self.open_record(record, initial=text_value(source) + "\n")
        if not self.open_record(record) or not self.read_editor():
            return False
        if self.record != record:
            self.activate_source(record)
            self.read_editor(())
        data = self.data_for(record)
        if not isinstance(data, dict):
            self.status.set("音效定义文件的根节点应为对象")
            return False
        wrapped = "sound_definitions" in data or "format_version" in data
        definitions = data.get("sound_definitions", {}) if wrapped else data
        if not isinstance(definitions, dict):
            self.status.set("sound_definitions 应为对象")
            return False
        if sound_id in definitions:
            self.status.set(f"音效 ID 已存在 · {sound_id}")
            return False
        if wrapped and "sound_definitions" not in data:
            self.commit_property((), data | {"sound_definitions": {sound_id: definition}}, ("sound_definitions", sound_id))
        else:
            base = ("sound_definitions",) if wrapped else ()
            self.commit_property(base, definitions | {sound_id: definition}, (*base, sound_id))
        return True

    def choose_category(self, event=None):
        selected = self.kind.selection()
        if selected:
            self.category = selected[0]
            self.refresh_files()

    def index_configurations(self):
        groups = defaultdict(list)
        for record in self.files:
            identity = configuration_group(record)
            if identity is not None:
                groups[identity].append(record)
        for record in self.files:
            item = ("物品", record.identifier)
            if record.kind == "附着物" and item in groups:
                groups[item].append(record)
        self.configurations = {
            identity: tuple(sorted(records, key=lambda record: SOURCE_ORDER.get(record.role, 3)))
            for identity, records in groups.items()
        }

    def records_for(self, record):
        records = self.configurations.get(configuration_group(record), ())
        return records if any((item.path, item.entry) == (record.path, record.entry) for item in records) else (record, *records)

    def configuration_name(self, records):
        record = records[0]
        if record.kind == "自定义命令" and record.path in self.parsed:
            return config_display_name(self.parsed[record.path], record.kind)
        if self.name_record is not None and self.group and record == self.group[0]:
            return self.name_value.get().strip()
        return self.assets.localized_name(records)

    def refresh_current_name(self):
        if not self.group:
            return
        record = self.group[0]
        name = self.configuration_name(self.group)
        label = f"{record.identifier} ({name})" if name and name != record.identifier else record.identifier
        for row, item in self.visible.items():
            if item.path == record.path and item.entry == record.entry:
                self.file_table.set(row, "标识或文件名", label)
                width = max(int(self.file_table.column("标识或文件名", "minwidth")), self.file_font.measure(label) + 12)
                self.file_table.column("标识或文件名", minwidth=width)
                break

    def refresh_files(self):
        sounds = self.category == "声音"
        required = creation_sides(self.category) if self.category != "全部" else None
        self.new_button.configure(text="新增音效…" if sounds else "新建…",
                                  state="normal" if any(required is None or side in required for _, side in self.packs)
                                  else "disabled")
        query = self.search.get().strip().casefold()
        kind = self.category
        self.file_table.delete(*self.file_table.get_children())
        self.visible.clear()
        name_width = 50
        for record in self.files:
            if kind != "全部" and record.kind != kind:
                continue
            records = self.records_for(record)
            if record != records[0]:
                continue
            name = self.configuration_name(records)
            if query not in name.casefold() and not any(
                    query in f"{item.identifier} {item.relative} {item.pack.name}".casefold() for item in records):
                continue
            label = record.identifier
            if name and name != label:
                label = f"{label} ({name})"
                name_width = max(name_width, self.file_font.measure(label) + 12)
            source = f"{len(records)} 份文件" if record.kind == "书本" and len(records) > 1 else " / ".join(
                dict.fromkeys(item.role for item in records))
            row = self.file_table.insert("", "end", values=(label, source),
                                         tags=("error",) if any(item.error for item in records) else ())
            self.visible[row] = record
            active = self.group[0] if self.name_record is not None and self.record == self.name_record else self.record
            if active is not None and any((item.path, item.entry) == (active.path, active.entry) for item in records):
                self.file_table.selection_set(row)
        self.file_table.column("标识或文件名", minwidth=name_width)
        self.file_table.xview_moveto(0)

    def open_selected(self, event=None):
        rows = self.file_table.selection()
        if rows and rows[0] in self.visible and not self.open_record(self.visible[rows[0]]):
            self.file_table.selection_set([
                row for row, record in self.visible.items() if any(
                    self.record is not None and (item.path, item.entry) == (self.record.path, self.record.entry)
                    for item in self.records_for(record))
            ])

    def file_context_menu(self, event):
        row = self.file_table.identify_row(event.y)
        selected = self.visible.get(row)
        if selected is None:
            return
        if not self.open_record(selected):
            return "break"
        if self.name_record is not None and self.record == self.name_record:
            self.activate_source(selected)
            self.read_editor(())
        self.file_table.focus(row)
        self.file_table.selection_set(row)
        record = self.record
        if record is None:
            return "break"
        on_disk = record.path.is_file()
        state = "normal" if on_disk and record.path.name.casefold() != "manifest.json" else "disabled"
        menu = PixelMenu(self.winfo_toplevel())
        if record.kind in BODY_KEYS and not record.entry:
            menu.add_command(label="修改格式版本…", command=self.edit_format_version,
                             state="normal" if self.document is not None else "disabled")
        menu.add_command(label="复制当前配置…", command=self.copy_configuration, state=state)
        menu.add_command(label="删除当前配置…", command=self.delete_configuration, state=state)
        menu.add_separator()
        menu.add_command(label="打开所在目录", command=self.open_folder)
        menu.popup(event.x_root, event.y_root)
        return "break"

    def edit_format_version(self):
        from desktop_tools.project_files import edit_config_fields

        self.update_document()
        document = self.document
        previous = document.source
        try:
            data = document.parse()
            if not isinstance(data, dict):
                raise ValueError("请先修正配置的 JSON 根节点")
            current = data.get("format_version", "")
            version = ask_text("修改格式版本", f"{self.record.kind}配置格式版本", parent=self, initialvalue=current)
            if not version:
                return
            edit_config_fields(document, [{"path": ["format_version"], "value": version.strip()}])
        except (ValueError, TypeError, RecursionError) as error:
            document.source = previous
            self.status.set(str(error))
            return
        if previous != document.source:
            document.undo.append(previous)
            del document.undo[:-12]
            document.redo.clear()
            self.load_text(document.source)
            self.read_editor()
            self.status.set("格式版本已修改，保存后写入作品")

    def copy_configuration(self):
        from desktop_tools.project_files import copy_config

        record = self.record
        self.update_document()
        if self.document is not None and self.document.modified:
            self.status.set("请先保存当前配置，再复制该文件")
            return
        filename = None
        if not record.entry:
            filename = ask_text("复制配置", "新文件名（含扩展名）", parent=self,
                                initialvalue=f"{record.path.stem}_copy{record.path.suffix}")
            if not filename:
                return
        identifier = None
        if record.kind in BODY_KEYS or record.kind == "界面":
            prompt = "新界面命名空间" if record.kind == "界面" else "新的命名空间:标识符"
            initial = f"{record.identifier}_copy" if IDENTIFIER.fullmatch(record.identifier) else ""
            identifier = ask_text("复制配置", prompt, parent=self, initialvalue=initial)
            if not identifier:
                return
        revision = sha256(self.document.original).hexdigest() if self.document and self.document.original is not None else None
        try:
            copy_config(self.project, record.path.relative_to(record.root).as_posix(), filename,
                        identifier=identifier, revision=revision, entry=record.entry[0] if record.entry else None)
        except (OSError, ValueError, SyntaxError) as error:
            self.status.set(f"复制失败 · {error}")
            return
        self.start_scan()

    def delete_configuration(self):
        from desktop_tools.project_files import delete_config

        record = self.record
        if not self.can_discard():
            return
        label = f"删除 {record.relative} 中的 {record.entry[0]} 条目？" if record.entry else (
            f"将 {record.pack.name}/{record.relative} 移到 Windows 回收站？")
        if not messagebox.askyesno("删除配置", label, parent=self, default="no"):
            return
        revision = sha256(self.document.original).hexdigest() if self.document and self.document.original is not None else None
        try:
            delete_config(self.project, record.path.relative_to(record.root).as_posix(), revision=revision,
                          entry=record.entry[0] if record.entry else None)
        except (OSError, ValueError) as error:
            self.status.set(f"删除失败 · {error}")
            return
        self.files = tuple(item for item in self.files if item.path != record.path or (record.entry and item.entry != record.entry))
        self.index_configurations()
        sibling = next((item for item in self.group if item in self.files), None)
        self.record = self.document = self.data = None
        self.group = self.source_records = ()
        self.documents.clear()
        self.sections.clear()
        self.load_errors.clear()
        self.clear_tree()
        self.editor.configure(state="normal")
        self.load_text("")
        self.editor.configure(state="disabled")
        self.location.configure(text="从左侧选择配置文件")
        self.update_source_choices()
        self.load_game_name()
        if sibling is not None:
            self.open_record(sibling)
        self.refresh_files()
        self.start_scan()

    def open_source(self, event=None):
        index = self.source_choice.current()
        if index < 0:
            return
        record = self.source_records[index]
        if record in self.group or record == self.name_record:
            self.activate_source(record)
            self.read_editor(())
        elif not self.open_record(record):
            self.update_source_choices()

    def open_record(self, record, force=False, initial=None):
        records = self.records_for(record)
        if not force and records == self.group:
            return True
        if not self.can_discard():
            return False
        documents, errors = {}, {}
        for item in records:
            try:
                documents[item.path] = Document(item, initial if item.path == record.path else None)
            except (OSError, ValueError, SyntaxError) as error:
                errors[item.path] = str(error)
        if not documents:
            self.status.set(errors[record.path])
            return False
        self.group, self.documents, self.load_errors = records, documents, errors
        self.name_target = self.name_record = None
        self.build_sections()
        self.source_positions.clear()
        self.parse_errors.clear()
        self.inspected_sources.clear()
        self.parsed.clear()
        self.clear_tree()
        self.source_records = records
        if not self.sections and record.kind not in (*PAIRED_KINDS, "书本"):
            self.source_records += tuple(item for item in self.files if item.path != record.path
                                         and (item.kind, item.identifier) == (record.kind, record.identifier))
        self.record = self.document = None
        self.status.set("新建文件，保存后写入作品" if initial is not None else "")
        self.activate_source(record)
        self.load_game_name()
        self.read_editor(())
        return True

    def load_game_name(self):
        self.name_record = None
        self.name_panel.pack_forget()
        self.name_target = self.assets.language_target(self.group) if self.group else None
        if self.name_target is None:
            self.set_bound_name("")
            return
        pack, key = self.name_target
        path = pack / "texts" / "zh_CN.lang"
        record = next((item for item in self.files if item.path == path),
                      Configuration(path, pack, self.group[0].root, CHINESE_LANGUAGE, "资源包", path.name))
        try:
            self.documents[path] = Document(record)
        except (OSError, ValueError) as error:
            self.name_target = None
            self.set_bound_name("")
            self.status.set(f"无法读取游戏内名称 · {error}")
            return
        self.name_record = record
        self.source_records += (record,)
        self.name_path.configure(text=f"texts/zh_CN.lang · {key}")
        self.name_panel.pack(fill="x", before=self.property_actions, pady=(0, 8))

    def set_bound_name(self, value):
        if value == self.name_value.get():
            return
        self.syncing_name = True
        try:
            self.name_value.set(value)
        finally:
            self.syncing_name = False

    def name_changed(self, *_):
        if self.syncing_name or self.name_record is None:
            return
        self.update_document()
        document = self.documents[self.name_record.path]
        key = self.name_target[1]
        value = self.name_value.get()
        previous = document.source
        current = self.parsed.get(self.name_record.path, {}).get(key, "")
        try:
            current = document.parse().get(key, "")
            if current == value:
                return
            changed = document.replace((key,), value)
        except ValueError as error:
            self.set_bound_name(current)
            self.status.set(f"无法修改游戏内名称 · {error}")
            return
        document.undo.append(previous)
        del document.undo[:-12]
        document.redo.clear()
        if document is self.document:
            self.load_text(changed, keep_view=True)
        else:
            document.source = changed
        self.read_editor()

    def build_sections(self):
        self.sections = {}
        if len(self.group) > 1:
            labels = [self.section_label(item) for item in self.group]
            counts = Counter(labels)
            for label, item in zip(labels, self.group):
                if counts[label] > 1:
                    label += f" · {item.path.relative_to(item.root).as_posix()}"
                self.sections[label] = item

    def new_book_part(self):
        cover = next((item for item in self.group if item.role == "书本封面"), None)
        if cover is None:
            self.status.set("找不到本书的 book.json")
            return
        folders = tuple(item for item in self.group if item.role == "目录")
        dialog = EditorDialog(self, "新建书本内容")
        body = themed.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)
        themed.Label(body, text="类型").pack(anchor="w")
        kind = dropdown(body, values=("目录", "章节"))
        kind.current(1 if folders else 0)
        kind.pack(fill="x", pady=(4, 8))
        themed.Label(body, text="所属目录").pack(anchor="w")
        parents = ("书本根目录", *(f"{item.identifier} · {item.path.stem}" for item in folders))
        parent = dropdown(body, values=parents)
        preferred = next((i for i, item in enumerate(folders, 1) if item == self.record), 0)
        parent.current(preferred or (1 if folders else 0))
        parent.pack(fill="x", pady=(4, 8))
        themed.Label(body, text="标题").pack(anchor="w")
        title = text_input(body)
        title.pack(fill="x", pady=(4, 8))
        error = themed.Label(body)
        error.pack(fill="x")

        def add():
            label, heading = kind.get(), title.get().strip()
            index = parent.current()
            if not heading:
                error.configure(text="请输入标题")
                return
            if label == "章节" and index <= 0:
                error.configure(text="请先创建并选择章节所属的目录")
                return
            part = {"title": heading, "editor_identifier": cover.path.parent.name}
            if label == "目录":
                part["content"] = ""
            if index > 0:
                part["parent"] = folders[index - 1].path.stem
            if label == "章节":
                part["pages"] = [{"type": "textPage", "content": ""}]
            folder = "entry" if label == "章节" else "category"
            target = cover.path.parent / folder / f"{uuid4().hex[:12]}.json"
            record = Configuration(target, cover.pack, cover.root, "书本", label, heading)
            try:
                document = Document(record, text_value(part) + "\n")
            except (OSError, ValueError) as failure:
                error.configure(text=str(failure))
                return

            def show_new():
                self.documents[target] = document
                self.group = tuple(sorted((*self.group, record), key=lambda item: SOURCE_ORDER.get(item.role, 3)))
                self.source_records = self.group
                self.build_sections()
                self.activate_source(record)
                section = next(name for name, item in self.sections.items() if item == record)
                self.read_editor((section,))
                self.status.set(f"{label}已加入草稿，保存后写入")

            dialog.dismiss(show_new)

        actions = themed.Frame(body)
        actions.pack(fill="x", pady=(6, 0))
        button(actions, "开始编辑", add, style="Action.TButton").pack(side="right")
        button(actions, "取消", dialog.dismiss).pack(side="right", padx=(0, 6))
        dialog.geometry("460x330")
        title.bind("<Return>", lambda _: add())
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        dialog.show()
        title.focus_set()

    @staticmethod
    def section_label(record):
        if record.kind == "书本" and record.role != "书本封面":
            return f"{record.role} · {record.identifier}"
        if record.kind == "附着物":
            return "附着物属性"
        return {"行为": "行为包", "资源": "资源包"}.get(record.role, record.role)

    def activate_source(self, record):
        if record == self.record:
            return
        self.update_document()
        if self.document is not None:
            self.source_positions[self.record.path] = (
                self.editor.index("insert"), self.editor.xview()[0], self.editor.yview()[0])
        if self.record is not None and (self.record.path in self.load_errors or self.record.path in self.parse_errors):
            self.status.set("")
        if self.name_record is not None:
            if record == self.name_record:
                self.sections = {}
            elif self.record == self.name_record:
                self.build_sections()
        self.record = record
        self.document = self.documents.get(record.path)
        python = record.kind == PYTHON
        language = record.kind == CHINESE_LANGUAGE
        self.source_heading.configure(text="Python 源码" if python else "语言文件源码" if language else "JSON 源码")
        target = f"  ·  {record.entry[0]}" if record.entry else ""
        self.location.configure(text=f"{record.relative}{target}  ·  {record.pack.name}")
        self.editor.language = "python27" if python else "lang" if language else "json"
        self.editor.configure(state="normal")
        self.load_text(self.document.source if self.document is not None else "")
        self.editor.edit_reset()
        position, horizontal, vertical = self.source_positions.get(record.path, ("1.0", 0.0, 0.0))
        self.editor.mark_set("insert", position)
        self.editor.xview_moveto(horizontal)
        self.editor.yview_moveto(vertical)
        if self.document is None:
            self.editor.configure(state="disabled")
        self.save_button.configure(state="normal")
        self.update_source_choices()
        self.show_source_error()

    def update_source_choices(self):
        labels = {item.path: name for name, item in self.sections.items()}
        values = []
        for item in self.source_records:
            prefix = CHINESE_LANGUAGE if item == self.name_record else labels.get(item.path, item.role)
            document = self.documents.get(item.path)
            dirty = " *" if document is not None and document.modified else ""
            name = prefix if len(self.group) > 1 else f"{prefix} · {item.relative}"
            values.append(name + dirty)
        self.source_choice.configure(values=values, state="readonly" if len(values) > 1 else "disabled")
        paths = tuple(f"{item.relative} · {item.pack.name}" for item in self.group)
        self.companions.configure(values=("配套文件", *paths), state="readonly" if paths else "disabled")
        self.companions.current(0)
        current = next((index for index, item in enumerate(self.source_records) if item == self.record), None)
        if current is not None:
            self.source_choice.current(current)

    def resource_packs(self):
        return tuple(pack for pack, side in self.packs if side == "resource_packs")

    def open_model_tools(self):
        entity = next((item for item in self.group if item.kind == "实体" and item.role == "资源"), None)
        packs = self.resource_packs()
        menu = PixelMenu(self.tools_button)
        menu.add_command("预览实体模型…", lambda: self.preview_entity_model(entity),
                         state="normal" if entity else "disabled")
        menu.add_command("网易方块转换…", lambda: self.open_block_conversion(packs),
                         state="normal" if packs else "disabled")
        menu.popup(self.tools_button.winfo_rootx(), self.tools_button.winfo_rooty() + self.tools_button.winfo_height())

    def preview_entity_model(self, record):
        from .model_dialogs import EntityModelPreview

        self.read_editor()
        data = self.parsed.get(record.path) or {}
        body = data.get("minecraft:client_entity") or {}
        description = body.get("description") or {}
        if not description:
            self.status.set("找不到可预览的实体客户端配置")
            return
        EntityModelPreview(self, record, deepcopy(description), self.resource_packs())

    def open_block_conversion(self, packs):
        from .model_dialogs import NeteaseBlockConversion

        NeteaseBlockConversion(self, packs)

    def open_companion(self, _event):
        index = self.companions.current() - 1
        if 0 <= index < len(self.group):
            self.activate_source(self.group[index])
        self.companions.current(0)

    def open_folder(self):
        try:
            os.startfile(self.record.path.parent if self.record else self.project.folder)
        except OSError as error:
            self.status.set(str(error))

    def reload(self):
        if self.record:
            record = self.group[0] if self.record == self.name_record else self.record
            self.open_record(record, force=True)

    def load_text(self, source, *, keep_view=False):
        if keep_view:
            position = self.editor.index("insert")
            horizontal, vertical = self.editor.xview()[0], self.editor.yview()[0]
        if self.document is not None:
            self.document.source = source
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", source.replace("\r\n", "\n"))
        if keep_view:
            self.editor.mark_set("insert", position)
            self.editor.xview_moveto(horizontal)
            self.editor.yview_moveto(vertical)

    def update_document(self):
        if self.document is None:
            return
        text = self.editor.get("1.0", "end-1c")
        original = self.document.source
        if text != original.replace("\r\n", "\n"):
            self.document.undo.append(original)
            del self.document.undo[:-12]
            self.document.redo.clear()
            self.document.source = text.replace("\n", "\r\n") if "\r\n" in original else text

    def source_modified(self, _position, removed, added):
        if not (removed or added):
            return
        if self.source_job is not None:
            self.after_cancel(self.source_job)
        self.source_job = self.after(SOURCE_EDIT_IDLE_MS, self.sync_source)

    def sync_source(self):
        self.source_job = None
        if self.group:
            self.read_editor()

    def show_source_error(self, reveal=False):
        self.editor.tag_remove("invalid", "1.0", "end")
        if self.record is None:
            return
        error = self.load_errors.get(self.record.path) or self.parse_errors.get(self.record.path)
        if error is not None:
            self.show_error(self.record, error, reveal)
        elif self.document is not None and self.document.record.kind == PYTHON:
            self.status.set("Python 脚本可在源码区编辑")

    def show_error(self, record, error, reveal=False):
        self.status.set(f"{record.role} · {error}")
        if isinstance(error, json.JSONDecodeError):
            self.editor.tag_add("invalid", f"{error.lineno}.0", f"{error.lineno}.end")
            if reveal:
                self.editor.see(f"{error.lineno}.0")

    def read_editor(self, selection=None, *, keep_input=None):
        self.update_document()
        redraw = selection is not None
        for path, document in self.documents.items():
            if document.record.kind == PYTHON or self.inspected_sources.get(path) == document.source:
                continue
            self.inspected_sources[path] = document.source
            redraw = True
            try:
                self.parsed[path] = document.parse()
            except (ValueError, RecursionError) as error:
                self.parsed.pop(path, None)
                self.parse_errors[path] = error
            else:
                if path in self.parse_errors and self.record.path == path:
                    self.status.set("")
                self.parse_errors.pop(path, None)
        if self.name_record is not None:
            language = self.parsed.get(self.name_record.path, {})
            self.set_bound_name(language.get(self.name_target[1], ""))
        if redraw:
            chosen = self.selected_path() if selection is None else selection
            if self.sections:
                self.data = {key: self.data_for(item) for key, item in self.sections.items()
                             if self.has_data(item)}
                has_data = bool(self.data)
            else:
                self.data = self.data_for(self.record)
                has_data = self.has_data(self.record)
            if has_data:
                self.draw_tree(chosen, keep_input=keep_input)
            else:
                self.clear_tree()
                self.show_field()
            for control in self.property_buttons:
                control.configure(state="normal" if has_data else "disabled")
            book = self.record.kind == "书本"
            sound = self.record.kind == "声音"
            language = self.record.kind == CHINESE_LANGUAGE
            if language:
                self.property_buttons[2].configure(state="disabled")
            if book:
                title, handler = "新增目录／章节", self.new_book_part
            elif sound:
                title, handler = "新增音效…", self.new_sound
            elif language:
                title, handler = "新增译文", self.add_property
            elif self.record.kind == MUSIC:
                title, handler = "新增场景", self.add_property
            else:
                title, handler = "添加组件", self.add_component
            self.property_buttons[0].configure(text=title, command=handler)
            self.show_source_error()
            self.refresh_current_name()
        self.update_source_choices()
        if self.name_record is None or self.record == self.name_record:
            return bool(self.parsed)
        return any(path != self.name_record.path for path in self.parsed)

    def has_data(self, record):
        return record.path in self.parsed and (not record.entry or self.data_for(record) is not None)

    def data_for(self, record):
        data = self.parsed.get(record.path)
        if record.entry:
            value = data.get(record.entry[0]) if isinstance(data, dict) else None
            return value if isinstance(value, dict) else None
        return data

    def inspect_target(self, path):
        if self.sections and path:
            return self.sections[path[0]], path[1:]
        return self.record, path

    @staticmethod
    def cell_color(style, value):
        if style == "rgb" and isinstance(value, list) and len(value) == 3:
            if all(type(part) is int and 0 <= part <= 255 for part in value):
                return "#{:02X}{:02X}{:02X}".format(*value)
        if style == "hex" and isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            return value.upper()
        return ""

    def schedule_property_previews(self, _event=None):
        if self.preview_job is None:
            self.preview_job = self.after_idle(self.position_property_previews)

    def open_property_branch(self, event):
        """加载实际展开的节点，再更新行上的编辑控件。"""
        self.expand(event.row)
        self.schedule_property_previews()

    def position_property_previews(self):
        self.preview_job = None
        self.position_inline_editor()
        for row, (control, desired_width, align_right) in self.property_previews.items():
            bounds = self.tree.bbox(row, "value")
            if bounds:
                x, y, width, height = bounds
                fitted = min(desired_width, max(8, width - 8))
                left = x + width - fitted - 4 if align_right else x + 5
                control.place(x=left, y=y + 3, width=fitted, height=max(8, height - 6))
            else:
                control.place_forget()

    def pick_tree_color(self, path):
        self.read_editor()
        try:
            value = self.get_value(path)
            record, real_path = self.inspect_target(path)
        except (KeyError, IndexError, TypeError):
            return
        style = color_style(record.kind, real_path)
        current = self.cell_color(style, value)
        if not current:
            return
        _, choice = colorchooser.askcolor(color=current, parent=self)
        if not choice or choice.upper() == current:
            return
        changed = [int(choice[i:i + 2], 16) for i in (1, 3, 5)] if style == "rgb" else choice
        self.commit_property(path, changed, path)

    def clear_tree(self, *, keep_inline=False):
        if not keep_inline:
            self.close_inline_editor()
        for control, _, _ in self.property_previews.values():
            control.destroy()
        self.property_previews.clear()
        self.tree.delete(*self.tree.get_children())
        self.paths.clear()
        self.reverse_paths.clear()

    def draw_tree(self, selection, *, keep_input=None):
        opened = [path for row, path in self.paths.items() if self.tree.item(row, "open")]
        position = self.tree.yview()[0] if keep_input and self.paths else None
        keep_inline = keep_input == "inline" and self.inline_editor is not None
        self.clear_tree(keep_inline=keep_inline)
        root = self.insert_node("", (), self.data)
        self.expand(root)
        self.tree.item(root, open=True)
        if not opened and isinstance(self.data, dict):
            if self.sections:
                for label, data in self.data.items():
                    item = self.sections[label]
                    if item.kind != "书本" or item.role == "书本封面":
                        opened.append((label,))
                    if isinstance(data, dict) and item.kind in PAIRED_KINDS:
                        opened.extend((label, key) for key in data
                                      if key in ("minecraft:entity", "minecraft:client_entity", "minecraft:item"))
            else:
                for key, body in self.data.items():
                    if key.startswith("minecraft:") and isinstance(body, dict):
                        opened.extend(((key,), *((key, child) for child in ("description", "components") if child in body)))
        for path in sorted(opened, key=len):
            try:
                row = self.reveal(path)
            except KeyError:
                continue
            self.tree.item(row, open=True)
            self.expand(row)
        try:
            chosen = self.reveal(selection)
        except KeyError:
            chosen = root
        self.tree.selection_set(chosen)
        self.tree.focus(chosen)
        if position is not None:
            self.tree.yview_moveto(position)
        else:
            self.tree.see(chosen)
        if keep_inline:
            self.inline_editor = chosen, self.inline_editor[1]
            self.schedule_property_previews()
        if keep_input != "field" or self.selected_path() != selection:
            self.show_field()

    def get_value(self, path):
        value = self.data
        for key in path:
            value = value[key]
        return value

    def toggle_tree_boolean(self, path):
        self.read_editor()
        try:
            value = self.get_value(path)
        except (KeyError, IndexError, TypeError):
            return
        if type(value) is bool:
            self.commit_property(path, not value, path)

    def close_inline_editor(self):
        self.inline_flush = None
        if self.inline_editor is not None:
            _, control = self.inline_editor
            self.inline_editor = None
            control.destroy()

    def position_inline_editor(self):
        if self.inline_editor is None:
            return
        row, control = self.inline_editor
        bounds = self.tree.bbox(row, "value")
        if not bounds or row not in self.tree.selection():
            self.close_inline_editor()
            return
        x, y, width, height = bounds
        control.place(x=x + 1, y=y + 1, width=width - 3, height=max(height - 2, 24))
        control.lift()

    def edit_cell(self, event):
        row = self.tree.identify_row(event.y)
        if self.tree.identify_column(event.x) != "#1" or row not in self.paths:
            return
        path = self.paths[row]
        if not path or row in self.property_previews:
            return
        self.read_editor()
        try:
            row = self.reverse_paths[path]
            record, real_path = self.inspect_target(path)
            value = self.get_value(path)
        except (KeyError, IndexError, TypeError):
            return
        choices = enum_choices(record.kind, real_path) if type(value) in (str, int) else {}
        if not choices and isinstance(value, str):
            choices = self.assets.choices(record.kind, real_path, value, scoped=bool(record.entry))
        if not choices and type(value) not in (int, float):
            return
        self.close_inline_editor()
        if choices:
            control, read = choice_input(self.tree, value, choices)
        else:
            control, read = number_input(self.tree, value, numeric_range(record.kind, real_path),
                                         strict=record.kind == "状态效果", decimal=accepts_decimal(record.kind, real_path))
        self.tree.focus(row)
        self.tree.selection_set(row)
        self.inline_editor = row, control
        self.position_inline_editor()
        control.focus_set()

        def apply(_event=None):
            try:
                result = read()
            except (KeyError, ValueError) as error:
                self.status.set(str(error))
            else:
                self.close_inline_editor()
                if result != value:
                    self.commit_property(path, result, path)
            return "break"

        def finish(_event):
            self.change_property_value(path, control, read, "inline")
            self.close_inline_editor()
            return "break"

        control.bind("<Return>", apply if choices else finish)
        control.bind("<Escape>", lambda _: self.close_inline_editor())
        if choices:
            control.bind("<<ComboboxSelected>>", apply, add="+")
            control.event_generate("<Down>")
        else:
            self.inline_flush = bind_value_input(control, lambda: self.change_property_value(path, control, read, "inline"))
            control.selection_range(0, "end")
        return "break"

    def texture_thumbnail(self, path):
        try:
            revision = path.stat().st_mtime_ns
        except OSError:
            return None
        key = path, revision
        if key not in self.texture_thumbnails:
            try:
                with Image.open(path) as image:
                    if image.width * image.height > 4194304:
                        return None
                    thumb = image.convert("RGBA")
                thumb.thumbnail((20, 20), Image.Resampling.NEAREST)
                if len(self.texture_thumbnails) >= 256:
                    self.texture_thumbnails.pop(next(iter(self.texture_thumbnails)))
                self.texture_thumbnails[key] = pil_pixmap(thumb, master=self.tree)
            except (OSError, ValueError, Image.DecompressionBombError):
                return None
        return self.texture_thumbnails[key]

    def select_texture_row(self, row):
        self.tree.selection_set(row)
        self.tree.focus(row)
        self.tree.see(row)
        self.show_field()
        controls = self.value_row.winfo_children()
        if controls:
            controls[0].focus_set()

    def insert_node(self, parent, path, value):
        name = self.describe(path).name if path else self.record.identifier
        record, real_path = self.inspect_target(path)
        color = self.cell_color(color_style(record.kind, real_path), value)
        count = color or (f"{len(value)} 项" if isinstance(value, (dict, list)) else text_value(value))
        section = bool(self.sections and len(path) == 1)
        row = self.tree.insert(parent, "end", text=name, values=(count[:160],),
                               tags=("section",) if section else ())
        texture = self.assets.preview(record, real_path, value)
        thumbnail = self.texture_thumbnail(texture) if texture is not None else None
        if color:
            red, green, blue = (int(color[i:i + 2], 16) for i in (1, 3, 5))
            ink = "#151515" if red * 0.299 + green * 0.587 + blue * 0.114 >= 145 else "#ffffff"
            control = widgets.Button(self.tree, text=color, bg=color, fg=ink, activebackground=color,
                                               activeforeground=ink, relief="flat", cursor="hand2", padx=1, pady=0,
                                command=lambda: self.pick_tree_color(path))
            self.property_previews[row] = control, 80, False
        elif thumbnail is not None:
            display = texture.name
            self.tree.set(row, "value", display)
            control = widgets.Button(self.tree, image=thumbnail, text=display, compound="left", anchor="w",
                                bg=FIELD, fg=INK, activebackground=BG, activeforeground=INK,
                                relief="flat", cursor="hand2", padx=3, pady=0,
                                command=lambda: self.select_texture_row(row))
            control.image = thumbnail
            self.property_previews[row] = control, control.winfo_reqwidth() + 4, False
        elif type(value) is bool and path:
            selected = widgets.BooleanVar(self.tree, value=value)
            control = checkbox(self.tree, "", selected, style="Property.TCheckbutton",
                               command=lambda: self.toggle_tree_boolean(path))
            control.variable = selected
            self.property_previews[row] = control, control.winfo_reqwidth() + 2, False
            self.tree.set(row, "value", "")
        elif path and isinstance(value, list) and can_append_array(record.kind, real_path):
            control = button(self.tree, "＋", lambda: self.add_array(path), style="Icon.TButton", width=3)
            self.property_previews[row] = control, max(28, control.winfo_reqwidth()), True
        if row in self.property_previews:
            self.schedule_property_previews()
        self.paths[row] = path
        self.reverse_paths[path] = row
        if isinstance(value, (dict, list)) and value:
            self.tree.insert(row, "end")
        return row

    def expand(self, row):
        if row not in self.paths:
            return
        children = self.tree.get_children(row)
        if len(children) != 1 or children[0] in self.paths:
            return
        placeholder = children[0]
        path = self.paths[row]
        value = self.get_value(path)
        children = value.items() if isinstance(value, dict) else enumerate(value)
        for key, child in children:
            self.insert_node(row, path + (key,), child)
        self.tree.delete(placeholder)

    def reveal(self, path):
        for depth in range(len(path)):
            row = self.reverse_paths[path[:depth]]
            self.tree.item(row, open=True)
            self.expand(row)
        return self.reverse_paths[path]

    def selected_path(self):
        rows = self.tree.selection()
        return self.paths.get(rows[0], ()) if rows else ()

    def component_context(self, path):
        if len(path) >= 3 and path[1] in ("components", "component_groups"):
            index = 3 if path[1] == "component_groups" else 2
            if len(path) > index:
                return path[index], path[index + 1:]
        return None, ()

    def describe(self, path):
        record, real_path = self.inspect_target(path)
        if not real_path:
            return Component(path[0], None, record.relative)
        key = real_path[-1]
        kind = record.kind
        component, suffix = self.component_context(real_path)
        if component and not suffix:
            schemas = self.catalog.schemas
            schema = schemas.get(component, {}) if kind == "实体" and isinstance(schemas, dict) else {}
            if isinstance(schema, dict) and schema:
                return Component(schema.get("name") or component, None, schema.get("desc") or "")
        if component and suffix and isinstance(key, str):
            options = self.catalog.fields_for(kind, is_legacy(self.parsed[record.path], kind), component, suffix[:-1])
            if key in options:
                return options[key]
        if kind == "书本":
            spec = book_fields(record.role, real_path[:-1]).get(key)
            if spec is not None:
                return Component(*spec)
        display = field_name(kind, real_path)
        if display is None:
            display = f"[{key}]" if isinstance(key, int) else NAMES.get(key, key)
        return Component(display, None, field_hint(kind, real_path))

    def show_field(self, event=None):
        path = self.selected_path() if self.paths else None
        if event is not None and self.field_path == path:
            return
        self.field_path = path
        self.field_flush = None
        for widget in self.value_row.winfo_children():
            widget.destroy()
        self.field_help.configure(text="")
        if path is None:
            return
        value = self.get_value(path)
        record, real_path = self.inspect_target(path)
        name = " / ".join(str(key) for key in real_path) if real_path else record.relative
        if self.sections:
            name = f"{record.role} · {name}"
        hint = self.describe(path).description if real_path else ""
        self.field_help.configure(text=f"{name}\n{hint}" if hint else name)
        style = color_style(record.kind, real_path)
        command_default = record.kind == "自定义命令" and command_arg(real_path) and real_path[-1] == "default"
        choices = enum_choices(record.kind, real_path) if type(value) in (str, int) else {}
        if not choices and isinstance(value, str):
            choices = self.assets.choices(record.kind, real_path, value, scoped=bool(record.entry))
            if record.kind == "书本" and real_path == ("parent",):
                choices = {item.path.stem: item.identifier for item in self.group
                           if item.role == "目录" and item != record}
                if record.role == "目录":
                    choices = {"": "书本根目录", **choices}
        parent = self.value_row
        if record.entry and real_path == ("textures",) and (
                isinstance(value, str) or isinstance(value, dict) and all(isinstance(item, str) for item in value.values())):
            control, read = block_texture_input(parent, value, self.assets.values["方块贴图键"])
        elif (style == "rgb" and isinstance(value, list) and len(value) == 3
                and all(type(part) is int for part in value) or style == "hex" and isinstance(value, str)):
            control, read = color_input(parent, value, style)
        elif command_default and (value is None or isinstance(value, (dict, list))):
            control = SyntaxText(parent, language="json", height=4, width=1, bg=FIELD, fg=INK, insertbackground=INK)
            control.insert("1.0", text_value(value))
            read = lambda: parse_jsonc(control.get("1.0", "end-1c"))[0]
        elif isinstance(value, (dict, list)):
            themed.Label(parent, text=f"{TITLES[type(value)]} · {len(value)} 项").pack(anchor="w")
            return
        elif choices:
            control, read = choice_input(parent, value, choices)
        elif isinstance(value, bool):
            checked = widgets.BooleanVar(parent, value=value)
            control = themed.Checkbutton(parent, text="启用", variable=checked)
            read = checked.get
        elif type(value) in (int, float):
            control, read = number_input(parent, value, numeric_range(record.kind, real_path),
                                         strict=record.kind == "状态效果", decimal=accepts_decimal(record.kind, real_path))
        elif isinstance(value, str):
            multiline = record.kind in ("书本", "自定义命令") and real_path[-1:] in (("content",), ("description",), ("info",), ("lockMsg",))
            control, read = text_input_modes(parent, value, multiline, self.status.set)
        else:
            control = text_input(parent)
            control.insert(0, text_value(value))
            read = lambda: parse_jsonc(control.get())[0]
        control.pack(fill="x", expand=True)
        self.field_flush = bind_value_input(control, lambda: self.change_property_value(path, control, read, "field"))

    def find_field(self):
        self.read_editor()
        query = self.field_search.get().strip().casefold()
        if not self.paths or not query:
            return
        matches, pending = [], [((), self.data)]
        while pending:
            path, value = pending.pop()
            if path:
                search = f"{path[-1]} {self.describe(path).name}"
                if self.record.kind == CHINESE_LANGUAGE and isinstance(value, str):
                    search += " " + value
                if query in search.casefold():
                    matches.append(path)
            if isinstance(value, (dict, list)):
                entries = value.items() if isinstance(value, dict) else enumerate(value)
                pending.extend((path + (key,), child) for key, child in entries)
        if not matches:
            self.status.set("未找到匹配的属性")
            return
        previous = self.selected_path()
        index = (matches.index(previous) + 1) % len(matches) if previous in matches else 0
        row = self.reveal(matches[index])
        self.tree.selection_set(row)
        self.tree.focus(row)
        self.tree.see(row)
        self.status.set(f"搜索结果 {index + 1} / {len(matches)}")

    def change_property_value(self, path, control, read, keep_input):
        self.read_editor(keep_input=keep_input)
        if not control.winfo_exists() or self.selected_path() != path:
            return True
        value = self.get_value(path)
        try:
            changed = read()
        except (KeyError, ValueError, RecursionError) as error:
            self.status.set(f"属性输入尚未生效 · {error}")
            return False
        if changed != value or type(changed) is not type(value):
            return self.commit_property(path, changed, path, keep_input=keep_input)
        return True

    def add_property(self):
        self.read_editor()
        if not self.paths:
            return
        path = self.selected_path()
        if self.sections and not path:
            self.status.set("请先选择行为包或资源包分组")
            return
        if not isinstance(self.get_value(path), dict):
            path = path[:-1]
        current = self.get_value(path)
        if not isinstance(current, dict):
            self.status.set("请选择对象或使用「添加数组项」")
            return
        record, real_path = self.inspect_target(path)
        kind = record.kind
        component, suffix = self.component_context(real_path)
        if kind == "书本":
            options = {key: Component(*spec) for key, spec in book_fields(record.role, real_path).items()}
        elif component:
            options = self.catalog.fields_for(kind, is_legacy(self.parsed[record.path], kind), component, suffix)
        else:
            defaults = {"textures": "", "sound": "stone"} if record.entry and not real_path else field_defaults(kind, real_path)
            options = {key: Component(field_name(kind, (*real_path, key)) or NAMES.get(key, key), value)
                       for key, value in defaults.items()}
        available = {key: value for key, value in options.items() if key not in current}
        if available:
            available["＋ 自定义字段"] = Component("输入字段名和值", None)
            ChoiceDialog(self, "添加属性", available, lambda keys: self.insert_properties(path, keys, available))
        else:
            self.custom_property(path)

    def insert_properties(self, path, keys, options, create=False):
        selected = {key: deepcopy(options[key].default) for key in keys if key != "＋ 自定义字段"}
        if selected:
            if create:
                parent = self.get_value(path[:-1]).copy()
                parent[path[-1]] = selected
                self.commit_property(path[:-1], parent, path + (next(iter(selected)),))
            else:
                values = self.get_value(path).copy()
                values.update({key: value for key, value in selected.items() if key not in values})
                self.commit_property(path, values, path + (next(iter(selected)),))
        if "＋ 自定义字段" in keys:
            self.custom_property(path)

    def custom_property(self, path):
        language = self.record.kind == CHINESE_LANGUAGE
        key = ask_text("新增译文" if language else "添加属性", "语言键" if language else "JSON 字段名", parent=self)
        if key is None or not key.strip():
            return
        key = key.strip()
        target = self.get_value(path).copy()
        if key in target:
            self.status.set(f"字段已存在：{key}")
            return

        def add(value):
            target[key] = value
            self.commit_property(path, target, path + (key,))

        if language:
            value = ask_text("新增译文", "中文译文", parent=self)
            if value is not None:
                add(value)
        else:
            self.ask_value("属性值", add)

    def ask_value(self, title, selected):
        dialog = EditorDialog(self, title)
        body = themed.Frame(dialog, padding=10)
        body.pack(fill="both", expand=True)
        types = dropdown(body, values=tuple(DEFAULTS))
        types.current(0)
        types.pack(fill="x")
        panel, editor = source_area(body, height=5)
        panel.pack(fill="both", expand=True, pady=6)
        editor.insert("1.0", "null")
        hint = themed.Label(body)
        hint.pack(fill="x")

        def update_type(event=None):
            editor.delete("1.0", "end")
            editor.insert("1.0", text_value(DEFAULTS[types.get()]))

        def accept():
            try:
                value, _ = parse_jsonc(editor.get("1.0", "end-1c"))
                if types.get() != "JSON 值" and type(value) is not type(DEFAULTS[types.get()]):
                    raise ValueError("值的类型与所选类型不符")
            except (ValueError, RecursionError) as error:
                hint.configure(text=str(error))
                return
            dialog.dismiss(lambda: selected(value))

        types.bind("<<ComboboxSelected>>", update_type)
        button(body, "添加", accept, style="Action.TButton").pack(side="right")
        button(body, "取消", dialog.dismiss).pack(side="right", padx=6)
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        dialog.geometry("460x245")
        dialog.show()

    def add_array(self, path=None):
        self.read_editor()
        if not self.paths:
            return
        if path is None:
            path = self.selected_path()
            if not isinstance(self.get_value(path), list):
                path = path[:-1]
        try:
            values = self.get_value(path)
        except (KeyError, IndexError, TypeError):
            return
        if not isinstance(values, list):
            self.status.set("请选择数组或数组中的项目")
            return
        record, real_path = self.inspect_target(path)
        if not can_append_array(record.kind, real_path):
            self.status.set("该字段的数组长度固定")
            return

        def append(value):
            self.commit_property(path, [*values, value], (*path, len(values)))

        default = array_default(record.kind, real_path)
        if default is None:
            self.ask_value("添加数组项", append)
        else:
            append(default)

    def add_component(self):
        self.read_editor()
        if not self.paths:
            return
        selected = self.selected_path()
        record, real_selection = self.inspect_target(selected)
        prefix = selected[:1] if self.sections and selected else ()
        if record.kind in PAIRED_KINDS and self.sections and (
                not prefix or record.role != "行为" or record.path not in self.parsed):
            # 组件目录用于行为配置。资源包的属性可在自己的分组中编辑。
            behavior = next(((label, item) for label, item in self.sections.items()
                             if item.role == "行为" and item.path in self.parsed), None)
            if behavior is None:
                self.status.set("当前配置没有可编辑的行为包文件")
                return
            label, record = behavior
            prefix, real_selection = (label,), ()
        data = self.parsed.get(record.path)
        key = next((name for name in ("minecraft:entity", "minecraft:item", "minecraft:block", "minecraft:effect")
                    if isinstance(data, dict) and isinstance(data.get(name), dict)), None)
        if key is None:
            self.status.set("请选择实体行为、物品、方块或状态效果配置")
            return
        kind = record.kind
        if real_selection[:2] == (key, "component_groups") and len(real_selection) >= 3:
            path = prefix + real_selection[:3]
        else:
            path = prefix + (key, "components")
        create = path[-1] not in self.get_value(path[:-1])
        current = {} if create else self.get_value(path)
        if not isinstance(current, dict):
            self.status.set("组件容器应为对象")
            return
        options = {k: v for k, v in self.catalog.components(kind, is_legacy(data, kind)).items() if k not in current}
        if not options:
            self.status.set("现有目录没有可添加项，可用「添加属性」输入自定义组件")
            return
        ChoiceDialog(self, "添加组件", options, lambda keys: self.insert_properties(path, keys, options, create))

    def remove_property(self):
        self.read_editor()
        path = self.selected_path()
        if not path or (self.sections and len(path) == 1):
            return
        target = self.get_value(path[:-1]).copy()
        del target[path[-1]]
        self.commit_property(path[:-1], target, path[:-1])

    def commit_property(self, path, value, selection, *, keep_input=None):
        record, real_path = self.inspect_target(path)
        self.activate_source(record)
        try:
            previous = self.document.source
            changed = self.document.replace((*record.entry, *real_path), value)
            self.document.parse(changed)
        except (KeyError, IndexError, ValueError, RecursionError) as error:
            self.status.set(str(error))
            return False
        self.document.undo.append(previous)
        del self.document.undo[:-12]
        self.document.redo.clear()
        self.load_text(changed, keep_view=keep_input is not None)
        self.read_editor(selection, keep_input=keep_input)
        self.status.set("属性已修改，保存后写入作品")
        return True

    def undo(self, _event=None):
        self.update_document()
        if self.document and self.document.undo:
            self.document.redo.append(self.document.source)
            self.load_text(self.document.undo.pop())
            self.read_editor()
        return "break"

    def redo(self, _event=None):
        self.update_document()
        if self.document and self.document.redo:
            self.document.undo.append(self.document.source)
            self.load_text(self.document.redo.pop())
            self.read_editor()
        return "break"

    def validate_documents(self, documents):
        for document in documents:
            try:
                document.validated_bytes()
            except (ValueError, RecursionError, SyntaxError) as error:
                self.activate_source(document.record)
                self.show_error(document.record, error, reveal=True)
                return False
        return True

    def validate(self):
        if not self.group:
            return False
        self.read_editor()
        if self.load_errors:
            record = next(item for item in self.group if item.path in self.load_errors)
            self.activate_source(record)
            self.show_source_error()
            return False
        if not self.validate_documents(self.documents.values()):
            return False
        self.status.set(f"{len(self.documents)} 份文件通过校验")
        return True

    def save_visible(self, event):
        if self.winfo_ismapped():
            return self.save(event)

    def save(self, _event=None):
        if not self.group:
            return "break"
        for flush in (self.field_flush, self.inline_flush):
            if flush is not None and not flush():
                return "break"
        self.read_editor()
        documents = [document for document in self.documents.values() if document.modified]
        if not documents:
            self.status.set("没有待保存的改动")
            return "break"
        if not self.validate_documents(documents):
            return "break"
        saved = []
        for document in documents:
            try:
                document.save()
            except (OSError, ValueError, SyntaxError) as error:
                count = f"已保存 {len(saved)} 份 · " if saved else ""
                self.status.set(f"{count}{document.record.relative} 保存失败 · {error}")
                break
            saved.append(document.record)
        else:
            self.status.set(f"已保存 {len(saved)} 份文件")
        edited_language = [record for record in saved if record.kind == CHINESE_LANGUAGE
                           and record.path.name.casefold() == "zh_cn.lang"]
        for record in edited_language:
            self.assets.collect_language(record.pack)
        for record in saved:
            if record.kind == "自定义命令":
                self.assets.command_names[record.path] = config_display_name(self.parsed.get(record.path), record.kind)
        paths = {record.path for record in self.files}
        added = [record for record in saved if record.path not in paths]
        if added:
            self.files = tuple(sorted((*self.files, *added), key=lambda item: item.identifier.casefold()))
            self.index_configurations()
            self.category = added[0].kind
            self.kind.selection_set(self.category)
            self.search.set("")
            self.refresh_files()
        if edited_language and not added:
            self.refresh_files()
        self.update_source_choices()
        return "break"

    def can_discard(self):
        self.update_document()
        dirty = any(document.modified for document in self.documents.values())
        return not dirty or messagebox.askyesno("未保存的配置", "放弃当前配置尚未保存的修改？", parent=self)

    def close_editor(self):
        if not self.can_discard():
            return False
        return self.on_close() is not False

    def destroy(self):
        for job in (self.scan_job, self.source_job, self.initial_layout_job, self.preview_job):
            if job is not None:
                self.after_cancel(job)
        window = self.winfo_toplevel()
        for sequence, binding in self.keys.items():
            window.unbind(sequence, binding)
        super().destroy()
