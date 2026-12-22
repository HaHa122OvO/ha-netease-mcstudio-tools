"读取和修改本地测试客户端的运行时 JSON UI。"
from base64 import b64encode
import json
from math import isfinite

from game_testing.debug import require_ui_initialized


MAX_CHILDREN = 32
MAX_PATH = 1024
TOOL_NAME = "inspect_game_json_ui"
SET_UI_TOOL = "set_game_json_ui_property"
POP_UI_TOOL = "pop_game_top_ui"
REMOVE_UI_TOOL = "remove_game_json_ui_control"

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
    if not isinstance(field, str) or field not in EDITABLE_FIELDS:
        raise ValueError("此属性不支持在运行时修改")
    kind = EDITABLE_FIELDS[field][0]
    if kind == "bool":
        if type(value) is not bool:
            raise ValueError("属性值应为 true 或 false")
    elif kind == "int":
        if type(value) is not int or not -(2**31) <= value < 2**31:
            raise ValueError("属性值应为 32 位整数")
    elif kind == "str":
        if not isinstance(value, str) or len(value) > 2048 or "\x00" in value:
            raise ValueError("请输入最多 2048 字符的文本")
    elif not isinstance(value, (tuple, list)) or len(value) != 2 or not all(
            type(axis) in (int, float) and abs(axis) <= 3.4e38 and isfinite(axis)
            and (kind != "size" or axis >= 0) for axis in value):
        raise ValueError("请输入两个非负尺寸值，例如 [40, 80]" if kind == "size" else
                         "请输入两个坐标值，例如 [10, -20]")


# 单次查询只读一个节点及一页子控件，更新也在同一客户端调用中读回。
_PROBE = r"""
import json
from base64 import b64decode

def _read_ui(request):
    if request.get("pop_top"):
        import mod.client.extraClientApi as clientApi
        previous_top = clientApi.GetTopUI()
        if previous_top in (None, "", "-1", -1):
            return {"no_active_screen": True}
        if isinstance(previous_top, str):
            previous_top = previous_top.decode("utf-8", "replace")
        return {"success": bool(clientApi.PopTopUI()), "previous_top": previous_top}

    try:
        import gui
    except ImportError:
        import minecraft.gui as gui

    def read(name, *args):
        getter = getattr(gui, name, None)
        if getter is not None:
            try:
                return getter(*args)
            except (RuntimeError, ValueError, TypeError, KeyError, AttributeError):
                return None

    def text(value):
        if isinstance(value, str):
            try:
                return value.decode("utf-8")
            except UnicodeDecodeError:
                return value.decode("gb18030", "replace")
        return value

    list_screens = getattr(gui, "get_all_screen_fullnames", None)
    if list_screens is None:
        raise RuntimeError("get_all_screen_fullnames is not available")
    screens = sorted(set(text(screen) for screen in (list_screens() or ()) if isinstance(screen, basestring)))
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
            return any(text(child) in (name, path) for child in names if isinstance(child, basestring))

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
                if not isinstance(name, basestring):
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
            if isinstance(value, basestring):
                # Windows 的 Python 2 会用两个单元保存部分字符，按 Unicode 字符截断。
                value = text(value)[:4096]
                if value and 0xd800 <= ord(value[-1]) <= 0xdbff:
                    value = value[:-1]
                value = value.encode("utf-32-le")[:8192].decode("utf-32-le")
            if request["edit_kinds"].get(key) == "bool":
                value = bool(value)
            props[key] = value
        return props

    properties = read_properties()
    # 部分客户端对不存在的控件也返回 32；有效未知类型仍有尺寸或子控件。
    if not children and "size" not in properties and properties.get("type") in (None, 31, 32):
        return {"missing_path": True}
    if request.get("edit"):
        field, value, setter, extra = request["edit"]
        apply = getattr(gui, setter, None)
        if field not in properties or not callable(apply):
            return {"unsupported_property": True}
        if isinstance(value, unicode):
            value = value.encode("utf-8")
        elif isinstance(value, list):
            value = tuple(value)
        if apply(screen, native_path, value, *extra) is False:
            return {"edit_rejected": True}
        properties = read_properties()
    children = [text(child) for child in (children or ()) if isinstance(child, basestring)]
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
    result["editable_properties"] = sorted(key for key in properties
                                           if callable(getattr(gui, request["setters"].get(key, ""), None)))
    if point is not None:
        result["ui_size"] = size
    return result
"""


def _probe_code(screen, path, offset, limit, include_child_properties=False, point=None, edit=None, pop_top=False,
                remove=False):
    options = {"screen": screen, "path": path, "offset": offset, "limit": limit,
               "include_child_properties": include_child_properties, "point": point,
               "edit": edit, "pop_top": pop_top, "remove": remove,
               "edit_kinds": {key: spec[0] for key, spec in EDITABLE_FIELDS.items()},
               "setters": {key: spec[1] for key, spec in EDITABLE_FIELDS.items()}}
    data = b64encode(json.dumps(options, ensure_ascii=False).encode("utf-8"))
    source = _PROBE + f"\nprint(json.dumps(_read_ui(json.loads(b64decode({data!r}))), ensure_ascii=True))\n"
    # 用独立名字空间执行固定操作，参数经 JSON 解包后传给客户端 API。
    return f"exec {source.encode('utf-8')!r} in {{}}"


def inspect_game_ui(session, *, screen=None, path=None, offset=0, limit=MAX_CHILDREN,
                    include_child_properties=False, point=None, edit=None, pop_top=False, remove=False):
    """查询或修改当前测试客户端的 UI。"""
    require_ui_initialized(session)
    if screen is not None and (
            not isinstance(screen, str) or not screen.strip() or len(screen) > 256 or "\x00" in screen):
        raise ValueError("请输入游戏中已加载的界面全名")
    if path is not None and (screen is None or not isinstance(path, str) or not path.startswith("/")
                             or len(path) > MAX_PATH or "\x00" in path):
        raise ValueError("控件路径应为以 / 开头的运行时路径，并指定界面")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= MAX_CHILDREN:
        raise ValueError(f"offset 必须为非负整数，limit 应为 1 到 {MAX_CHILDREN}")
    if point is not None and (screen is not None or len(point) != 2 or not all(0 <= v < 1 for v in point)):
        raise ValueError("游戏点选坐标无效")
    if remove and (path is None or path.endswith("/") or edit is not None or pop_top):
        raise ValueError("请选择要删除的控件。整个界面可用「弹出栈顶 UI」关闭")
    change = None
    if edit is not None:
        if path is None or point is not None:
            raise ValueError("修改属性时需要指定界面全名和控件路径")
        field, value = edit
        validate_property(field, value)
        _, setter, extra = EDITABLE_FIELDS[field]
        change = field, value, setter, extra
    command = _probe_code(screen, path, offset, limit, include_child_properties, point, change, pop_top, remove)
    request_id = session.debug.send("client", "execute", command, capture_output=True, quiet=True)
    result = session.debug.get_reply(request_id, wait=5)
    if result.get("status") == "submitted":
        raise ValueError("游戏客户端未及时返回 UI 数据，请刷新后确认最新状态")
    if not result.get("success"):
        details = str(result.get("message") or "").splitlines()
        detail = f" · {details[-1]}" if details else ""
        failure = ("无法弹出栈顶 UI" if pop_top else "无法删除游戏控件" if remove else
                   "无法修改游戏 UI" if edit is not None else "无法读取游戏 UI")
        raise ValueError(failure + detail)
    if result.get("output_truncated"):
        raise ValueError("客户端返回的数据过长，请缩小查询范围")
    try:
        data = json.loads(result["output"])
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("客户端没有返回可读取的 UI 数据") from error
    if not isinstance(data, dict):
        raise ValueError("客户端没有返回可读取的 UI 数据")
    if data.get("missing_screen"):
        raise ValueError("该界面已关闭或未加载，请刷新界面列表")
    if data.get("root_not_found"):
        raise ValueError("未找到可展开的根控件，请输入具体控件路径")
    if data.get("missing_path"):
        raise ValueError("当前游戏界面未找到此控件，请检查控件路径")
    if data.get("unsupported_property"):
        raise ValueError("当前控件或游戏版本不支持修改此属性")
    if data.get("edit_rejected"):
        raise ValueError("游戏拒绝了这次属性修改")
    if data.get("remove_unsupported"):
        raise ValueError("当前游戏版本不支持删除控件")
    if data.get("remove_failed"):
        raise ValueError("游戏未确认删除，请刷新界面查看当前状态")
    if pop_top:
        if data.get("no_active_screen"):
            raise ValueError("当前栈顶没有 UI")
        if not data.get("success"):
            raise ValueError("游戏未能弹出当前栈顶 UI")
    return data
