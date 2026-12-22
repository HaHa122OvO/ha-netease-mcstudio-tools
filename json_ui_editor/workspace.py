"作品库内的 JSON UI 可视化工作区。"
from functools import partial
from math import isfinite
import json
import os
from queue import Empty, Queue
import re
from threading import Thread
from time import monotonic
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed

from PIL import Image, ImageGrab, ImageOps
from bedrock_ui.qt_api import pil_pixmap

from bedrock_ui.dialogs import ask_text, colorchooser, filedialog, messagebox
from bedrock_ui.skin import PixelMenu
from bedrock_ui.syntax_text import SOURCE_EDIT_IDLE_MS
from bedrock_ui.theme import BG, CARD, FIELD, FONT, HIGHLIGHT, INK, MUTED
from bedrock_ui.qt_core import G
from bedrock_ui.qt_views import FormScrollArea
from bedrock_ui.widgets import button, checkbox, dropdown, slider, text_input
from mod_editor.documents import JSON_LEX, UI_CONFIG_STEMS, Configuration, Document, linked, parse_jsonc, value_span
from mod_editor.editor import EditorDialog, source_area

from .layout import PREVIEW_BINDINGS, PREVIEW_VARIABLES, effective, layout, vector, visual_value
from .items import item_properties
from .layout_controls import AnchorPicker, LayoutAxis
from .inspector_controls import control_icon, inspector_button, ui_icon
from .model import CONTROLS, UiProject, control_data, obj_at
from .preview import NEAREST, Preview, borders, image_region, legacy_nine_slice, load_image, rgb, texture_metadata

CONTROL_FAMILIES = {
    "面板": {"screen", "panel", "input_panel"},
    "容器": {"stack_panel", "scroll_view", "grid", "factory", "scrollbar_box", "scroll_track", "collection_panel"},
}
CONTROL_GROUPS = ("面板", "控件", "容器")


def control_group(kind):
    return next((label for label, types in CONTROL_FAMILIES.items() if kind in types), "控件")


TEXTURE_LABELS = {
    "texture": "贴图",
    "$default_texture": "普通贴图",
    "$hover_texture": "悬浮贴图",
    "$pressed_texture": "按下贴图",
    "$locked_texture": "禁用贴图",
    "$disabled_texture": "禁用贴图",
    "$checked_texture": "选中贴图",
    "$unchecked_texture": "未选中贴图",
}
PREVIEW_STATES = {"常态": "default", "悬停": "hover", "按下": "pressed", "禁用": "locked"}
FREE_RATIO = "全屏（自由比例）"
CUSTOM_RATIO = "自定义"
DEFAULT_RATIO = "16:9（常用）"
BASE_HEIGHT = 258
ASPECT_RATIOS = {
    DEFAULT_RATIO: (16, 9),
    "16:10（笔记本、平板）": (16, 10),
    "3:2（部分笔记本）": (3, 2),
    "18:9（全面屏手机）": (18, 9),
    "21:9（超宽屏）": (21, 9),
    "4:3（平板、老式显示器）": (4, 3),
}
ANCHOR_FIELDS = {"anchor_from": ("父节点", "#3c704b"), "anchor_to": ("子节点", "#815f37")}
LAYOUT_LENGTHS = ("offset", "size", "min_size", "max_size")
CONTROL_NAME = re.compile(r"[a-zA-Z_][\w.-]*(?:@[a-zA-Z_][\w.-]*)?", re.ASCII)
GROUPS = {
    "尺寸与锚点": {
        "type": ("类型", None), "anchor_from": ("父锚点", "center"), "anchor_to": ("子锚点", "center"),
        "offset": ("位移", [0, 0]), "size": ("尺寸", ["default", "default"]),
        "min_size": ("最小尺寸", ["default", "default"]), "max_size": ("最大尺寸", ["default", "default"]),
    },
    "布局与渲染": {
        "visible": ("显示", True), "enabled": ("启用", True), "layer": ("层级", 0),
        "alpha": ("透明度", 1.0), "propagate_alpha": ("透明度作用于子控件", False),
        "clips_children": ("裁剪子控件", False), "clip_offset": ("裁剪偏移", [0, 0]),
        "color": ("颜色", [1.0, 1.0, 1.0]),
    },
    "变量、绑定与动画": {
        "variables": ("变量条件", []), "bindings": ("数据绑定", []), "anims": ("动画引用", []),
        "button_mappings": ("按键映射", []),
    },
}
IMAGE_FIELDS = {
    "color": GROUPS["布局与渲染"]["color"], "grayscale": ("去色", False),
    "clip_direction": ("裁剪方向", ""), "clip_ratio": ("裁剪比例", 0.0),
    "uv": ("UV 起点", [0, 0]), "uv_size": ("UV 尺寸", [0, 0]),
    "rotate_pivot": ("旋转锚点", [0.5, 0.5]), "rotate_angle": ("旋转角度", 0.0),
    "tiled": ("平铺类型", False), "tiled_scale": ("平铺缩放比例", [1.0, 1.0]),
    "bilinear": ("双线性缩放", False),
}
IMAGE_ADAPTATION = {
    "keep_ratio": ("保持宽高比", True), "fill": ("填充", False),
    "is_new_nine_slice": ("九宫类型", False),
}
LEGACY_SLICE_FIELDS = {
    "nine_slice_left": ("左边距", 0), "nine_slice_top": ("上边距", 0),
    "nine_slice_right": ("右边距", 0), "nine_slice_bottom": ("下边距", 0),
}
IMAGE_ENUMS = {
    "clip_direction": (("", "无"), ("left", "左"), ("right", "右"), ("up", "上"),
                       ("down", "下"), ("center", "中心")),
    "tiled": ((False, "关闭平铺"), (True, "启用平铺"), ("x", "横向平铺"), ("y", "纵向平铺")),
    "is_new_nine_slice": ((False, "原版九宫"), (True, "旧版九宫")),
}
IMAGE_VECTORS = {"uv", "uv_size", "rotate_pivot", "tiled_scale"}
SCREEN_FIELDS = {
    "always_accepts_input": ("始终接受输入", False),
    "render_game_behind": ("创建时运行游戏", True),
    "force_render_below": ("强制渲染下层界面", False),
    "render_only_when_topmost": ("仅在顶层渲染", True),
}
SCREEN_OPTIONAL_FIELDS = {
    "screen_not_flushable": ("禁止刷新画布", False), "absorbs_input": ("吸收输入", True),
    "is_showing_menu": ("作为菜单显示", True), "is_modal": ("模态界面", True),
    "should_steal_mouse": ("隐藏鼠标", False), "low_frequency_rendering": ("低频率渲染", False),
    "screen_draws_last": ("最后渲染画布", False), "vr_mode": ("VR 模式", False),
    "send_telemetry": ("发送遥测", True), "close_on_player_hurt": ("玩家受伤时关闭", False),
    "cache_screen": ("缓存画布控件", False), "load_screen_immediately": ("立即加载画布", False),
    "gamepad_cursor": ("显示手柄光标", False), "gamepad_cursor_deflection_mode": ("手柄光标偏转", False),
    "should_be_skipped_during_automation": ("自动化测试时跳过", False),
    "use_custom_pocket_toast": ("使用自定义触屏提示", False), "vertical_scroll_delta": ("垂直滚动量", 20.0),
}
SCREEN_VARIABLE_LABELS = {
    "$screen_content": "画布内容", "$additional_screen_content": "附加画布内容",
    "$screen_bg_content": "画布背景", "$background_animations": "背景动画", "$screen_animations": "画布动画",
    "$is_full_screen_layout": "全屏布局", "$safezone_screen_matrix": "安全区适配模式",
    "$use_loading_bars": "使用加载条",
}
SCREEN_CONTENT_FIELDS = {"$screen_content", "$additional_screen_content", "$screen_bg_content"}
TYPE_FIELDS = {
    "label": {"text": ("文字", ""), "text_alignment": ("对齐", "center"), "font_scale_factor": ("字号倍率", 1.0),
              "shadow": ("文字阴影", False), "localize": ("读取语言键", False)},
    "stack_panel": {"orientation": ("布局方向", "vertical")},
    "grid": {"grid_dimensions": ("列数和行数", [1, 1]), "grid_item_template": ("元素模板", "")},
    "edit_box": {"placeholder_text": ("占位文字", ""), "max_length": ("最大长度", 64)},
    "custom": {"renderer": ("渲染器", "")},
    "button": {"default_control": ("默认状态", ""), "hover_control": ("悬停状态", ""),
               "pressed_control": ("按下状态", ""), "locked_control": ("锁定状态", "")},
}


def json_text(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=4)


def parse_source(source):
    if len(source.encode("utf-8")) > 4 * 1024 * 1024:
        raise ValueError("文件超过 4 MiB")
    data, _ = parse_jsonc(source)
    if not isinstance(data, dict):
        raise ValueError("界面 JSON 根节点必须是对象")
    return data


def indentation(source, offset):
    line = source.rfind("\n", 0, offset) + 1
    return re.match(r"[ \t]*", source[line:offset]).group()


def relocate_control(raw, source_path, target_path, inherit_children):
    "移动控件源码，保留其余 JSONC 内容。"
    newline = "\r\n" if "\r\n" in raw else "\n"
    data, clean = parse_jsonc(raw)
    index, name = source_path[-2:]
    source_list = source_path[:-2]
    entry = obj_at(data, source_path[:-1])
    remove_item = len(entry) == 1
    edits = []

    if remove_item:
        container = source_list
        start, end = value_span(clean, source_path[:-1])
        previous = index - 1 if index else None
        member = raw[start:end]
    else:
        container = source_path[:-1]
        keys = list(entry)
        position = keys.index(name)
        previous = keys[position - 1] if position else None
        value_start, end = value_span(clean, source_path)
        boundary = value_span(clean, (*container, previous))[1] if previous is not None else value_span(clean, container)[0] + 1
        start = next(token.start() for token in JSON_LEX.finditer(clean, boundary, value_start)
                     if token.group().startswith('"'))
        member = "{" + raw[start:end] + "}"

    edits.append((start, end, ""))
    comma = next((token for token in JSON_LEX.finditer(raw, end) if not token.group().startswith(("//", "/*"))), None)
    if comma and comma.group() == ",":
        edits.append((comma.start(), comma.end(), ""))
    elif previous is not None:
        before = value_span(clean, (*container, previous))[1]
        separator = clean.index(",", before, start)
        edits.append((separator, separator + 1, ""))

    target = obj_at(data, target_path)
    key = "modifications" if inherit_children else "controls"
    children = target.get(key, [])
    if not isinstance(children, list):
        raise ValueError(f"{key} \u5e94\u4e3a\u6570\u7ec4")
    child_path = (key, len(children), "value", 0, name) if inherit_children else (key, len(children), name)
    insert_path = (*target_path, key) if key in target else target_path
    opening, closing = value_span(clean, insert_path)
    closing -= 1
    parent_indent = indentation(raw, closing)
    child_indent = parent_indent + ("\t" if "\t" in parent_indent else "    ")

    old_indent = indentation(raw, start)
    lines = member.splitlines()
    member = lines[0] + "".join(newline + child_indent + line.removeprefix(old_indent) for line in lines[1:])
    if inherit_children:
        member = '{"array_name": "controls", "operation": "insert_back", "value": [' + member + ']}'
    if key not in target:
        member = f'"{key}": [{member}]'

    parent = obj_at(data, insert_path)
    if parent:
        last = next(reversed(parent)) if isinstance(parent, dict) else len(parent) - 1
        last_end = value_span(clean, (*insert_path, last))[1]
        if "," not in (token.group() for token in JSON_LEX.finditer(raw, last_end, closing)):
            edits.append((last_end, last_end, ","))
    line_start = raw.rfind("\n", opening, closing) + 1
    if line_start > opening and not raw[line_start:closing].strip():
        edits.append((line_start, line_start, child_indent + member + newline))
    else:
        edits.append((closing, closing, newline + child_indent + member + newline + parent_indent))

    for first, last, text in sorted(reversed(edits), key=lambda edit: edit[:2], reverse=True):
        raw = raw[:first] + text + raw[last:]

    depth = len(source_list)
    if remove_item and target_path[:depth] == source_list and target_path[depth] > index:
        target_path = (*target_path[:depth], target_path[depth] - 1, *target_path[depth + 1:])
    return raw, (*target_path, *child_path)


class JsonUiEditor(widgets.Frame):
    def __init__(self, parent, project, on_close, sessions, switch=None, structure=None):
        super().__init__(parent, bg=BG)
        self.project, self.on_close, self.sessions = project, on_close, sessions
        self.switch, self.structure = switch, structure
        self.assets = self.document = self.data = self.root_node = self.selected = None
        self.file_rows, self.node_rows = {}, {}
        self.tree_drag = None
        self.drag_target = ""
        self.drag_active = False
        self.results = Queue()
        self.parse_job = self.frame_job = self.animation_start = None
        self.bindings = {}
        self.busy = False
        self.status = widgets.StringVar(self, "正在读取作品资源…")
        self.preset = widgets.StringVar(self, DEFAULT_RATIO)
        self.last_ratio = DEFAULT_RATIO
        self.custom_dimensions = (459, BASE_HEIGHT)
        self.viewport_size_text = widgets.StringVar(self)
        self.preview_state = widgets.StringVar(self, next(iter(PREVIEW_STATES)))
        self.root_var = widgets.StringVar(self)
        self.hidden = widgets.BooleanVar(self)
        self.build()
        self.after(30, self.scan)
        self.after(100, self.poll)

    @staticmethod
    def heading(parent, title):
        widgets.Label(parent, text=title, font=(FONT, 11, "bold"), bg=CARD, fg=INK, anchor="w", padx=7,
                 pady=5).pack(fill="x")

    @staticmethod
    def tree_in(parent, height=4):
        box = widgets.Frame(parent, bg=CARD)
        box.pack(fill="both", expand=True, padx=6, pady=3)
        tree = themed.Treeview(box, show="tree", selectmode="browse", height=height)
        scrollbar = themed.Scrollbar(box, command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        return tree

    def build(self):
        toolbar = widgets.Frame(self, bg=CARD, padx=8, pady=6)
        toolbar.pack(fill="x")
        button(toolbar, "‹ 作品库", self.close_editor).pack(side="left", padx=(0, 12))
        if self.switch:
            button(toolbar, "模组配置", self.switch, style="Category.TButton").pack(side="left", padx=2)
            button(toolbar, "JSON UI", lambda: None, style="CategorySelected.TButton").pack(side="left", padx=2)
        if self.structure:
            button(toolbar, "结构预览", self.structure, style="Category.TButton").pack(side="left", padx=(2, 8))
        widgets.Label(toolbar, text=self.project.name, bg=CARD, fg=INK, font=(FONT, 10),
                 width=1, anchor="w").pack(side="left", fill="x", expand=True)
        for label, action in reversed((
            ("撤销", self.undo), ("重做", self.redo), ("预览绑定", self.edit_bindings), ("播放动画", self.play),
            ("游戏内 UI 调试…", self.inspect_runtime_ui), ("取测试画面", self.capture),
            ("保存并重载游戏", self.save_reload), ("保存", self.save),
        )):
            button(toolbar, label, action).pack(side="right", padx=2)
        work = widgets.PanedWindow(self, bg=BG, sashwidth=7, bd=0)
        work.pack(fill="both", expand=True, padx=6, pady=6)
        left = widgets.PanedWindow(work, orient="vertical", bg=BG, sashwidth=6, bd=0)
        center = widgets.PanedWindow(work, orient="vertical", bg=BG, sashwidth=6, bd=0)
        right = widgets.Frame(work, bg=CARD)
        work.add(left, width=320, minsize=185, stretch="never")
        work.add(center, width=540, minsize=270, stretch="always")
        work.add(right, width=420, minsize=300, stretch="never")
        work.after_idle(self.set_initial_work_sizes, work)

        hierarchy = widgets.Frame(left, bg=CARD)
        left.add(hierarchy, height=340, minsize=130)
        self.heading(hierarchy, "控件结构")
        self.root_picker = dropdown(hierarchy, textvariable=self.root_var)
        self.root_picker.pack(fill="x", padx=6, pady=3)
        self.root_picker.bind("<<ComboboxSelected>>", lambda _: self.rebuild())
        self.tree = self.tree_in(hierarchy)
        self.tree.bind("<<TreeviewSelect>>", self.choose_tree)
        self.tree.bind("<Button-3>", self.control_context_menu)
        self.tree.bind("<ButtonPress-1>", self.start_tree_drag)
        self.tree.bind("<B1-Motion>", self.update_tree_drag)
        self.tree.bind("<ButtonRelease-1>", self.finish_tree_drag)
        self.tree.bind("<Escape>", self.cancel_tree_drag)
        self.tree.tag_configure("drop_target", background=HIGHLIGHT, foreground="#172113")
        actions = widgets.Frame(hierarchy, bg=CARD)
        actions.pack(fill="x", padx=5, pady=3)
        for label, callback in (("名称／继承", self.rename), ("复制", self.duplicate), ("删除", self.remove)):
            button(actions, label, callback, style="Icon.TButton").pack(side="left", expand=True, fill="x", padx=1)

        catalog = widgets.Frame(left, bg=CARD)
        left.add(catalog, height=230, minsize=100)
        self.heading(catalog, "控件库")
        tabs = themed.Notebook(catalog)
        tabs.pack(fill="both", expand=True)
        self.library = {}
        self.custom_rows = {}
        for kind, label in (("native", "原生"), ("custom", "项目控件")):
            page = widgets.Frame(tabs, bg=CARD)
            tabs.add(page, text=label)
            tree = self.tree_in(page)
            self.library[kind] = tree
            if kind == "custom":
                tree.bind("<ButtonRelease-1>", self.choose_project_control)
                tree.bind("<Return>", self.choose_project_control)
                tree.bind("<Button-3>", self.project_control_menu)
            else:
                tree.bind("<Double-1>", lambda _: self.add_control("native"))
            button(page, "添加选中控件", partial(self.add_control, kind)).pack(fill="x", padx=6, pady=2)
        native = self.library["native"]
        self.library_groups(native)
        for key, label in CONTROLS.items():
            native.insert("category:" + control_group(key), "end", iid=key, text=label, image=control_icon(key))

        view = widgets.Frame(center, bg=CARD)
        center.add(view, height=400, minsize=150, stretch="always")
        tools = widgets.Frame(view, bg=CARD)
        tools.pack(fill="x", padx=5, pady=4)
        device = dropdown(tools, textvariable=self.preset, values=(FREE_RATIO, CUSTOM_RATIO, *ASPECT_RATIOS), width=18)
        device.pack(side="left")
        device.bind("<<ComboboxSelected>>", self.choose_ratio)
        states = dropdown(tools, textvariable=self.preview_state, values=tuple(PREVIEW_STATES), width=7)
        states.pack(side="left", padx=4)
        states.bind("<<ComboboxSelected>>", lambda _: self.draw_preview())
        checkbox(tools, "显示隐藏控件", self.hidden, command=self.draw_preview).pack(side="left", padx=3)
        button(tools, "重置视图", self.reset_view).pack(side="right")
        self.preview = Preview(view, self.choose_canvas, self.move_control)
        self.preview.pack(fill="both", expand=True)
        self.preview.bind("<Configure>", self.resize_free_preview, add="+")
        widgets.Label(view, textvariable=self.viewport_size_text, bg=CARD, fg=MUTED, font=(FONT, 9),
                 anchor="e", padx=6).pack(fill="x")

        notebook = themed.Notebook(center)
        center.add(notebook, height=320, minsize=155, stretch="never")
        files = widgets.Frame(notebook, bg=CARD)
        notebook.add(files, text="界面文件")
        file_tools = widgets.Frame(files, bg=CARD)
        file_tools.pack(fill="x", padx=5, pady=3)
        self.file_filter = widgets.StringVar(self)
        text_input(file_tools, search=True, textvariable=self.file_filter).pack(side="left", fill="x", expand=True)
        self.file_filter.trace_add("write", lambda *_: self.draw_files())
        for label, action in (("新建", self.new_file), ("注册界面", self.register_file), ("扫描", self.scan)):
            button(file_tools, label, action).pack(side="left", padx=2)
        self.file_tree = self.tree_in(files, height=8)
        self.file_tree.bind("<Double-1>", self.choose_file)
        self.file_tree.bind("<Return>", self.choose_file)
        source, self.code = source_area(notebook, 11)
        notebook.add(source, text="JSON 源码")
        self.code.document().contentsChange.connect(self.source_changed)
        self.code.bind("<Control-s>", lambda _: (self.save(), "break")[1])

        self.heading(right, "属性检查器")
        self.description = widgets.Label(right, bg=CARD, fg=MUTED, font=(FONT, 10), anchor="w", padx=6)
        self.description.pack(fill="x")
        self.property_filter = widgets.StringVar(self)
        text_input(right, search=True, textvariable=self.property_filter).pack(fill="x", padx=7, pady=4)
        self.property_filter.trace_add("write", lambda *_: self.draw_properties())
        self.inspector = FormScrollArea(right, bg=CARD)
        scrollbar = themed.Scrollbar(right, command=self.inspector.yview)
        self.inspector.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.inspector.pack(side="left", fill="both", expand=True)
        self.fields = widgets.Frame(self.inspector, bg=CARD)
        self.fields.columnconfigure(1, weight=1)
        self.inspector.set_form(self.fields)
        self.inspector.bind("<MouseWheel>", self.scroll_properties)
        self.fields.bind("<MouseWheel>", self.scroll_properties)
        widgets.Label(self, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 10), anchor="w", padx=9).pack(fill="x")
        self.bind("<Destroy>", self.cleanup, add="+")

    @staticmethod
    def set_initial_work_sizes(work):
        """布局后按可用宽度分配三栏，分隔线仍可拖动。"""
        width = work.contentsRect().width() - 2 * work.handleWidth()
        left = max(280, round(width * .22))
        right = max(390, round(width * .24))
        work.setSizes((left, max(270, width - left - right), right))

    @staticmethod
    def library_groups(tree):
        for label in CONTROL_GROUPS:
            tree.insert("", "end", iid="category:" + label, text=label, open=True)

    def inherited_kind(self, namespace, key, body):
        seen = set()
        while id(body) not in seen:
            seen.add(id(body))
            kind = body.get("type")
            if isinstance(kind, str) and kind:
                return kind
            if "@" not in key or not (parent := self.assets.lookup(key.split("@", 1)[1], namespace)):
                return "image" if "texture" in body else ("label" if "text" in body else "panel")
            namespace, key, body = parent
        return "panel"

    def cleanup(self, event):
        if event.widget is self:
            for job in (self.parse_job, self.frame_job):
                if job is not None:
                    self.after_cancel(job)

    def background(self, status, action, task):
        if self.busy:
            return
        self.busy = True
        self.status.set(status)

        def run():
            try:
                self.results.put((action, task()))
            except (OSError, ValueError, RuntimeError, TypeError) as error:
                self.results.put(("status", str(error)))

        Thread(target=run, daemon=True).start()

    def scan(self):
        if self.can_discard():
            self.background("正在索引界面文件和资源包…", "scan", partial(UiProject, self.project.folder))

    def poll(self):
        try:
            action, result = self.results.get_nowait()
        except Empty:
            pass
        else:
            self.busy = False
            if action == "scan":
                previous = self.document.record.path if self.document else None
                self.assets = result
                self.draw_files()
                candidates = result.records
                path = previous if previous in candidates else next(iter(candidates), None)
                if path is not None:
                    self.open_file(path, discard=True)
                else:
                    self.status.set("没有界面文件。可在「界面文件」新建。")
            elif action == "capture":
                self.preview.background_image = result
                self.preview.paint()
                self.status.set("已获取测试画面")
            else:
                self.status.set(result)
        self.after(100, self.poll)

    def draw_files(self):
        if self.assets is None:
            return
        self.file_tree.delete(*self.file_tree.get_children())
        self.file_rows.clear()
        sections = {}
        term = self.file_filter.get().strip().lower()
        for path, record in self.assets.records.items():
            if term and term not in f"{record.pack.name}/{record.relative}".lower():
                continue
            if record.pack not in sections:
                sections[record.pack] = self.file_tree.insert("", "end", text=record.pack.name, open=True)
            suffix = "  ·  未注册" if record.kind == "界面" and path not in self.assets.registered else ""
            row = self.file_tree.insert(sections[record.pack], "end", text=record.relative + suffix)
            self.file_rows[row] = path
            if self.document and self.document.record.path == path:
                self.file_tree.selection_set(row)

    def choose_file(self, _event):
        if path := self.file_rows.get(self.file_tree.focus()):
            self.open_file(path)

    def open_file(self, path, discard=False, *, selected_path=None):
        previous = self.document
        if previous is not None and previous.record.path == path and not discard:
            return self.refresh(selected_path) if selected_path else True
        if path not in self.assets.records or (not discard and not self.can_discard()):
            return False
        try:
            document = Document(self.assets.records[path])
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return False
        if not discard and previous is not None and previous.record.path != path and self.dirty():
            previous_path = previous.record.path
            if previous.original is None:
                self.assets.files.pop(previous_path, None)
            else:
                try:
                    self.assets.files[previous_path] = parse_source(previous.original.decode(previous.encoding))
                except (ValueError, RecursionError):
                    self.assets.files.pop(previous_path, None)
        self.document = document
        return self.load_document(selected_path)

    def load_document(self, selected_path=None):
        self.root_var.set("")
        self.data = self.selected = self.root_node = None
        self.code.delete("1.0", "end")
        self.code.insert("1.0", self.document.source)
        self.code.edit_reset()
        self.code.edit_modified(False)
        self.code.highlight_source()
        self.draw_files()
        return self.refresh(selected_path)

    def editor_source(self):
        return self.code.get("1.0", "end-1c")

    def original_source(self):
        if self.document is None or self.document.original is None:
            return None
        return self.document.original.decode(self.document.encoding)

    def dirty(self):
        original = self.original_source()
        return self.document is not None and (original is None or
                self.editor_source() != original.replace("\r\n", "\n").replace("\r", "\n"))

    def can_discard(self):
        return not self.dirty() or messagebox.askyesno("放弃界面修改", "当前界面有未保存的修改，确定放弃？", parent=self)

    def close_editor(self):
        if not self.can_discard():
            return False
        return self.on_close() is not False

    def source_changed(self, _position, removed, added):
        if not (removed or added):
            return
        if self.document is not None:
            if self.parse_job is not None:
                self.after_cancel(self.parse_job)
            self.parse_job = self.after(SOURCE_EDIT_IDLE_MS, self.refresh)

    def refresh(self, selected_path=None, *, keep_inspector=False):
        if self.parse_job is not None:
            self.after_cancel(self.parse_job)
            self.parse_job = None
        try:
            raw = self.editor_source()
            data = parse_source(raw)
        except (ValueError, RecursionError) as error:
            if self.data is None:
                self.root_picker.configure(values=())
                self.rebuild()
            self.status.set(f"JSON 错误 · {error}")
            return False
        self.data = data
        self.document.source = raw
        path = self.document.record.path
        self.assets.use_data(path, data)
        roots = list(self.assets.definitions(data)) if self.document.record.kind == "界面" else []
        self.root_picker.configure(values=roots)
        if selected_path and selected_path[0] in roots:
            self.root_var.set(selected_path[0])
        if self.root_var.get() not in roots:
            self.root_var.set(next((key for key in roots if key.split("@", 1)[0] == "main_panel"), roots[0] if roots else ""))
        self.rebuild(selected_path, keep_inspector=keep_inspector)
        warnings = f" · {self.assets.warnings[0]}" if self.assets.warnings else ""
        self.status.set(f"{self.document.record.relative} · {'未保存' if self.dirty() else '已载入'}{warnings}")
        return True


    def rebuild(self, selected_path=None, *, keep_inspector=False):
        self.cancel_tree_drag()
        opened = {node.path for row, node in self.node_rows.items() if node.path and self.tree.item(row, "open")}
        if selected_path is None and self.selected:
            selected_path = self.selected.path
        self.tree.delete(*self.tree.get_children())
        self.node_rows.clear()
        self.selected = None
        key = self.root_var.get()
        self.root_node = self.assets.resolve(self.document.record.path, key) if key and self.data is not None else None
        if self.root_node:
            def insert(parent, node):
                label = f"{node.name}  ·  {CONTROLS.get(node.kind, node.kind)}"
                row = self.tree.insert(parent, "end", text=label, image=control_icon(node.kind),
                                       open=not parent or node.path in opened)
                self.node_rows[row] = node
                if node.path is not None and node.path == selected_path:
                    self.selected = node
                    self.tree.selection_set(row)
                    self.tree.see(row)
                for child in node.children:
                    insert(row, child)

            insert("", self.root_node)
            if self.selected is None:
                self.selected = self.root_node
                self.tree.selection_set(self.tree.get_children()[0])
        self.draw_project_library()
        if not keep_inspector or not self.selected or self.selected.path != selected_path:
            self.draw_properties()
        self.draw_preview()

    def draw_project_library(self):
        library = self.library["custom"]
        selected = self.custom_rows.get(library.focus())
        expanded = {label for label in CONTROL_GROUPS
                    if library.exists("category:" + label) and library.item("category:" + label, "open")}
        populated = bool(library.get_children())
        library.delete(*library.get_children())
        self.custom_rows.clear()
        self.library_groups(library)
        if populated:
            for label in CONTROL_GROUPS:
                library.item("category:" + label, open=label in expanded)
        project_files = set(self.assets.records)
        if self.document is not None and self.document.record.kind == "界面":
            project_files.add(self.document.record.path)
        entries = []
        for path in sorted(project_files):
            data = self.assets.files.get(path)
            if data is None:
                continue
            namespace = self.assets.namespace(path, data)
            for key, body in self.assets.definitions(data).items():
                name = f"{namespace}.{key.split('@', 1)[0]}"
                kind = self.inherited_kind(namespace, key, body)
                entries.append((name, path, key, kind))
        counts = {}
        for name, *_ in entries:
            counts[name] = counts.get(name, 0) + 1
        for name, path, key, kind in sorted(entries):
            group = "category:" + control_group(kind)
            label = name if counts[name] == 1 else f"{name} · {path.name}"
            row = library.insert(group, "end", text=label, image=control_icon(kind))
            self.custom_rows[row] = path, key, name
            if selected == self.custom_rows[row]:
                library.selection_set(row)
                library.focus(row)

    def open_project_control(self, entry):
        path, key, _ = entry
        return (self.open_file(path, selected_path=(key,))
                and self.selected is not None and self.selected.path == (key,))

    def choose_project_control(self, event):
        tree = self.library["custom"]
        if event.type == widgets.EventType.KeyPress:
            row = tree.focus()
        else:
            row = tree.identify_row(event.y)
            if row != tree.focus():
                return
        if entry := self.custom_rows.get(row):
            self.open_project_control(entry)
            return "break"

    def project_control_menu(self, event):
        tree = self.library["custom"]
        row = tree.identify_row(event.y)
        entry = self.custom_rows.get(row)
        if entry is None:
            return
        tree.focus(row)
        tree.selection_set(row)

        def edit(action):
            if self.open_project_control(entry):
                action()

        menu = PixelMenu(self.winfo_toplevel())
        for label, action in (("重命名…", self.rename), ("删除", self.remove), ("复制…", self.duplicate)):
            menu.add_command(label=label, command=partial(edit, action))
        menu.popup(event.x_root, event.y_root)
        return "break"

    def choose_tree(self, _event):
        rows = self.tree.selection()
        node = self.node_rows.get(rows[0]) if rows else None
        if node is not None and node is not self.selected:
            self.selected = node
            self.inspector.yview_moveto(0)
            self.draw_properties()
            self.draw_preview()

    def start_tree_drag(self, event):
        self.cancel_tree_drag()
        node = self.node_rows.get(self.tree.identify_row(event.y))
        if node and node.path and len(node.path) > 1 and "indicator" not in self.tree.identify_element(event.x, event.y):
            self.tree_drag = node.path, event.x, event.y

    def valid_drop_parent(self, path, parent):
        if not parent or not parent.path or parent.path[:len(path)] == path:
            return False
        original_parent = path[:-5] if path[-3] == "value" else path[:-3]
        return parent.path != original_parent

    def update_tree_drag(self, event):
        if self.tree_drag is None:
            return
        path, x, y = self.tree_drag
        if not self.drag_active and max(abs(x - event.x), abs(y - event.y)) < 5:
            return
        self.drag_active = True
        self.tree.configure(cursor="fleur")
        height = self.tree.winfo_height()
        if 0 <= event.x < self.tree.winfo_width() and (event.y < 0 or event.y >= height):
            self.tree.yview_scroll(-1 if event.y < 0 else 1, "units")
        row = self.tree.identify_row(event.y) if 0 <= event.x < self.tree.winfo_width() and 0 <= event.y < height else ""
        parent = self.node_rows.get(row)
        self.highlight_drop(row if self.valid_drop_parent(path, parent) else "")
        return "break"

    def highlight_drop(self, row):
        if row == self.drag_target:
            return
        if self.drag_target:
            self.tree.item(self.drag_target, tags=())
        self.drag_target = row
        if row:
            self.tree.item(row, tags=("drop_target",))

    def cancel_tree_drag(self, _event=None):
        self.highlight_drop("")
        if self.drag_active:
            self.tree.configure(cursor="")
        self.tree_drag = None
        self.drag_active = False

    def finish_tree_drag(self, event):
        if self.tree_drag is None or not self.drag_active:
            self.cancel_tree_drag()
            return
        path = self.tree_drag[0]
        row = self.tree.identify_row(event.y) if (0 <= event.x < self.tree.winfo_width()
                                                  and 0 <= event.y < self.tree.winfo_height()) else ""
        parent = self.node_rows.get(row)
        self.cancel_tree_drag()
        if self.valid_drop_parent(path, parent):
            self.move_tree_control(path, parent)
        elif row:
            self.status.set("\u8bf7\u9009\u62e9\u5176\u4ed6\u53ef\u7f16\u8f91\u7684\u7236\u63a7\u4ef6")
        return "break"

    def move_tree_control(self, path, parent):
        raw = self.editor_source()
        if raw != self.document.source:
            if self.refresh():
                self.status.set("\u63a7\u4ef6\u7ed3\u6784\u5df2\u66f4\u65b0\uff0c\u8bf7\u91cd\u65b0\u62d6\u52a8")
            return
        name = path[-1].split("@", 1)[0]
        if any(child.key.split("@", 1)[0] == name or child.name == name for child in parent.children):
            self.status.set("\u76ee\u6807\u5df2\u6709\u540c\u540d\u5b50\u63a7\u4ef6")
            return
        try:
            target = obj_at(self.data, parent.path)
            inherit_children = "controls" not in target and "@" in parent.key
            updated, moved = relocate_control(raw, path, parent.path, inherit_children)
            obj_at(parse_source(updated), moved)
        except (ValueError, KeyError, IndexError, TypeError, RecursionError) as error:
            self.status.set(f"\u79fb\u52a8\u5931\u8d25 \u00b7 {error}")
            return
        self.replace_source(raw, updated)
        self.refresh(moved)

    def control_context_menu(self, event):
        row = self.tree.identify_row(event.y)
        node = self.node_rows.get(row)
        if node is None:
            return
        self.tree.focus(row)
        self.tree.selection_set(row)
        self.choose_tree(None)
        state = "normal" if node.path else "disabled"
        menu = PixelMenu(self.winfo_toplevel())
        menu.add_command(label="复制…", command=self.duplicate, state=state)
        menu.add_command(label="删除", command=self.remove, state=state)
        menu.add_command(label="添加为自定义控件…", command=self.add_to_custom_library,
                         state="normal" if node.path and len(node.path) > 1 else "disabled")
        menu.add_command(label="重命名…", command=self.rename, state=state)
        menu.popup(event.x_root, event.y_root)
        return "break"

    def add_to_custom_library(self):
        node = self.selected
        if node is None or not node.path or len(node.path) <= 1 or not self.refresh(node.path):
            return
        name = self.ask_name("添加为自定义控件", node.key)
        if not name:
            return
        if self.repeated(self.data, name):
            self.status.set("当前命名空间已存在同名项目控件")
            return
        self.change((), lambda body: body.update({name: obj_at(body, node.path)}), node.path)

    def choose_canvas(self, node):
        for row, candidate in self.node_rows.items():
            if candidate is node:
                self.tree.selection_set(row)
                self.tree.see(row)
                self.choose_tree(None)
                break

    def choose_ratio(self, _event=None):
        ratio = self.preset.get()
        if ratio == CUSTOM_RATIO:
            w, h = self.custom_dimensions
            result = ask_text("自定义预览尺寸", "输入逻辑宽高，例如 640 × 360",
                              parent=self, initialvalue=f"{w} × {h}")
            if result is None:
                self.preset.set(self.last_ratio)
                return
            match = re.fullmatch(r"\s*(\d{1,4})\s*[xX×,，]\s*(\d{1,4})\s*", result)
            if match is None or not all(0 < int(side) <= 4000 for side in match.groups()):
                self.preset.set(self.last_ratio)
                messagebox.showerror("尺寸无效", "请输入 1 到 4000 之间的整数宽高，例如 640 × 360。", parent=self)
                return
            self.custom_dimensions = tuple(map(int, match.groups()))
        self.last_ratio = ratio
        self.preview.zoom, self.preview.pan = 1, (0, 0)
        self.draw_preview()

    def preview_dimensions(self):
        ratio = self.preset.get()
        if ratio == CUSTOM_RATIO:
            return self.custom_dimensions
        if ratio == FREE_RATIO:
            available_w = max(1, self.preview.winfo_width() - 28)
            available_h = max(1, self.preview.winfo_height() - 28)
            if min(available_w, available_h) > 1:
                return min(4000, max(1, round(BASE_HEIGHT * available_w / available_h))), BASE_HEIGHT
        w, h = ASPECT_RATIOS.get(ratio, ASPECT_RATIOS[DEFAULT_RATIO])
        units = max(1, round(BASE_HEIGHT / h))
        return w * units, h * units

    def resize_free_preview(self, _event):
        if self.preset.get() == FREE_RATIO and self.preview_dimensions() != self.preview.dimensions:
            self.draw_preview()

    def draw_preview(self):
        dimensions = self.preview_dimensions()
        self.viewport_size_text.set(f"逻辑尺寸 {dimensions[0]} × {dimensions[1]}")
        elapsed = None if self.animation_start is None else monotonic() - self.animation_start
        frames = layout(self.root_node, self.assets, dimensions, self.bindings, elapsed, self.hidden.get(),
                        PREVIEW_STATES[self.preview_state.get()])
        owner = self.document.record.pack if self.document else None
        self.preview.show(frames, self.assets, owner, self.selected, dimensions)

    def reset_view(self):
        self.preview.background_image = None
        self.preview.reset_view()

    def play(self):
        if self.root_node is None:
            return
        if self.animation_start is None:
            self.animation_start = monotonic()
            self.animate()
        else:
            self.animation_start = None
            if self.frame_job is not None:
                self.after_cancel(self.frame_job)
                self.frame_job = None
            self.draw_preview()

    def animate(self):
        self.frame_job = None
        if monotonic() - self.animation_start > 10:
            self.animation_start = None
        self.draw_preview()
        if self.animation_start is not None:
            self.frame_job = self.after(100, self.animate)

    def change(self, path, transform, preferred=None, *, replace=False, keep_inspector=False):
        if self.document is None:
            return False
        try:
            raw = self.editor_source()
            data = parse_source(raw)
            body = obj_at(data, path)
            changed = transform(body)
            self.document.source = raw
            source = self.document.replace(path, changed if replace or changed is not None else body)
        except (ValueError, KeyError, IndexError, TypeError, RecursionError) as error:
            self.status.set(f"修改失败 · {error}")
            return False
        if raw != source:
            self.replace_source(raw, source)
        return self.refresh(preferred, keep_inspector=keep_inspector)

    def replace_source(self, raw, updated):
        prefix = 0
        for old, new in zip(raw, updated):
            if old != new:
                break
            prefix += 1
        tail = 0
        while tail < len(raw) - prefix and tail < len(updated) - prefix and raw[-tail - 1] == updated[-tail - 1]:
            tail += 1

        def index(offset):
            before = raw[:offset]
            column = before.rsplit("\n", 1)[-1]
            return f"{before.count(chr(10)) + 1}.{len(column.encode('utf-16-le')) // 2}"

        self.code.edit_separator()
        separators = self.code.cget("autoseparators")
        self.code.configure(autoseparators=False)
        try:
            self.code.replace(index(prefix), index(len(raw) - tail), updated[prefix:len(updated) - tail])
        finally:
            self.code.configure(autoseparators=separators)
        self.code.edit_separator()
        self.code.edit_modified(False)
        self.code._cancel()
        self.code.highlight_source()

    def set_field(self, path, key, value, *, keep_inspector=False):
        try:
            existing = obj_at(parse_source(self.editor_source()), path)
        except (KeyError, IndexError, ValueError, TypeError, RecursionError) as error:
            self.status.set(f"修改失败 · {error}")
            return False
        if key in existing:
            return self.change((*path, key), lambda _: value, path, replace=True, keep_inspector=keep_inspector)
        return self.change(path, lambda body: body.update({key: value}), path, keep_inspector=keep_inspector)

    @staticmethod
    def shift(value, delta, size):
        if type(value) in (int, float):
            return round(max(1, value + delta) if size else value + delta, 2)
        if isinstance(value, str) and "%" in value:
            match = re.fullmatch(r"(.*?)\s+([+-])\s+(\d+(?:\.\d+)?)px", value)
            if match:
                value, sign, number = match.groups()
                delta += float(number) * (1 if sign == "+" else -1)
            return f"{value} {'+' if delta >= 0 else '-'} {abs(delta):.2f}px"
        return round(delta, 2)

    def move_control(self, path, x, y, resize):
        frame = next((frame for frame in self.preview.frames if frame.node.path == path), None)
        if frame:
            key = "size" if resize else "offset"
            defaults = frame.rect[2:] if resize else (0, 0)
            old = vector(frame.properties.get(key), defaults)
            values = [self.shift(value if value not in ("auto", "default") else default, delta, resize)
                      for value, default, delta in zip(old, defaults, (x, y))]
            self.set_field(path, key, values)

    def scroll_properties(self, event):
        self.inspector.yview_scroll(-int(event.delta / 120), "units")
        return "break"

    def draw_properties(self):
        layout = self.fields.layout()
        layout.setEnabled(False)
        try:
            self.populate_properties()
        finally:
            layout.setEnabled(True)
            layout.invalidate()

    def populate_properties(self):
        """替换全部属性行后再让 Qt 重新布局。"""
        for item in self.fields.winfo_children():
            item.destroy()
        node = self.selected
        self.description.configure(text=f"{node.namespace}.{node.name}  ·  {node.kind}" if node else "请选择控件")
        if node is None:
            return
        term = self.property_filter.get().strip().casefold()
        textures = self.control_textures(node)
        visible_textures = [entry for entry in textures if any(term in str(item).casefold() for item in entry[1:4])]
        row = 0
        if visible_textures and (node.kind != "image" or not node.path):
            row = self.draw_textures(visible_textures, self.property_heading(row, "控件贴图"))
        row = self.draw_item_property(node, row, term)
        if not node.path:
            widgets.Label(self.fields, text="继承来的子控件可在定义它的文件中编辑。", bg=CARD, fg=MUTED, anchor="w",
                     wraplength=240, justify="left").grid(row=row, column=0, columnspan=2, sticky="w", padx=7, pady=5)
            return
        texture_keys = {key for part, key, *_ in textures if part is node}
        display = node.properties
        groups = {**GROUPS, "控件属性": TYPE_FIELDS.get(node.kind, {})}
        if node.kind == "image":
            settings = self.image_adaptation(node)
            groups = {
                "尺寸与锚点": GROUPS["尺寸与锚点"],
                "布局与渲染": {key: pair for key, pair in GROUPS["布局与渲染"].items() if key != "color"},
                "图片": IMAGE_FIELDS, "图片适配": settings,
                "变量、绑定与动画": GROUPS["变量、绑定与动画"],
            }
            # 九宫显示值还包括继承来的模式以及贴图旁的九宫配置。
            display = node.properties | {key: pair[1] for key, pair in settings.items()}
            texture_keys.update(("texture", "nine_slice", "nine_slice_buttom", *LEGACY_SLICE_FIELDS, "nineslice_size"))
            texture_keys.difference_update(settings)
        if node.kind == "screen":
            groups = self.screen_fields(node)
        else:
            names = {key for group in groups.values() for key in group}
            groups["其他属性"] = {key: (key, value) for key, value in node.properties.items() if key not in names}
        for title, fields in groups.items():
            shown = {key: pair for key, pair in fields.items()
                     if key.removesuffix("|default") not in texture_keys
                     and (not term or term in key.casefold() or term in pair[0].casefold())}
            image_textures = visible_textures if title == "图片" else ()
            if not shown and not image_textures:
                continue
            row = self.property_heading(row, title)
            if image_textures:
                row = self.draw_textures(image_textures, row)
            anchors = tuple(key for key in ANCHOR_FIELDS if key in shown) if title == "尺寸与锚点" else ()
            for key, (label, default) in shown.items():
                if key in anchors:
                    if key == anchors[0]:
                        self.anchor_field(row, node, anchors, display)
                        row += 1
                    continue
                self.field(row, node, key, label, display.get(key, node.kind if key == "type" else default))
                row += 1
        actions = widgets.Frame(self.fields, bg=CARD)
        actions.grid(row=row, column=0, columnspan=2, sticky="ew", padx=5, pady=6)
        button(actions, "新增变量", partial(self.add_property, "$")).pack(side="left", padx=2)
        button(actions, "新增属性", self.add_property).pack(side="left", padx=2)

    def property_heading(self, row, label):
        widgets.Label(self.fields, text=label, bg=FIELD, fg=INK, anchor="w", font=(FONT, 10), padx=7, pady=4).grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=(5, 2))
        return row + 1

    def screen_fields(self, node):
        active, defaults = {}, {}
        for key, value in node.properties.items():
            if key.startswith("$"):
                translated = SCREEN_VARIABLE_LABELS.get(key.removesuffix("|default"), key.removeprefix("$"))
                target = defaults if key.endswith("|default") else active
                target[key] = translated.removesuffix("|default"), value
        raw = obj_at(self.data, node.path)
        authored = {key: (key, value) for key, value in raw.items()
                    if not key.startswith("$") and key not in ("type", "controls", *SCREEN_FIELDS, *SCREEN_OPTIONAL_FIELDS)}
        extra = {key: field for key, field in SCREEN_OPTIONAL_FIELDS.items() if key in raw}
        return {"画布": {"__control_name": ("名称", node.name), **SCREEN_FIELDS}, "变量区": active,
                "变量默认值": defaults, "画布其他选项": extra, "其他属性": authored}

    def image_adaptation(self, node):
        values = node.properties
        props, _ = effective(node, PREVIEW_VARIABLES | node.inherited_variables,
                             PREVIEW_BINDINGS | self.bindings, self.assets, None)
        path = self.assets.texture(props.get("texture"), self.document.record.pack)
        meta = {}
        if path:
            metadata = path.with_suffix(".json")
            try:
                if metadata.is_file() and not linked(metadata):
                    meta = texture_metadata(metadata, metadata.stat().st_mtime_ns)
            except OSError:
                pass
        edges = borders(props, meta)
        legacy = legacy_nine_slice(props)
        mode = values.get("is_new_nine_slice", legacy)
        fields = {key: (label, values.get(key, default)) for key, (label, default) in IMAGE_ADAPTATION.items()
                  if key != "is_new_nine_slice"}
        fields["nine_slice_active"] = ("正在使用九宫", "是" if any(edges) else "否")
        fields["is_new_nine_slice"] = (IMAGE_ADAPTATION["is_new_nine_slice"][0], mode)
        if legacy:
            for key, (label, default) in LEGACY_SLICE_FIELDS.items():
                if key == "nine_slice_bottom":
                    default = values.get("nine_slice_buttom", default)
                fields[key] = label, values.get(key, default)
        else:
            size = values.get("nineslice_size", values.get("nine_slice", list(edges)))
            fields["nineslice_size"] = "九宫边距", size
        return fields

    def draw_item_property(self, node, row, term):
        if node.properties.get("renderer") != "inventory_item_renderer" or (term and term not in "物品渲染 道具材质 inventory_item_renderer"):
            return row
        props, _ = effective(node, PREVIEW_VARIABLES | node.inherited_variables,
                             PREVIEW_BINDINGS | self.bindings, self.assets, None)
        key = item_properties(props)
        widgets.Label(self.fields, text="物品渲染", bg=FIELD, fg=INK, anchor="w", font=(FONT, 10), padx=7, pady=4).grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=(5, 2))
        widgets.Label(self.fields, text="道具材质", bg=CARD, fg=INK).grid(row=row + 1, column=0, sticky="w", padx=7)
        text = key[0] if key else "等待物品绑定或 ID 未收录"
        label = widgets.Label(self.fields, text=text, bg=CARD, fg=INK, compound="left", padx=6, pady=4, wraplength=160)
        label.grid(row=row + 1, column=1, sticky="w")
        if key and (art := self.assets.item_art.icon(*key)):
            label.item_image = pil_pixmap(ImageOps.contain(art, (40, 40), NEAREST), master=label)
            label.configure(image=label.item_image)
        return row + 2

    def control_textures(self, node):
        """Show this control's own textures and visual states of interactive controls."""
        bindings = PREVIEW_BINDINGS | self.bindings
        root_vars = PREVIEW_VARIABLES | node.inherited_variables
        props, scope = effective(node, root_vars, bindings, self.assets, None)
        slots = {}
        for key, value in node.properties.items():
            name = key.removesuffix("|default")
            if isinstance(value, str) and (name == "texture" or name.startswith("$") and name.endswith("_texture")):
                slots[name] = props.get(key) if name == "texture" else visual_value(scope.get(name), scope | bindings)
        entries = []
        represented = set()

        def visit(part, title, values, variables):
            if "texture" in part.properties:
                alias = part.properties["texture"]
                seen = set()
                while isinstance(alias, str) and alias.startswith("$") and alias not in slots and alias not in seen:
                    seen.add(alias)
                    alias = variables.get(alias)
                value = values.get("texture")
                slot = alias if isinstance(alias, str) and alias in slots and variables.get(alias) == scope.get(alias) else None
                if part is node:
                    slot = slot or "texture"
                if slot:
                    represented.add(slot)
                label = TEXTURE_LABELS.get(slot, slot) if slot and slot != "texture" else title or "使用贴图"
                owner, key = (node, slot) if slot else (part, "texture")
                if isinstance(value, str):
                    entries.append((owner, key, label, value, values))
            if part is not node or node.kind not in ("button", "toggle", "slider", "edit_box", "dropdown"):
                return
            states = {value for key, value in values.items() if key.endswith("_control") and isinstance(value, str)}
            for child in node.children:
                if child.kind != "image" and child.name not in states:
                    continue
                child_values, child_vars = effective(child, variables, bindings, self.assets, None)
                visit(child, child.name, child_values, child_vars)

        visit(node, "", props, scope)
        for key, value in slots.items():
            if key not in represented and isinstance(value, str):
                entries.append((node, key, TEXTURE_LABELS.get(key, key), value, {}))
        if node.kind == "image" and "texture" not in node.properties:
            entries.insert(0, (node, "texture", "使用贴图", "", props))
        return entries

    def draw_textures(self, textures, start):
        owner = self.document.record.pack
        for row, (part, key, label, value, props) in enumerate(textures, start):
            widgets.Label(self.fields, text=label, bg=CARD, fg=INK, wraplength=92, justify="left", anchor="w").grid(
                row=row, column=0, sticky="nw", padx=(7, 3), pady=5)
            area = widgets.Frame(self.fields, bg=CARD)
            area.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=3)
            thumb, hint = self.texture_thumbnail(value, owner, props)
            visual = widgets.Label(area, bg=FIELD, image=thumb, highlightthickness=1, highlightbackground=MUTED)
            visual.setFixedSize(48, 48)
            visual.setToolTip(hint)
            visual.pack(side="left", padx=(0, 5))
            filename = value.replace("\\", "/").rsplit("/", 1)[-1] or "未指定"
            if part.path:
                action = partial(self.set_field, part.path, key)
                editable = obj_at(self.data, part.path)
                width = 81
                if key in editable:
                    def remove(body, field=key):
                        body.pop(field, None)
                    inspector_button(area, "移除贴图引用", partial(self.change, part.path, remove, part.path),
                                     image=ui_icon("trash")).pack(side="right")
                    width += 28
                inspector_button(area, "选择 PNG 贴图", partial(self.browse_texture, owner, action),
                                 image=ui_icon("folder")).pack(side="right")
                current = editable.get(key, value)
                name = inspector_button(area, hint, partial(self.pick_texture, current, action), text=filename)
                name.pack(side="left", fill="x", expand=True)
                area.setMaximumWidth(width + name.maximumWidth())
            else:
                name = widgets.Label(area, text=filename, bg=CARD, fg=MUTED, wraplength=148, justify="left")
                name.setToolTip(hint)
                name.pack(side="left", fill="x")
        return start + len(textures)

    def texture_thumbnail(self, value, owner, props):
        path = self.assets.texture(value, owner)
        if not path:
            return ui_icon("image"), f"未找到贴图 · {value}" if value else "未指定贴图"
        try:
            image = load_image(path, path.stat().st_mtime_ns)
            if "uv" in props or "uv_size" in props:
                metadata = path.with_suffix(".json")
                meta = texture_metadata(metadata, metadata.stat().st_mtime_ns) if metadata.is_file() and not linked(metadata) else {}
                image = image_region(image, props, meta, (44, 44), 1)
            if image is not None:
                art = ImageOps.contain(image, (44, 44), NEAREST)
                return pil_pixmap(art), value
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
        return ui_icon("image"), f"无法预览 · {value}"

    def pick_texture(self, current, update):
        """通过名称按钮保留贴图列表和手输路径入口。"""
        dialog = EditorDialog(self, "选择贴图")
        body = widgets.Frame(dialog, bg=CARD, padx=10, pady=8)
        body.pack(fill="both", expand=True)
        choices = {path.removeprefix("textures/"): path for path in self.assets.textures}
        picker = dropdown(body, editable=True)
        picker.set(current)
        picker.configure(postcommand=lambda: picker.configure(values=tuple(choices)))
        picker.lineEdit().setPlaceholderText("选择贴图，或输入贴图路径")
        picker.pack(fill="x")

        def apply(_event=None):
            value = picker.get().strip()
            if update(choices.get(value, value)):
                dialog.dismiss()
            return "break"

        footer = widgets.Frame(body, bg=CARD)
        footer.pack(fill="x", pady=(10, 0))
        button(footer, "取消", dialog.dismiss).pack(side="right")
        button(footer, "应用", apply, style="Action.TButton").pack(side="right", padx=6)
        picker.bind("<Return>", apply)
        dialog.geometry("470x151")
        dialog.show()
        picker.focus_set()

    def browse_texture(self, owner, update):
        """默认打开原版贴图目录，选择后更新当前控件。"""
        folder = next((pack / "textures" for pack in self.assets.vanilla if (pack / "textures").is_dir()), owner)
        parent = self.winfo_toplevel()
        path = filedialog.askopenfilename(parent=parent, title="选择 PNG 贴图", initialdir=str(folder),
                                          filetypes=(("PNG 图片", "*.png"),))
        if not path:
            return
        try:
            value = self.assets.choose_png(path, owner)
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            messagebox.showerror("无法使用贴图", str(error), parent=parent)
            return
        update(value)

    def anchor_field(self, row, node, keys, properties):
        widgets.Label(self.fields, text="锚点", bg=CARD, fg=INK, font=(FONT, 10), anchor="w").grid(
            row=row, column=0, sticky="nw", padx=(7, 3), pady=5)
        panel = widgets.Frame(self.fields, bg=CARD)
        panel.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=3)
        raw = obj_at(self.data, node.path)
        for key in keys:
            label, accent = ANCHOR_FIELDS[key]
            group = widgets.Frame(panel, bg=CARD)
            group.pack(side="left", anchor="n", padx=(0, 9))
            AnchorPicker(group, label, properties.get(key, "center"),
                         partial(self.set_field, node.path, key), accent).pack(side="left")
            if key in raw:
                def remove(body, name=key):
                    body.pop(name, None)
                button(group, "−", partial(self.change, node.path, remove, node.path),
                       style="Icon.TButton", width=2).pack(side="left", anchor="n")

    def length_fields(self, parent, node, key, value):
        frame = widgets.Frame(parent, bg=CARD)
        values = list(value)

        def update(axis, revised):
            updated = values.copy()
            updated[axis] = revised
            if self.set_field(node.path, key, updated, keep_inspector=True):
                values[:] = updated
                return True
            return False

        for axis, item in enumerate(values):
            control = LayoutAxis(frame, axis, item, adaptive=key != "offset",
                                 on_change=partial(update, axis), show_error=self.status.set)
            control.pack(fill="x", pady=(0, 4))
            control.bind("<MouseWheel>", self.scroll_properties)
            for widget in control.winfo_children():
                widget.bind("<MouseWheel>", self.scroll_properties, add="+")
        return frame

    def field(self, row, node, key, label, value):
        widgets.Label(self.fields, text=label, bg=CARD, fg=INK, font=(FONT, 10), wraplength=92, justify="left",
                 anchor="w").grid(row=row, column=0, sticky="nw", padx=(7, 3), pady=5)
        box = widgets.Frame(self.fields, bg=CARD)
        box.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=3)
        action = partial(self.set_field, node.path, key)
        swatch = key == "color" and isinstance(value, list) and len(value) in (3, 4)
        reset = None
        if key in obj_at(self.data, node.path) and key not in ("type", "nine_slice_active", "__control_name"):
            def remove(body):
                body.pop(key, None)
            reset = partial(self.change, node.path, remove, node.path)
            if not swatch:
                button(box, "−", reset, width=2).pack(side="right")
        choices = IMAGE_ENUMS.get(key) if node.kind == "image" else None
        if key in ("nine_slice_active", "__control_name"):
            control = themed.Label(box, text=value)
        elif node.kind == "screen" and key.removesuffix("|default") in SCREEN_CONTENT_FIELDS and isinstance(value, str):
            namespaces = {self.assets.namespace(path, body) for path, body in self.assets.files.items()
                          if path in self.assets.records}
            options = tuple((name, name) for name, (namespace, _, body) in sorted(self.assets.registry.items())
                            if namespace in namespaces and "anim_type" not in body and
                            name != f"{node.namespace}.{node.name}")
            control = self.choice(box, value, options, action, editable=True, show_keys=False)
        elif choices and (type(value) is bool or isinstance(value, str) and not value.startswith(("$", "#", "@"))):
            if key == "tiled" and value == "xy":
                choices = tuple(("xy" if setting is True else setting, label) for setting, label in choices)
            control = self.choice(box, value, choices, action, editable=False, show_keys=False)
        elif key == "clip_ratio" and type(value) in (int, float):
            control = widgets.Frame(box, bg=CARD)
            scale = slider(control, minimum=0, maximum=1)
            scale.setToolTip("按所选方向裁掉贴图的比例（0 为完整显示）")
            scale.set(value)
            scale.pack(side="left", fill="x", expand=True, padx=(0, 5))
            amount = themed.Spinbox(control, from_=0, to=1, increment=0.05, width=5, style="Inspector.TSpinbox")
            amount.set(value)
            amount.configure(format="%.2f", command=lambda: scale.set(amount.get()))
            scale.configure(command=amount.set)
            amount.pack(side="right")

            def apply_ratio(_event=None):
                try:
                    ratio = float(amount.get())
                    if not 0 <= ratio <= 1:
                        raise ValueError
                except ValueError:
                    self.status.set("裁剪比例应在 0 到 1 之间")
                else:
                    action(round(ratio, 5))
                return "break"

            amount.bind("<Return>", apply_ratio)
            scale.sliderReleased.connect(lambda: self.after_idle(action, round(scale.get(), 5)))
            button(box, "应用", apply_ratio, style="Icon.TButton", width=5).pack(side="right")
        elif key == "nineslice_size" and (type(value) in (int, float) or
                                           isinstance(value, list) and len(value) in (1, 2, 4)):
            parts = value if isinstance(value, list) else [value]
            parts = parts * (4 // len(parts))
            control = self.image_numbers(box, parts, ("左", "上", "右", "下"), action, minimum=0)
        elif key in IMAGE_VECTORS and isinstance(value, list) and len(value) == 2:
            control = self.image_numbers(box, value, ("X", "Y"), action,
                                         minimum=0 if key in ("uv_size", "tiled_scale") else -1000000)
        elif type(value) is bool:
            var = widgets.BooleanVar(box, value=value)
            control = checkbox(box, "", var, style="Property.TCheckbutton", command=lambda: action(var.get()))
            control.variable = var
        elif key in ("type", "texture", "text_alignment", "orientation") and isinstance(value, str):
            options = {"type": tuple(CONTROLS.items()),
                       "text_alignment": (("left", "左"), ("center", "居中"), ("right", "右")),
                       "orientation": (("vertical", "纵向"), ("horizontal", "横向"))}
            pairs = (tuple((path, path.removeprefix("textures/")) for path in self.assets.textures)
                     if key == "texture" else options[key])
            control = self.choice(box, value, pairs, action, editable=key == "texture")
        elif swatch:
            channels = rgb(value)
            color = "#{:02x}{:02x}{:02x}".format(*channels)

            def pick():
                selected, _ = colorchooser.askcolor(color=color, parent=self)
                if selected:
                    action([round(channel / 255, 5) for channel in selected] + value[3:])

            control = widgets.Frame(box, bg=CARD)
            art = G.QPixmap(54, 16)
            art.fill(G.QColor(color))
            sample = inspector_button(control, f"颜色 {color}", pick, image=art, width=62)
            sample.setStyleSheet(f"QPushButton {{ border:1px solid {MUTED}; }}")
            sample.pack(side="left", padx=(0, 4))
            inspector_button(control, "打开调色板", pick, image=ui_icon("color")).pack(side="left")
            if reset:
                inspector_button(control, "移除颜色覆盖", reset, image=ui_icon("trash")).pack(side="left")
        elif isinstance(value, str) and (key == "text" or "\n" in value):
            control = widgets.Text(box, width=12, height=3, bg=FIELD, fg=INK, font=(FONT, 10), insertbackground=INK,
                              relief="flat", wrap="word")
            control.insert("1.0", value)
            button(box, "应用", lambda: action(control.get("1.0", "end-1c"))).pack(side="right")
        elif key in LAYOUT_LENGTHS and isinstance(value, list) and len(value) == 2:
            control = self.length_fields(box, node, key, value)
        elif key in ("clip_offset", "grid_dimensions") and isinstance(value, list) and len(value) == 2:
            control = widgets.Frame(box, bg=CARD)
            vars_ = [widgets.StringVar(control, item if isinstance(item, str) else json_text(item)) for item in value]
            control.columnconfigure((0, 1), weight=1, uniform="xy")
            for column, var in enumerate(vars_):
                field = text_input(control, width=1, textvariable=var)
                field.grid(row=0, column=column, sticky="ew", padx=(0, 2))
                field.bind("<Return>", lambda _: action([self.unit(var.get()) for var in vars_]))
            button(box, "应用", lambda: action([self.unit(var.get()) for var in vars_]),
                   style="Icon.TButton").pack(side="right")
        elif isinstance(value, (dict, list)) or value is None:
            control = button(box, "编辑 JSON", partial(self.json_dialog, label, value, action))
        else:
            minimum = 0 if key in LEGACY_SLICE_FIELDS else -1000000
            kind = float if key == "rotate_angle" and type(value) in (int, float) else type(value)
            control = (themed.Spinbox(box, from_=minimum, to=1000000, increment=0.05 if kind is float else 1,
                                   width=8, style="Inspector.TSpinbox")
                       if kind in (int, float) else text_input(box, width=9))
            control.insert(0, str(value))

            def apply(_event=None):
                try:
                    result = kind(control.get())
                    if ((kind is float or key in LEGACY_SLICE_FIELDS) and not minimum <= result <= 1000000
                        or key == "alpha" and kind is float and not 0 <= result <= 1):
                        raise ValueError
                except ValueError:
                    self.status.set(f"{label} 的数值无效")
                else:
                    action(result)
                return "break"

            control.bind("<Return>", apply)
            button(box, "应用", apply, style="Icon.TButton", width=5).pack(side="right")
        if isinstance(control, themed.Checkbutton):
            control.pack(side="left", padx=(2, 0), pady=3)
        else:
            control.pack(side="left", fill="x", expand=True)
        if not isinstance(control, themed.Combobox):
            control.bind("<MouseWheel>", self.scroll_properties, add="+")

    def image_numbers(self, box, values, labels, action, *, minimum):
        control = widgets.Frame(box, bg=CARD)
        fields = []
        control.columnconfigure((0, 1), weight=1, uniform="axis")
        for index, (value, label) in enumerate(zip(values, labels)):
            cell = widgets.Frame(control, bg=CARD)
            cell.grid(row=index // 2, column=index % 2, sticky="ew", padx=(0, 3), pady=1)
            themed.Label(cell, text=label).pack(side="left", padx=(0, 2))
            if type(value) in (int, float):
                entry = themed.Spinbox(cell, from_=minimum, to=1000000, increment=0.05 if type(value) is float else 1,
                                    width=5, style="Inspector.TSpinbox")
                entry.set(str(value))
            else:
                entry = text_input(cell, width=5)
                entry.insert(0, str(value))
            entry.pack(side="left", fill="x", expand=True)
            fields.append(entry)

        def apply(_event=None):
            proposed = []
            for entry, value in zip(fields, values):
                raw = entry.get().strip()
                if type(value) in (int, float):
                    try:
                        number = float(raw)
                        if not isfinite(number) or not minimum <= number <= 1000000:
                            raise ValueError
                    except ValueError:
                        self.status.set("请输入有效的图片属性数值")
                        return "break"
                    proposed.append(int(number) if number.is_integer() else number)
                else:
                    proposed.append(self.unit(raw))
            action(proposed)
            return "break"

        for entry in fields:
            entry.bind("<Return>", apply)
            entry.bind("<MouseWheel>", self.scroll_properties, add="+")
        button(box, "应用", apply, style="Icon.TButton", width=5).pack(side="right")
        return control

    @staticmethod
    def unit(value):
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value.strip()):
            return float(value) if "." in value else int(value)
        return value

    @staticmethod
    def choice(parent, value, pairs, action, *, editable, show_keys=True):
        labels = {f"{label} · {key}" if show_keys and label != key else label: key for key, label in pairs}
        current = next((label for label in labels if labels[label] == value), value)
        control = dropdown(parent, values=tuple(labels) if current in labels else (current, *labels),
                           width=10, editable=editable)
        control.set(current)

        def apply(_event=None):
            action(labels.get(control.get(), control.get()))
            return "break"

        control.bind("<<ComboboxSelected>>", apply, add="+")
        if editable:
            control.bind("<Return>", apply)
        return control


    def json_dialog(self, title, data, action):
        dialog = EditorDialog(self, title)
        body = widgets.Frame(dialog, bg=CARD, padx=10, pady=8)
        body.pack(fill="both", expand=True)
        panel, editor = source_area(body, 12)
        panel.pack(fill="both", expand=True)
        editor.insert("1.0", json_text(data))
        error = widgets.StringVar(body)
        widgets.Label(body, textvariable=error, bg=CARD, fg="#f4a4a4", anchor="w").pack(fill="x", pady=3)

        def confirm():
            try:
                value, _ = parse_jsonc(editor.get("1.0", "end-1c"))
                if type(data) in (dict, list) and type(value) is not type(data):
                    raise ValueError("请保留原有的对象或数组类型")
            except (ValueError, RecursionError) as exc:
                error.set(str(exc))
                return
            action(value)
            dialog.destroy()

        button(body, "应用", confirm).pack(side="right")
        dialog.geometry("590x420")
        dialog.show()
        editor.focus_set()

    def edit_bindings(self):
        def update(values):
            self.bindings = values
            self.draw_properties()
            self.draw_preview()
        self.json_dialog("预览绑定值", self.bindings, update)

    def add_property(self, prefix=""):
        node = self.selected
        if not node or not node.path:
            return
        if not prefix and node.kind == "screen":
            options = {f"{label} · {key}": (key, value) for key, (label, value) in SCREEN_OPTIONAL_FIELDS.items()
                       if key not in obj_at(self.data, node.path)}
            if options:
                result = self.choose_screen_option(options)
                if result is None:
                    return
                if result in options:
                    key, value = options[result]
                    self.set_field(node.path, key, value)
                    return
        name = ask_text("新增变量" if prefix else "新增属性", "键名", parent=self, initialvalue=prefix)
        if name in (None, "", prefix):
            return
        if name in (*node.properties, "controls", "modifications") or not name.startswith(prefix):
            self.status.set("属性已存在，或键名无效")
            return
        self.json_dialog(name, None, partial(self.set_field, node.path, name))

    def choose_screen_option(self, options):
        window = EditorDialog(self, "新增画布属性")
        body = themed.Frame(window, padding=10)
        body.pack(fill="both", expand=True)
        choices = dropdown(body, values=(*options, "自定义属性"))
        choices.pack(fill="x", pady=(0, 8))
        choices.current(0)
        result = None

        def accept():
            nonlocal result
            result = choices.get()
            window.destroy()

        button(body, "添加", accept, style="Action.TButton").pack(side="right")
        button(body, "取消", window.destroy).pack(side="right", padx=6)
        window.bind("<Escape>", lambda _: window.destroy())
        window.show()
        window.wait_window()
        return result

    def ask_name(self, title, initial):
        result = ask_text(title, "控件名称；继承写法为 名称@命名空间.控件", parent=self, initialvalue=initial)
        if result and not CONTROL_NAME.fullmatch(result):
            self.status.set("控件名称或引用格式无效")
            return None
        return result or None

    @staticmethod
    def repeated(data, name, ignored=None):
        return isinstance(data, dict) and any(
            key != ignored and key.split("@", 1)[0] == name.split("@", 1)[0] for key in data)

    def add_control(self, library):
        if self.document is None or self.document.record.kind != "界面":
            self.status.set("请先打开或新建界面文件")
            return
        selected = self.library[library].focus()
        if not selected or selected.startswith("category:"):
            return
        kind = selected if library == "native" else "panel"
        if library == "custom":
            entry = self.custom_rows.get(selected)
            if entry is None:
                return
            reference = entry[2]
            root_reference = f"{self.selected.namespace}.{self.selected.key.split('@', 1)[0]}" if self.selected else ""
            if self.selected and self.selected.path and len(self.selected.path) == 1 and reference == root_reference:
                self.status.set("请选择要插入控件的目标，再使用「添加选中控件」")
                return
            initial = f"new_control@{reference}"
        else:
            initial = f"new_{kind}"
        name = self.ask_name("新增控件", initial)
        if not name or not self.refresh():
            return
        if self.selected and self.selected.path is None:
            self.status.set("请选择当前文件中定义的父控件")
            return
        path = self.selected.path if self.selected and kind != "screen" else ()
        body = obj_at(self.data, path)
        value = {} if "@" in name else control_data(kind)
        if not path:
            if self.repeated(body, name):
                self.status.set("根控件名称重复")
                return
            self.change((), lambda root: root.update({name: value}), (name,))
            return
        children = body.get("controls", [])
        if not isinstance(children, list) or any(self.repeated(child, name) for child in children):
            self.status.set("子控件名称重复，或 controls 不是数组")
            return
        self.change(path, lambda parent: parent.setdefault("controls", []).append({name: value}),
                    (*path, "controls", len(children), name))

    def rename(self):
        node = self.selected
        if not node or not node.path:
            return
        name = self.ask_name("名称和控件继承", node.key)
        path = node.path
        if not name or name == node.key or not self.refresh(path):
            return
        previous, parent = path[-1], path[:-1]
        if len(path) == 1 and previous not in self.data:
            return
        try:
            siblings = obj_at(self.data, path[:-2]) if parent else [self.data]
        except (KeyError, IndexError, TypeError):
            return
        if any(self.repeated(body, name, previous) for body in siblings):
            self.status.set("同级控件名称重复")
            return
        self.change(parent, lambda body: {(name if key == previous else key): val for key, val in body.items()},
                    (*parent, name))

    def duplicate(self):
        node = self.selected
        if not node or not node.path or not self.refresh(node.path):
            return
        path = node.path
        name = self.ask_name("复制控件", node.key.replace("@", "_copy@", 1) if "@" in node.key else node.key + "_copy")
        if not name:
            return
        try:
            data = obj_at(self.data, path)
            source = obj_at(self.data, path[:-2]) if len(path) > 1 else self.data
        except (KeyError, TypeError, IndexError):
            return
        if len(path) == 1:
            if self.repeated(source, name):
                self.status.set("根控件名称重复")
                return
            self.change((), lambda body: body.update({name: data}), (name,))
        else:
            if any(self.repeated(body, name) for body in source):
                self.status.set("同级控件名称重复")
                return
            self.change(path[:-2], lambda body: body.append({name: data}), (*path[:-2], len(source), name))

    def remove(self):
        node = self.selected
        if not node or not node.path:
            return
        path = node.path
        parent = path[:-1]
        if parent and len(obj_at(self.data, parent)) == 1:
            parent, index = path[:-2], path[-2]
            preferred = path[:-3]
        else:
            index, preferred = path[-1], None

        def drop(body):
            del body[index]
        self.change(parent, drop, preferred)

    def undo(self):
        self.history(self.code.edit_undo)

    def redo(self):
        self.history(self.code.edit_redo)

    def history(self, action):
        try:
            action()
        except widgets.UiError:
            return
        self.refresh()

    def new_file(self):
        if self.assets is None or not self.assets.packs or not self.can_discard():
            return
        name = ask_text("新建 JSON UI", "文件名和命名空间使用字母、数字及下划线", parent=self, initialvalue="new_ui")
        if not name:
            return
        if name.casefold() in UI_CONFIG_STEMS:
            self.status.set("该文件名用于界面配置，请使用其他名称")
            return
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", name) or os.path.isreserved(name):
            self.status.set("文件名或命名空间无效")
            return
        packs = self.assets.packs
        default = self.document.record.pack if self.document else packs[0]
        pack = default
        if len(packs) > 1:
            label = ask_text("选择资源包", "可用资源包\n" + "\n".join(path.name for path in packs),
                             parent=self, initialvalue=default.name)
            pack = next((path for path in packs if path.name == label), None)
            if pack is None:
                self.status.set("请选择项目内的资源包")
                return
        path = pack / "ui" / (name + ".json")
        if path.exists():
            self.status.set("文件已存在")
            return
        record = Configuration(path, pack, self.assets.root, "界面", "资源包", name)
        try:
            self.document = Document(record, json_text({"namespace": name, "main": control_data("screen")}) + "\n")
        except (OSError, ValueError) as error:
            self.status.set(str(error))
            return
        self.load_document()

    def save(self):
        if self.document is None or not self.refresh():
            return False
        edited = self.document.source
        original = self.original_source()
        if original is not None:
            # Qt 统一显示换行符，保存时继续使用原文件的换行格式。
            if not self.dirty():
                self.document.source = original
            elif newline := re.search(r"\r\n|\r|\n", original):
                self.document.source = edited.replace("\n", newline[0])
        try:
            self.document.save()
        except (OSError, ValueError, RecursionError) as error:
            self.status.set(f"保存失败 · {error}")
            return False
        finally:
            self.document.source = edited
        current = self.document.record
        self.assets.records[current.path] = current
        self.draw_files()
        self.status.set(f"已保存 · {current.relative}")
        return True

    def update_registrations(self, pack, data):
        values = data.get("ui_defs", [])
        paths = {item.replace("\\", "/") for item in values if isinstance(item, str)} if isinstance(values, list) else set()
        for path, record in self.assets.records.items():
            if record.pack == pack:
                if record.relative in paths:
                    self.assets.registered.add(path)
                else:
                    self.assets.registered.discard(path)

    def register_file(self):
        if self.document is None or self.document.record.kind != "界面" or not self.save():
            return
        current = self.document.record
        if current.path in self.assets.registered:
            self.status.set("界面已注册")
            return
        path = current.pack / "ui" / "_ui_defs.json"
        record = Configuration(path, current.pack, current.root, "界面配置", "资源包", "_ui_defs")
        try:
            registration = Document(record, None if path.exists() else '{\n    "ui_defs": []\n}\n')
            data = parse_source(registration.source)
            values = data.get("ui_defs")
            if not isinstance(values, list):
                raise ValueError("现有 _ui_defs.json 缺少 ui_defs 数组")
            if current.relative not in {item.replace("\\", "/") for item in values if isinstance(item, str)}:
                values.append(current.relative)
                registration.source = registration.replace(("ui_defs",), values)
                registration.save()
            self.update_registrations(current.pack, data)
            self.draw_files()
            self.status.set(f"已注册 · {current.relative}")
        except (OSError, ValueError, RecursionError) as error:
            self.status.set(f"界面已保存，注册失败 · {error}")

    def matching_session(self):
        if self.document is None:
            return None
        pack = self.document.record.pack
        for session in reversed(tuple(self.sessions())):
            sync = getattr(session.debug, "pack_sync", None)
            if sync and session.process.poll() is None and session.exit_state != "closing" and any(
                    source == pack for source in sync.sources.values()):
                return session
        return None

    def inspect_runtime_ui(self):
        session = self.matching_session()
        if session is None:
            self.status.set("请启动当前作品的本地调试测试，进入存档后再打开 UI 调试")
            return
        from json_ui_editor.runtime_dialog import open_runtime_ui

        key = self.root_var.get().split("@", 1)[0]
        preferred = None
        if key and self.data is not None:
            namespace = self.assets.namespace(self.document.record.path, self.data)
            preferred = f"{namespace}.{key}"
        open_runtime_ui(self.winfo_toplevel(), session, preferred)

    def save_reload(self):
        if self.busy or not self.save():
            return
        session = self.matching_session()
        if session is None:
            self.status.set("界面已保存。当前作品没有可同步的本地调试会话。")
            return
        from game_testing.ui_reload import reload_game_ui
        from game_testing.debug import require_ui_initialized
        try:
            require_ui_initialized(session)
        except ValueError as error:
            self.status.set(f"界面已保存。{error}")
            return
        self.background("正在同步界面并等待游戏重载…", "status", lambda: reload_game_ui(session)["message"])

    def capture(self):
        session = self.matching_session()
        if session is None:
            self.status.set("当前作品没有可用的本地调试会话")
            return
        from game_testing.ui_reload import game_window

        def image():
            shot = ImageGrab.grab(window=game_window(session))
            if shot.convert("L").getextrema() == (0, 0):
                raise ValueError("游戏窗口没有可抓取的画面")
            shot.thumbnail((1440, 900))
            return shot

        self.background("正在获取测试窗口画面…", "capture", image)
