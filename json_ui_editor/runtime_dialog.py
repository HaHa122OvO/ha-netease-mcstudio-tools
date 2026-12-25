"查看正在运行的测试客户端界面和控件属性。"
import json
from queue import Empty, Queue
from threading import Thread

from bedrock_ui.dialogs import messagebox
from bedrock_ui.qt_api import themed, ui as widgets
from bedrock_ui.qt_core import Qt, W
from bedrock_ui.theme import BG, MUTED
from bedrock_ui.widgets import button, checkbox, dropdown, slider, text_input
from game_testing.debug import require_ui_initialized
from game_testing.ui_inspector import EDITABLE_FIELDS, inspect_game_ui, validate_property
from game_testing.ui_outline import DEFAULT_OUTLINE_WIDTH, UiOutline
from .inspector_controls import control_icon


FIELDS = {
    "type": "控件类型", "visible": "可见", "size": "尺寸", "position": "相对位置",
    "global_position": "全局坐标", "clips_children": "裁剪子控件",
    "anchor_from": "父锚点", "anchor_to": "子锚点", "size_x": "宽度表达式",
    "size_y": "高度表达式", "position_x": "X 位移表达式", "position_y": "Y 位移表达式",
    "layer": "层级", "order": "顺序", "min_size": "最小尺寸", "max_size": "最大尺寸",
    "text": "运行时文本", "edit_text": "输入框内容", "clip_direction": "裁剪方向",
    "scroll_percent": "滚动比例", "slider_value": "滑块值", "toggle_state": "开关状态", "text_shadow": "文本阴影",
}
TYPES = {
    0: "按钮", 1: "自定义控件", 2: "集合面板", 3: "下拉框", 4: "文本输入框",
    5: "工厂", 6: "网格", 7: "图片", 8: "输入面板", 9: "文本", 10: "面板",
    11: "画布", 14: "滚动容器", 15: "轮盘", 16: "滑块", 18: "堆叠面板",
    19: "开关", 23: "组合框", 24: "布局", 25: "堆叠网格", 27: "富文本",
}
KINDS = {
    0: "button", 1: "custom", 2: "collection_panel", 3: "dropdown", 4: "edit_box",
    5: "factory", 6: "grid", 7: "image", 8: "input_panel", 9: "label", 10: "panel",
    11: "screen", 14: "scroll_view", 15: "button", 16: "slider", 18: "stack_panel",
    19: "toggle", 23: "dropdown", 24: "panel", 25: "grid", 27: "label",
}
VECTOR_FIELDS = {"size", "position", "global_position", "min_size", "max_size"}
DETAIL_LABELS = {"absoluteValue": "像素值", "relativeValue": "相对比例", "followType": "跟随方式", "fit": "自适应"}
NO_ACTIVE_UI = "当前栈顶没有 UI，请先在游戏中打开要调试的界面。"
TITLE = "UI调试"


def active_screen(data):
    names = data["screens"]
    top = data.get("top_screen")
    if not isinstance(top, str) or top in ("", "-1"):
        return None
    if top in names:
        return top
    matches = [name for name in names if name.rsplit(".", 1)[-1] == top]
    return matches[0] if len(matches) == 1 else None


def read_ui_background(owner, session, callback, **options):
    """在工作线程查询游戏，在 Qt 线程交付结果。"""
    pending = Queue()

    def read():
        try:
            pending.put((inspect_game_ui(session, **options), None))
        except (OSError, ValueError, RuntimeError) as error:
            pending.put((None, str(error)))

    def receive():
        try:
            result = pending.get_nowait()
        except Empty:
            owner.after(50, receive)
        else:
            callback(*result)

    Thread(target=read, daemon=True).start()
    owner.after(50, receive)


def open_runtime_ui(parent, session, preferred_screen=None):
    """查询栈顶后再创建调试窗体。"""
    if getattr(parent, "_runtime_ui_opening", False):
        return
    try:
        require_ui_initialized(session)
    except ValueError as error:
        messagebox.showinfo(TITLE, str(error), parent=parent)
        return
    previous = getattr(parent, "_runtime_ui_window", None)
    if previous is not None and previous.session is session:
        if previous.isMinimized():
            previous.showNormal()
        previous.lift()
        previous.activateWindow()
        return
    stack_revision = session.debug.ui_stack_revision()
    parent._runtime_ui_opening = True

    def open_if_active(data, error):
        parent._runtime_ui_opening = False
        if error is not None:
            messagebox.showwarning(TITLE, error, parent=parent)
        elif active_screen(data) is None:
            messagebox.showinfo(TITLE, NO_ACTIVE_UI, parent=parent)
        else:
            try:
                require_ui_initialized(session)
            except ValueError as state_error:
                messagebox.showinfo(TITLE, str(state_error), parent=parent)
            else:
                if previous is not None:
                    previous.dismiss()
                parent._runtime_ui_window = RuntimeUiDialog(parent, session, data, preferred_screen,
                                                             stack_revision=stack_revision)

    read_ui_background(parent, session, open_if_active)


class RuntimePropertyEditor(W.QStyledItemDelegate):
    """完成文本输入后提交，显示游戏读回的值。"""

    def __init__(self, tree, commit):
        super().__init__(tree)
        self.commit = commit

    def createEditor(self, parent, option, index):
        if index.column() == 1:
            return super().createEditor(parent, option, index)
        return None

    def setModelData(self, editor, model, index):
        if editor.text() != index.data():
            self.commit(index, editor.text())


class RuntimeUiDialog(widgets.Toplevel):
    def __init__(self, parent, session, initial_screens, preferred_screen=None, *, stack_revision=None):
        # 无原生所有者的顶层窗口可独立最小化，也可从任务栏切换。
        super().__init__()
        self.owner = parent
        self.session = session
        self.preferred_screen = preferred_screen
        self.title(TITLE)
        self.configure(bg=BG)
        self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setWindowIcon(parent.windowIcon())
        self.minsize(580, 340)
        width = max(580, min(1060, parent.winfo_width()))
        height = max(340, min(680, parent.winfo_height()))
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        self.geometry(f"{width}x{height}{x:+d}{y:+d}")
        self.dismissing = False
        self.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.owner_destroy_binding = parent.bind("<Destroy>", lambda _: self.dismiss(), add="+")
        self.bind("<Destroy>", self.clear_window_reference, add="+")
        self.screen = widgets.StringVar(self)
        self.path = widgets.StringVar(self)
        self.status = widgets.StringVar(self)
        self.viewport = widgets.StringVar(self)
        self.busy = False
        self.nodes = {}
        self.pages = {}
        self.fields = {}
        self.ui_size = None
        self.report = None
        self.stack_revision = stack_revision

        body = themed.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        toolbar = themed.Frame(body)
        toolbar.pack(fill="x", pady=(0, 6))
        self.screens = dropdown(toolbar, textvariable=self.screen)
        self.screens.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.screens.bind("<<ComboboxSelected>>", lambda _: self.open_screen())
        self.outline = UiOutline(self, session, self.outline_selection, self.pick)
        self.refresh_button = button(toolbar, "刷新界面", self.refresh)
        self.refresh_button.pack(side="right")
        self.pop_button = button(toolbar, "弹出栈顶 UI", self.pop_top)
        self.pop_button.pack(side="right", padx=(0, 6))
        path_row = themed.Frame(body)
        path_row.pack(fill="x", pady=(0, 6))
        themed.Label(path_row, text="控件路径").pack(side="left", padx=(0, 6))
        self.path_entry = text_input(path_row, textvariable=self.path)
        self.path_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.path_entry.bind("<Return>", lambda _: self.navigate())
        self.inspect_button = button(path_row, "查询控件", self.navigate)
        self.inspect_button.pack(side="right")
        themed.Label(body, textvariable=self.viewport).pack(anchor="w")
        options = themed.Frame(body)
        options.pack(fill="x")
        self.capture_clicks = widgets.BooleanVar(self, value=True)
        checkbox(options, "启用鼠标点选", self.capture_clicks,
                 command=lambda: self.outline.set_capture(self.capture_clicks.get())).pack(side="left")
        themed.Label(options, text="红框粗细").pack(side="left", padx=(14, 6))
        self.line_width_text = widgets.StringVar(self)
        self.line_width_slider = slider(options, minimum=1, maximum=12, command=self.set_outline_width)
        self.line_width_slider.setMinimumWidth(130)
        self.line_width_slider.pack(side="left")
        themed.Label(options, textvariable=self.line_width_text, width=5).pack(side="left", padx=6)
        self.line_width_slider.set(DEFAULT_OUTLINE_WIDTH)

        split = widgets.PanedWindow(body, bg=BG, sashwidth=7, bd=0)
        split.pack(fill="both", expand=True, pady=(6, 0))
        self.tree = themed.Treeview(split, columns=("visible",), show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="运行时控件树")
        self.tree.heading("visible", text="可见性")
        self.tree.column("#0", stretch=True)
        self.tree.column("visible", width=70, stretch=False)
        self.tree.tag_configure("hidden", foreground=MUTED)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.select_node())
        self.tree.itemExpanded.connect(self.expand_node)
        properties = themed.Frame(split)
        self.property_search = widgets.StringVar(self)
        search = text_input(properties, textvariable=self.property_search, search=True)
        search.setPlaceholderText("搜索属性名或属性值")
        search.pack(fill="x", pady=(0, 5))
        self.property_search.trace_add("write", lambda *_: self.filter_details())
        self.details = themed.Treeview(properties, columns=("value",), show="tree headings", selectmode="browse")
        self.details.heading("#0", text="属性名称")
        self.details.heading("value", text="属性值")
        self.details.column("#0", width=166, stretch=False)
        self.details.column("value", stretch=True)
        self.details.setItemDelegate(RuntimePropertyEditor(self.details, self.commit_detail))
        self.details.pack(fill="both", expand=True)
        split.add(self.tree, width=590, minsize=210)
        split.add(properties, width=430, minsize=260)

        footer = themed.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        themed.Label(footer, textvariable=self.status, wraplength=560).pack(side="left", fill="x", expand=True)
        button(footer, "关闭", self.dismiss).pack(side="right")
        self.copy_button = button(footer, "复制节点 JSON", self.copy, state="disabled")
        self.copy_button.pack(side="right", padx=6)
        self.remove_button = button(footer, "删除控件", self.remove_selected, state="disabled")
        self.remove_button.pack(side="right")
        self.controls = (self.refresh_button, self.pop_button, self.path_entry, self.inspect_button, self.tree, self.details)
        self.show()
        self.show_screens(initial_screens)
        if not self.dismissing:
            self.outline.start()
            self.after(200, self.poll_stack)

    def clear_window_reference(self, _event):
        self.owner.unbind("<Destroy>", self.owner_destroy_binding)
        if getattr(self.owner, "_runtime_ui_window", None) is self:
            self.owner._runtime_ui_window = None

    def dismiss(self, on_closed=None):
        if self.dismissing:
            return
        self.dismissing = True
        self.outline.stop()
        self.destroy()
        if on_closed is not None:
            on_closed()

    def outline_selection(self):
        props = self.report["properties"] if self.report else {}
        if props.get("visible") is False:
            return self.ui_size, None
        position, size = props.get("global_position"), props.get("size")
        return self.ui_size, (*position, *size) if position and size else None

    def set_outline_width(self, value):
        width = round(float(value))
        self.outline.set_line_width(width)
        self.line_width_text.set(f"{width} px")

    def pick(self, point):
        self.query(self.show_picked, point=point)

    def show_picked(self, data):
        if not self.outline.capture_clicks:
            return
        if data.get("no_active_screen"):
            self.close_without_ui()
            return
        if data.get("miss"):
            self.set_report(None)
            self.status.set("点击位置没有可检查的控件")
            return
        self.ui_size = data.get("ui_size", self.ui_size)
        if self.screen.get() != data["screen"]:
            self.screen.set(data["screen"])
            self.show_root(data)
            return
        for row, path in self.nodes.items():
            if path == data["path"]:
                self.show_node(row, data)
                self.tree.selection_set(row)
                self.tree.see(row)
                return
        self.show_root(data)

    def refresh(self):
        self.query(self.show_screens)

    def pop_top(self):
        self.query(self.after_pop, pop_top=True)

    def after_pop(self, _result):
        self.stack_revision = self.session.debug.ui_stack_revision() or self.stack_revision
        self.query(self.follow_top)

    def follow_top(self, data):
        self.show_screens(data, follow_top=True)

    def poll_stack(self):
        if self.dismissing:
            return
        debug = self.session.debug
        if self.session.process.poll() is not None or self.session.exit_state == "closing" or not debug.ui_initialized():
            self.dismiss()
            return
        if not self.busy and "client" not in debug.pending:
            revision = debug.ui_stack_revision()
            if revision is not None and revision != self.stack_revision:
                self.stack_revision = revision
                self.query(self.follow_top)
        self.after(200, self.poll_stack)

    def close_without_ui(self):
        parent = self.owner
        self.dismiss(lambda: messagebox.showinfo(TITLE, NO_ACTIVE_UI, parent=parent))

    def query(self, show, **params):
        if self.busy:
            return
        self.busy = True
        if params.get("pop_top"):
            self.status.set("正在弹出栈顶 UI…")
        elif params.get("remove"):
            self.status.set("正在删除控件…")
        else:
            self.status.set("正在修改游戏 UI…" if "edit" in params else "正在读取游戏 UI…")
        for control in (*self.controls, self.screens, self.copy_button, self.remove_button):
            control.configure(state="disabled")
        read_ui_background(self, self.session, lambda data, error: self.receive(show, data, error),
                           include_child_properties=True, **params)

    def receive(self, show, data, error):
        if self.dismissing:
            return
        self.busy = False
        for control in self.controls:
            control.configure(state="normal")
        self.screens.configure(state="readonly")
        self.copy_button.configure(state="normal" if self.report else "disabled")
        self.remove_button.configure(state="normal" if self.report and self.report.get("can_remove") else "disabled")
        if error is not None:
            self.status.set(error)
        else:
            show(data)

    def show_screens(self, data, *, follow_top=False):
        top = active_screen(data)
        if top is None:
            self.close_without_ui()
            return
        names = data["screens"]
        self.screens.configure(values=names)
        ui, window = data.get("ui_size"), data.get("window_size")
        self.ui_size = ui
        sizes = (f"{name} {size[0]:g} × {size[1]:g}" for name, size in
                 (("UI 逻辑尺寸", ui), ("窗口像素", window)) if size and len(size) == 2)
        self.viewport.set("  ·  ".join(sizes))
        current = top if follow_top else next(
            (name for name in (self.screen.get(), self.preferred_screen) if name in names), top)
        self.screen.set(current)
        self.open_screen()

    def open_screen(self):
        self.path.set("")
        self.set_report(None)
        self.clear_tree()
        self.navigate()

    def navigate(self):
        if not self.screen.get():
            self.status.set("没有已加载的界面。请在游戏中打开要调试的界面，再点刷新。")
            return
        path = self.path.get().strip() or None
        self.query(self.show_root, screen=self.screen.get(), path=path)

    def clear_tree(self):
        self.tree.delete(*self.tree.get_children())
        self.nodes.clear()
        self.pages.clear()

    def show_root(self, data):
        self.clear_tree()
        path = data["path"]
        name = path.rstrip("/").rsplit("/", 1)[-1] or data["screen"].rsplit(".", 1)[-1]
        node = self.tree.insert("", "end", text=name)
        self.nodes[node] = path
        self.show_node(node, data)

    def select_node(self):
        selected = self.tree.selection()
        if not selected or self.busy:
            return
        row = selected[0]
        if row in self.pages:
            parent, offset = self.pages[row]
            path = self.nodes[parent]
            self.query(lambda data: self.show_node(parent, data, more_row=row),
                       screen=self.screen.get(), path=path, offset=offset)
        elif row in self.nodes:
            path = self.nodes[row]
            if self.report and path == self.report["path"] and self.screen.get() == self.report["screen"]:
                return
            self.path.set(path)
            self.query(lambda data: self.show_node(row, data), screen=self.screen.get(), path=path)

    def expand_node(self, item):
        if item.childIndicatorPolicy() != W.QTreeWidgetItem.ShowIndicator:
            return
        # 查询成功后才真正展开，失败时可直接再次点击三角。
        item.setExpanded(False)
        row = item.data(0, Qt.UserRole)
        self.query(lambda data: self.show_selected_node(row, data),
                   screen=self.screen.get(), path=self.nodes[row])

    def show_selected_node(self, row, data, **options):
        self.show_node(row, data, **options)
        self.tree.selection_set(row)

    def show_node(self, node, data, *, more_row=None, refresh_children=False):
        self.path.set(data["path"])
        self.set_report(data)
        self.tree.item(node, **self.control_style(data["properties"]))
        self.tree.rows[node].setChildIndicatorPolicy(W.QTreeWidgetItem.DontShowIndicatorWhenChildless)
        items = self.tree.get_children(node)
        if refresh_children:
            self.tree.delete(*items)
            self.nodes = {row: path for row, path in self.nodes.items() if self.tree.exists(row)}
            self.pages = {row: page for row, page in self.pages.items() if self.tree.exists(row)}
        elif more_row is not None:
            self.tree.delete(more_row)
            self.pages.pop(more_row, None)
        elif items:
            self.status.set(f"直接子控件 {data['child_count']} 个")
            return
        for child in data["children"]:
            item = self.tree.insert(node, "end", text=child["name"], **self.control_style(child))
            self.nodes[item] = child["path"]
            if child.get("has_children"):
                self.tree.rows[item].setChildIndicatorPolicy(W.QTreeWidgetItem.ShowIndicator)
        if data["next_offset"] is not None:
            item = self.tree.insert(node, "end", text="加载更多…")
            self.pages[item] = (node, data["next_offset"])
        self.tree.item(node, open=True)
        self.status.set(f"直接子控件 {data['child_count']} 个")

    def control_style(self, fields):
        kind = KINDS.get(fields.get("type"), "custom")
        visible = fields.get("visible")
        label = {True: "可见", False: "隐藏"}.get(visible, "")
        return {"image": control_icon(kind), "values": (label,), "tags": ("hidden",) if visible is False else ()}

    def install_checkbox(self, item, field, checked):
        checkbox = themed.Checkbutton(self.details, style="Property.TCheckbutton")
        checkbox.setChecked(checked)
        checkbox.setAccessibleName(item.text(0))
        checkbox.setToolTip("点击后立即修改游戏内的控件")

        def clicked(value):
            # 等游戏确认后再改变开关与属性树，失败时保留之前的状态。
            checkbox.setChecked(checked)
            self.update_selected_property(field, value)

        checkbox.clicked.connect(clicked)
        self.details.setItemWidget(item, 1, checkbox)

    def commit_detail(self, index, text):
        row = self.details.itemFromIndex(index).data(0, Qt.UserRole)
        keys = self.fields.get(row, ())
        if len(keys) != 1 or not self.report:
            return
        field = keys[0]
        if field not in self.report.get("editable_properties", ()):
            return
        try:
            value = text if EDITABLE_FIELDS[field][0] == "str" else json.loads(text)
        except json.JSONDecodeError:
            self.status.set("请输入数字或 JSON 数组，例如 [20, 40]")
            return
        self.update_selected_property(field, value)

    def update_selected_property(self, field, value):
        if self.busy or self.dismissing or not self.report:
            return
        path = self.report["path"]
        row = next((row for row, node_path in self.nodes.items() if node_path == path), None)
        if row is None:
            return
        try:
            validate_property(field, value)
        except ValueError as error:
            self.status.set(str(error))
            return

        def edited(data):
            self.show_selected_node(row, data)
            label = FIELDS[field]
            if data["properties"].get(field) == value:
                self.status.set(f"已修改游戏内的{label}")
            else:
                self.status.set(f"已读取游戏返回的{label}，实际值与输入不同")

        self.query(edited, screen=self.screen.get(), path=path, edit=(field, value))

    def remove_selected(self):
        if not self.report or not self.report.get("can_remove"):
            return
        self.query(self.after_remove, screen=self.report["screen"], path=self.report["path"], remove=True)

    def after_remove(self, result):
        parent_path = result["parent_path"]
        parent = next((row for row, path in self.nodes.items() if path == parent_path), None)
        self.set_report(None)

        def show_parent(data):
            if parent is None:
                self.show_root(data)
            else:
                self.show_selected_node(parent, data, refresh_children=True)
            self.status.set(f"已删除 {result['path']}")

        self.query(show_parent, screen=result["screen"], path=parent_path)

    def set_report(self, data):
        opened = {keys for row, keys in self.fields.items() if self.details.item(row, "open")}
        self.report = data
        self.details.delete(*self.details.get_children())
        self.fields.clear()
        if data is not None:
            path = data["path"]
            properties = data["properties"]
            editable = set(data.get("editable_properties", ()))
            metadata = {"name": path.rstrip("/").rsplit("/", 1)[-1] or data["screen"], "path": path}
            labels = {"name": "名称", "path": "路径", **FIELDS}

            def insert(parent, keys, label, value):
                key = keys[-1]
                can_edit = len(keys) == 1 and key in editable
                boolean = can_edit and type(value) is bool
                checked = value
                children = ()
                if isinstance(value, dict):
                    children = value.items()
                    value = ""
                elif isinstance(value, (list, tuple)):
                    indices = ("x", "y") if key in VECTOR_FIELDS and len(value) == 2 else range(len(value))
                    children = zip(indices, value)
                    value = json.dumps(value, ensure_ascii=False) if can_edit else ""
                elif key == "type":
                    value = f"{TYPES.get(value, '未知')} · {value}"
                elif isinstance(value, bool):
                    value = "是" if value else "否"
                row = self.details.insert(parent, "end", text=label, values=("" if boolean else str(value),))
                self.fields[row] = keys
                item = self.details.rows[row]
                if boolean:
                    self.install_checkbox(item, key, checked)
                elif can_edit:
                    item.setFlags(item.flags() | Qt.ItemIsEditable)
                    item.setToolTip(1, "双击编辑，回车后更新游戏内属性")
                elif value:
                    item.setToolTip(1, str(value))
                for child, member in children:
                    insert(row, (*keys, child), DETAIL_LABELS.get(child, str(child)), member)
                self.details.item(row, open=keys in opened or (not opened and key in ("size", "global_position")))

            for key, value in (metadata | properties).items():
                if key not in labels:
                    labels[key] = key
            for key, label in labels.items():
                if key in metadata:
                    insert("", (key,), label, metadata[key])
                elif key in properties:
                    insert("", (key,), label, properties[key])
        self.filter_details()
        self.copy_button.configure(state="normal" if data else "disabled")
        self.remove_button.configure(state="normal" if data and data.get("can_remove") else "disabled")

    def filter_details(self):
        word = self.property_search.get().strip().casefold()

        def visit(row, parent_matches=False):
            item = self.details.rows[row]
            checkbox = self.details.itemWidget(item, 1)
            value = ("是" if checkbox.isChecked() else "否") if checkbox else item.text(1)
            match = parent_matches or word in " ".join((str(self.fields[row][-1]), item.text(0), value)).casefold()
            children = [visit(child, match) for child in self.details.get_children(row)]
            visible = match or any(children)
            item.setHidden(not visible)
            if word and any(children):
                item.setExpanded(True)
            return visible

        for row in self.details.get_children():
            visit(row)

    def copy(self):
        if self.report is not None:
            self.clipboard_clear()
            self.clipboard_append(json.dumps(self.report, ensure_ascii=False, indent=2))
