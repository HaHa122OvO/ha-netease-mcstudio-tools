# -*- coding: utf-8 -*-
"""本地调试包的运行时 UI 查询和修改。"""

MAX_CHILDREN = 32
MAX_PATH = 1024
_GUI = None

try:
    TEXT_TYPE = unicode
    INT_TYPES = (int, long)
except NameError:
    TEXT_TYPE = str
    INT_TYPES = (int,)
STRING_TYPES = (bytes, TEXT_TYPE)

# 字段映射为参数类型、客户端 API 和额外参数。
EDITABLE_FIELDS = {
    "visible": ("bool", "set_visible", ()),
    "clips_children": ("bool", "set_clips_children", ()),
    "size": ("size", "set_size", ()),
    "position": ("point", "set_position", ()),
    "global_position": ("point", "set_global_position", ()),
    "min_size": ("size", "set_min_size", ()),
    "max_size": ("size", "set_max_size", ()),
    "layer": ("int", "set_layer", (True,)),
    "order": ("int", "set_order", ()),
    "text": ("str", "set_text", (True,)),
    "edit_text": ("str", "set_edit_text", ()),
    "text_shadow": ("bool", "set_text_shadow", ()),
    "toggle_state": ("bool", "set_toggle_state_new", ()),
}


def validate_property(field, value):
    """在提交前核对字段和值，避免给客户端传入非法参数。"""
    if not isinstance(field, TEXT_TYPE) or field not in EDITABLE_FIELDS:
        raise ValueError(u"此属性不支持在运行时修改")
    kind = EDITABLE_FIELDS[field][0]
    if kind == "bool":
        if type(value) is not bool:
            raise ValueError(u"属性值应为 true 或 false")
    elif kind == "int":
        if type(value) not in INT_TYPES or not -(2**31) <= value < 2**31:
            raise ValueError(u"属性值应为 32 位整数")
    elif kind == "str":
        if not isinstance(value, TEXT_TYPE) or len(value.encode("utf-32-le")) > 8192 or "\x00" in value:
            raise ValueError(u"请输入最多 2048 字符的文本")
    elif not isinstance(value, (tuple, list)) or len(value) != 2 or not all(
            type(axis) in INT_TYPES + (float,) and abs(axis) <= 3.4e38
            and (kind != "size" or axis >= 0) for axis in value):
        raise ValueError(u"请输入两个非负尺寸值，例如 [40, 80]" if kind == "size" else
                         u"请输入两个坐标值，例如 [10, -20]")


def validate_request(request):
    """校验菜单和测试客户端之间的界面操作参数。"""
    screen, path = request["screen"], request["path"]
    offset, limit = request["offset"], request["limit"]
    point, edit, remove, pop_top = (request.get(key) for key in ("point", "edit", "remove", "pop_top"))
    if screen is not None and (
            not isinstance(screen, TEXT_TYPE) or not screen.strip() or len(screen) > 256 or "\x00" in screen):
        raise ValueError(u"请输入游戏中已加载的界面全名")
    if path is not None and (screen is None or not isinstance(path, TEXT_TYPE) or not path.startswith("/")
                             or len(path) > MAX_PATH or "\x00" in path):
        raise ValueError(u"控件路径应为以 / 开头的运行时路径，并指定界面")
    if type(offset) not in INT_TYPES or offset < 0 or type(limit) not in INT_TYPES or not 1 <= limit <= MAX_CHILDREN:
        raise ValueError(u"offset 必须为非负整数，limit 应为 1 到 %d" % MAX_CHILDREN)
    if point is not None and (screen is not None or not isinstance(point, (list, tuple)) or len(point) != 2
                              or not all(type(v) in INT_TYPES + (float,) and 0 <= v < 1 for v in point)):
        raise ValueError(u"游戏点选坐标无效")
    if remove and (path is None or path.endswith("/") or edit is not None or pop_top):
        raise ValueError(u"请选择要删除的控件。整个界面可用「弹出栈顶 UI」关闭")
    if edit is not None:
        if path is None or point is not None or pop_top:
            raise ValueError(u"修改属性时需要指定界面全名和控件路径")
        if not isinstance(edit, (list, tuple)) or len(edit) != 2:
            raise ValueError(u"请指定要修改的字段及属性值")
        validate_property(*edit)


def engine_gui():
    global _GUI
    if _GUI is None:
        try:
            import gui
        except ImportError:
            import minecraft.gui as gui
        _GUI = gui
    return _GUI


def read_ui(request, client_api):
    """读取一页控件或执行已支持的运行时界面操作，并返回数据。"""
    validate_request(request)
    if request.get("pop_top"):
        previous_top = client_api.GetTopUI()
        if previous_top in (None, "", "-1", -1):
            return {"no_active_screen": True}
        if isinstance(previous_top, bytes):
            previous_top = previous_top.decode("utf-8", "replace")
        return {"success": bool(client_api.PopTopUI()), "previous_top": previous_top}

    gui = engine_gui()

    def read(name, *args):
        getter = getattr(gui, name, None)
        if getter is not None:
            try:
                return getter(*args)
            except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
                return None

    def text(value):
        if isinstance(value, bytes):
            try:
                return value.decode("utf-8")
            except UnicodeDecodeError:
                return value.decode("gb18030", "replace")
        return value

    list_screens = getattr(gui, "get_all_screen_fullnames", None)
    if list_screens is None:
        raise RuntimeError("get_all_screen_fullnames is not available")
    screens = sorted(set(text(screen) for screen in (list_screens() or ()) if isinstance(screen, STRING_TYPES)))
    top = text(read("get_top_screen"))
    point = request.get("point")
    if request["screen"] is None and point is None:
        return {
            "screens": screens[:128],
            "top_screen": top,
            "ui_size": read("get_client_ui_screen_size"),
            "window_size": read("get_client_screen_size"),
        }

    screen_name = request["screen"]
    if point is not None:
        screen_name = next((name for name in screens if name == top or name.rsplit(".", 1)[-1] == top), None)
        if screen_name is None:
            return {"no_active_screen": True}
    if screen_name not in screens:
        return {"missing_screen": True}
    screen = screen_name.encode("utf-8")
    path = request["path"]
    children_api = "get_children_name_from_parent"
    if path is None:
        prefix = "/variables_button_mappings_and_controls"
        # 网易的 base_screen 和 HUD 常通过安全区面板承载内容。
        roots = ("/", prefix, "/root", "/root_panel", "/content",
                 "/screen_content", prefix + "/safezone_screen_matrix/inner_matrix/"
                 "safezone_screen_panel/root_screen_panel")
        for root in roots:
            children = read(children_api, screen, root)
            if isinstance(children, (list, tuple)) and children:
                path = root
                break
        else:
            return {"root_not_found": True}
    else:
        children = read(children_api, screen, path.encode("utf-8"))

    if request.get("remove"):
        remove = getattr(gui, "remove_component", None)
        if not callable(remove):
            return {"remove_unsupported": True}
        parent, name = path.rsplit("/", 1)
        native_parent = (parent or "/").encode("utf-8")

        def matching_child(names):
            return any(text(child) in (name, path) for child in names if isinstance(child, STRING_TYPES))

        siblings = read(children_api, screen, native_parent)
        if not isinstance(siblings, (tuple, list)) or not matching_child(siblings):
            return {"missing_path": True}
        if remove(screen, path.encode("utf-8"), native_parent) is False:
            return {"remove_failed": True}
        remaining = read(children_api, screen, native_parent)
        if not isinstance(remaining, (tuple, list)) or matching_child(remaining):
            return {"remove_failed": True}
        return {"screen": screen_name, "path": path, "parent_path": parent or "/", "removed": True}

    if point is not None:
        size = read("get_client_ui_screen_size")
        if not size or not all(size):
            return {"miss": True}
        x, y = point[0] * size[0], point[1] * size[1]
        budget = [180]
        matches = []

        def visit(candidate, depth):
            if depth >= 16 or budget[0] <= 0:
                return
            budget[0] -= 1
            native = candidate.encode("utf-8")
            if read("get_visible", screen, native) in (False, 0):
                return
            origin = read("get_global_position", screen, native)
            extent = read("get_size", screen, native)
            inside = bool(origin and extent and origin[0] <= x < origin[0] + extent[0]
                          and origin[1] <= y < origin[1] + extent[1])
            if inside:
                layer = read("get_layer", screen, native) or 0
                matches.append((layer, depth, -budget[0], candidate))
            if not inside and read("get_clips_children", screen, native):
                return
            children = read(children_api, screen, native) or ()
            for name in reversed(children):
                if budget[0] <= 0:
                    break
                if not isinstance(name, STRING_TYPES):
                    continue
                name = text(name)
                if name.strip("/"):
                    visit(name if name.startswith("/") else candidate.rstrip("/") + "/" + name, depth + 1)

        visit(path, 0)
        if not matches:
            return {"miss": True}
        path = max(matches, key=lambda item: (item[0], item[1], -item[2]))[-1]
        children = read(children_api, screen, path.encode("utf-8"))

    native_path = path.encode("utf-8")
    control_type = read("get_control_def_type", screen, native_path)
    fields = (
        ("visible", "get_visible"),
        ("size", "get_size"), ("position", "get_position"),
        ("global_position", "get_global_position"), ("clips_children", "get_clips_children"),
        ("layer", "get_layer"), ("order", "get_order"),
        ("min_size", "get_min_size"), ("max_size", "get_max_size"),
        ("anchor_from", "get_anchor_from"), ("anchor_to", "get_anchor_to"),
        ("size_x", "get_size_x"), ("size_y", "get_size_y"),
        ("position_x", "get_position_x"), ("position_y", "get_position_y"),
    )
    extra_fields = {
        9: (("text", "get_text"), ("text_shadow", "get_text_shadow")),
        27: (("text", "get_text"), ("text_shadow", "get_text_shadow")),
        4: (("edit_text", "get_edit_text"),),
        7: (("clip_direction", "get_clip_direction"),),
        14: (("scroll_percent", "get_scroll_view_percent_value"),),
        16: (("slider_value", "get_slider_value"),),
        19: (("toggle_state", "get_toggle_state"),),
    }
    field_getters = fields + extra_fields.get(control_type, ())

    def read_properties():
        props = {"type": control_type} if isinstance(control_type, int) and control_type >= 0 else {}
        for key, getter in field_getters:
            value = read(getter, screen, native_path)
            if value is None:
                continue
            if isinstance(value, STRING_TYPES):
                # Windows 的 Python 2 会用两个单元保存部分字符，按 Unicode 字符截断。
                value = text(value)[:4096]
                if value and 0xd800 <= ord(value[-1]) <= 0xdbff:
                    value = value[:-1]
                value = value.encode("utf-32-le")[:8192].decode("utf-32-le")
            if key in EDITABLE_FIELDS and EDITABLE_FIELDS[key][0] == "bool":
                value = bool(value)
            props[key] = value
        return props

    properties = read_properties()
    # 部分客户端对不存在的控件也返回 32；有效未知类型仍有尺寸或子控件。
    if not children and "size" not in properties and properties.get("type") in (None, 31, 32):
        return {"missing_path": True}
    if request.get("edit"):
        field, value = request["edit"]
        _, setter, extra = EDITABLE_FIELDS[field]
        apply = getattr(gui, setter, None)
        if field not in properties or not callable(apply):
            return {"unsupported_property": True}
        if isinstance(value, TEXT_TYPE):
            value = value.encode("utf-8")
        elif isinstance(value, list):
            value = tuple(value)
        if apply(screen, native_path, value, *extra) is False:
            return {"edit_rejected": True}
        properties = read_properties()
    children = [text(child) for child in (children or ()) if isinstance(child, STRING_TYPES)]
    parent = path.rstrip("/")
    offset = request["offset"]
    end = offset + request["limit"]
    nodes = []
    for name in children[offset:end]:
        if not name.strip("/"):
            continue
        child_path = name if name.startswith("/") else parent + "/" + name
        child = {"name": name.rstrip("/").rsplit("/", 1)[-1], "path": child_path}
        if request["include_child_properties"]:
            native_child_path = child_path.encode("utf-8")
            child["type"] = read("get_control_def_type", screen, native_child_path)
            visible = read("get_visible", screen, native_child_path)
            child["visible"] = None if visible is None else bool(visible)
            child["has_children"] = bool(read(children_api, screen, native_child_path))
        nodes.append(child)
    result = {
        "screen": screen_name, "path": path, "properties": properties,
        "children": nodes,
        "child_count": len(children),
        "next_offset": end if end < len(children) else None,
        "can_remove": path != "/" and callable(getattr(gui, "remove_component", None)),
    }
    result["editable_properties"] = sorted(key for key in properties if key in EDITABLE_FIELDS
                                           and callable(getattr(gui, EDITABLE_FIELDS[key][1], None)))
    if point is not None:
        result["ui_size"] = size
    return result
