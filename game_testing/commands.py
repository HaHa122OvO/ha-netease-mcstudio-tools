"菜单 MCP 与命令行共用的本地游戏调试操作"
from base64 import b64encode
from pathlib import Path

from game_testing.debug import RENDER_RELOADS, UI_RELOAD, WORLD_ACTIONS, WORLD_SIDE
from game_testing.log import read_session_log
from game_testing.ui_reload import reload_game_ui

FILE_LIMIT = 128 * 1024
SESSION = {"type": "string"}
SIDE = {"enum": ["client", "server"]}
CAPTURE_OUTPUT = {"type": "boolean", "default": False,
                  "description": "执行结果包含本次标准输出和错误输出的 output 文本、output_lines 数组及截断标记"}
EVENT_NAME = {"type": "string", "minLength": 1, "maxLength": 128}
EVENT_FIELDS = {
    "namespace": {**EVENT_NAME, "default": "Minecraft"},
    "system_name": {**EVENT_NAME, "default": "Engine"},
    "event_name": EVENT_NAME,
}
EVENT_ACTIONS = ("listen_event", "unlisten_event", "list_event_listeners", "get_event_log")
GAME_TEST_ACTIONS = {
    "read_game_test_log", "hot_reload_game_python", "reload_game_world", "execute_game_python",
    "execute_game_python_file", "get_game_test_result", UI_RELOAD, *EVENT_ACTIONS, *RENDER_RELOADS, *WORLD_ACTIONS,
}


def game_tool(name, description, fields, required=(), read_only=False):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": {"session_id": SESSION, **fields},
                            "required": ["session_id", *required]},
            "annotations": {"readOnlyHint": read_only}}


EXTRA_GAME_TOOLS = (
    game_tool("start_local_game", "让已退出存档的本地测试客户端加入本地存档，保留当前游戏进程",
              {"level_id": {"type": "string", "description": "存档文件夹 ID，省略时加入原测试存档"}}),
    game_tool("quit_local_game", "退出当前存档并返回游戏界面，保留当前游戏进程", {}),
    game_tool(UI_RELOAD, "同步本地测试副本的 UI JSON，重载后恢复模组界面，并报告恢复结果", {}),
    *(game_tool(action, f"同步资源包后在本地测试客户端{label}", {}) for action, label in RENDER_RELOADS.items()),
    game_tool("execute_game_python_file", "在本地测试游戏里执行菜单所在机器上的 Python 2.7 文件，支持源码编码声明，最大 128 KiB",
              {"side": SIDE, "path": {"type": "string"}, "capture_output": CAPTURE_OUTPUT}, ("side", "path")),
    game_tool("listen_event", "在指定测试端注册事件监听，记录事件参数，可选 callback_code 以 args 为入参并记录输出",
              {"side": SIDE, **EVENT_FIELDS, "callback_code": {"type": "string", "maxLength": 8192}},
              ("side", "event_name")),
    game_tool("unlisten_event", "取消指定事件的监听，不提供 event_name 时清除这一端所有工具注册的监听",
              {"side": SIDE, **EVENT_FIELDS}, ("side",)),
    game_tool("list_event_listeners", "列出这一端已注册的调试监听",
              {"side": SIDE}, ("side",), read_only=True),
    game_tool("get_event_log", "读取这一端缓冲的事件记录，可按事件筛选。分页时将 next_after 作为下次的 after",
              {"side": SIDE, **EVENT_FIELDS, "limit": {"type": "integer", "minimum": 1, "maximum": 16, "default": 16},
               "after": {"type": "integer", "minimum": 0, "default": 0}}, ("side",), read_only=True),
    game_tool("get_game_test_result", "按 request_id 获取调试请求的执行结果及结构化数据",
              {"request_id": {"type": "string"}}, ("request_id",), read_only=True),
)


def local_python_file(value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("请提供菜单所在电脑上的绝对 .py 文件路径")
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith("\\\\") or path.suffix.lower() != ".py":
        raise ValueError("请提供本机磁盘上的绝对 .py 文件路径")
    path = path.resolve(strict=True)
    if path.drive.startswith("\\\\") or not path.is_file() or path.suffix.lower() != ".py":
        raise ValueError("路径必须指向本机磁盘上的 .py 文件")
    with path.open("rb") as source:
        data = source.read(FILE_LIMIT + 1)
    if len(data) > FILE_LIMIT:
        raise ValueError("测试文件最多 128 KiB")
    if not data.strip():
        raise ValueError("Python 文件为空")
    return {"filename": str(path), "source": b64encode(data).decode("ascii")}


def event_options(name, args):
    options = {key: args.get(key, default) for key, default in (
        ("namespace", "Minecraft"), ("system_name", "Engine"), ("event_name", None))}
    for key, value in options.items():
        if key == "event_name" and value is None and name != "listen_event":
            continue
        if not isinstance(value, str) or not value.strip() or len(value) > 128 or "\x00" in value:
            raise ValueError(f"{key} 应为 1 到 128 个字符")
    if name == "listen_event":
        callback = args.get("callback_code", "")
        if not isinstance(callback, str) or len(callback.encode("utf-8")) > 8192:
            raise ValueError("事件回调代码最多 8 KiB")
        options["callback_code"] = callback
    if name == "get_event_log":
        after, limit = args.get("after", 0), args.get("limit", 16)
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 16:
            raise ValueError("after 要求非负整数，limit 要求 1 到 16")
        options.update(after=after, limit=limit)
    return options


def run_game_test_action(session, name, args, *, closing=False):
    if name == "read_game_test_log":
        return read_session_log(session, args.get("source", "game"), args.get("limit", 100),
                                args.get("python_json_only", False), args.get("python_only", False))
    if name == "get_game_test_result":
        request_id = args.get("request_id")
        if session.debug is None or not isinstance(request_id, str) or not request_id:
            raise ValueError("请提供已启用调试的会话和 request_id")
        return session.debug.get_reply(request_id)
    if closing or session.exit_state == "closing":
        raise ValueError("测试会话正在退出")
    if session.debug is None or session.process.poll() is not None:
        raise ValueError("请先启动仍在运行且已启用本地调试的测试会话")
    if name == UI_RELOAD:
        return reload_game_ui(session)
    side, code, options = "client", "", {}
    if name in ("hot_reload_game_python", "reload_game_world"):
        action = "reload" if name == "hot_reload_game_python" else "restart"
    elif name in WORLD_ACTIONS:
        side, action = WORLD_SIDE, name
        if name == "start_local_game" and "level_id" in args:
            options["level_id"] = args["level_id"]
    elif name in RENDER_RELOADS:
        action = name
    else:
        side = args.get("side")
        if side not in ("client", "server"):
            raise ValueError("请选择 client 或 server")
        if name == "execute_game_python":
            action, code = "execute", args.get("code")
            if not isinstance(code, str) or not code.strip():
                raise ValueError("请提交 Python 代码")
        elif name == "execute_game_python_file":
            action, options = "execute_file", local_python_file(args.get("path"))
        elif name in EVENT_ACTIONS:
            action, options = name, event_options(name, args)
        else:
            raise ValueError("未知的调试命令")
    capture_output = False
    if action in ("execute", "execute_file"):
        capture_output = args.get("capture_output", False)
        if type(capture_output) is not bool:
            raise ValueError("capture_output 应为布尔值")
        if capture_output:
            options["capture_output"] = True
    request_id = session.debug.send(side, action, code, **options)
    reply = {"status": "submitted", "request_id": request_id}
    if capture_output or action in (*EVENT_ACTIONS, "execute_file", "reload", *RENDER_RELOADS):
        reply = session.debug.get_reply(request_id, wait=2.5)
    return {"id": session.world.name, "side": "both" if action == "reload" else side,
            "debug_log": str(session.path.with_suffix(".debug.log")), **reply}
