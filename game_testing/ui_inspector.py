"""将 JSON UI 调试参数交给本地测试客户端。"""
from game_test_assets.debug_bridge.ha_local_test_debug.runtime_ui import (
    EDITABLE_FIELDS, MAX_CHILDREN, MAX_PATH, validate_property, validate_request,
)
from game_testing.debug import UI_INSPECT_ACTION, require_ui_initialized


TOOL_NAME = "inspect_game_json_ui"
SET_UI_TOOL = "set_game_json_ui_property"
POP_UI_TOOL = "pop_game_top_ui"
REMOVE_UI_TOOL = "remove_game_json_ui_control"


def inspect_game_ui(session, *, screen=None, path=None, offset=0, limit=MAX_CHILDREN,
                    include_child_properties=False, point=None, edit=None, pop_top=False, remove=False):
    """查询或修改当前测试客户端的 UI。"""
    require_ui_initialized(session)
    options = {"screen": screen, "path": path, "offset": offset, "limit": limit,
               "include_child_properties": include_child_properties, "point": point, "edit": edit,
               "pop_top": pop_top, "remove": remove}
    validate_request(options)
    request_id = session.debug.send("client", UI_INSPECT_ACTION, quiet=True, **options)
    result = session.debug.get_reply(request_id, wait=5)
    if result.get("status") == "submitted":
        raise ValueError("游戏客户端未及时返回 UI 数据，请刷新后确认最新状态")
    if not result.get("success"):
        details = str(result.get("message") or "").splitlines()
        detail = f" · {details[-1]}" if details else ""
        failure = ("无法弹出栈顶 UI" if pop_top else "无法删除游戏控件" if remove else
                   "无法修改游戏 UI" if edit is not None else "无法读取游戏 UI")
        raise ValueError(failure + detail)
    if result.get("ui_result_truncated"):
        raise ValueError("客户端返回的数据过长，请缩小查询范围")
    data = result.get("data")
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
