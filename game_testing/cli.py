"同一 EXE 的本地测试命令，复用菜单运行中的 MCP 会话"
from argparse import BooleanOptionalAction
from functools import partial
from http.client import HTTPConnection
import json
from pathlib import Path
from time import monotonic, sleep

from desktop_tools.local_mcp import PORT
from game_testing.map_source import check_local_map
from game_testing.ui_inspector import (
    EDITABLE_FIELDS, MAX_CHILDREN, POP_UI_TOOL, REMOVE_UI_TOOL, SET_UI_TOOL, TOOL_NAME as INSPECT_UI,
)
from performance.commands import CAPTURES, PERFORMANCE_ACTIONS, PERFORMANCE_RESULT, PERFORMANCE_STOP, PERFORMANCE_TARGETS
from work_library.library import STATE


def add_launch_source(parser):
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("project", nargs="?", metavar="PROJECT_ID")
    source.add_argument("--source", type=Path, help="本机地图 ZIP、MCWORLD 或文件夹路径")
    parser.add_argument("--debug", action=BooleanOptionalAction, default=None,
                        help="启用本地调试，默认开启")
    parser.add_argument("--cleanup", action=BooleanOptionalAction, default=True,
                        help="自动清理测试存档，默认开启")


def add_game_commands(commands):
    game = commands.add_parser("game", help="检查本地地图、启动和调试游戏测试")
    actions = game.add_subparsers(dest="game_command", required=True)
    check_map = actions.add_parser("check-map", help="检查地图 ZIP、MCWORLD 或文件夹，无需启动菜单")
    check_map.add_argument("path", type=Path)
    launch = actions.add_parser("launch", help="启动由菜单管理的游戏测试")
    add_launch_source(launch)
    launch.add_argument("--addon", action="append", default=[], metavar="PROJECT_ID",
                        help="地图或附加包测试额外加载的附加包 ID，可重复使用")
    launch.add_argument("--player", default="Developer")
    launch.add_argument("--world-options", type=Path)
    actions.add_parser("list", help="列出菜单管理的游戏测试")
    actions.add_parser("current", help="显示当前正在运行的最近测试")
    definitions = (
        ("log", "read_game_test_log", "读取游戏或调试日志", False),
        ("hot-reload", "hot_reload_game_python", "同步 Python 改动并热更双端脚本", False),
        ("reload", "reload_game_world", "同步行为包和资源包后重载测试世界", False),
        ("reload-json-ui", "reload_json_ui", "在 UI 初始化完成后同步并重载 JSON UI", False),
        ("inspect-json-ui", INSPECT_UI, "查询运行中的 JSON UI 界面或控件", False),
        ("set-json-ui", SET_UI_TOOL, "修改运行中的 JSON UI 控件属性", False),
        ("pop-top-ui", POP_UI_TOOL, "通过 PopTopUI 弹出当前栈顶 UI", False),
        ("remove-ui-control", REMOVE_UI_TOOL, "删除运行中的 JSON UI 控件及其子控件", False),
        ("join", "start_local_game", "加入本地存档，用 game current 查看加载进度", False),
        ("leave-world", "quit_local_game", "退出当前存档并保留游戏进程", False),
        ("reload-materials", "reload_materials", "同步资源包并重载客户端材质", False),
        ("reload-shaders", "reload_shaders", "同步资源包并重载客户端 Shader", False),
        ("exec", "execute_game_python", "执行 Python 2.7 代码，已提供本端 clientApi 或 serverApi", True),
        ("exec-file", "execute_game_python_file", "执行本地 .py 文件", True),
        ("listen", "listen_event", "注册事件监听", True),
        ("unlisten", "unlisten_event", "取消单个或本端所有事件监听", True),
        ("listeners", "list_event_listeners", "列出已注册事件监听", True),
        ("event-log", "get_event_log", "读取捕获的事件记录", True),
        ("result", "get_game_test_result", "查询某次调试请求的结果", False),
    )
    for command, tool, help_text, has_side in definitions:
        parser = actions.add_parser(command, help=help_text)
        parser.set_defaults(game_tool=tool)
        parser.add_argument("--session", dest="session_id", help="指定会话 ID，默认最近运行中的会话")
        if has_side:
            parser.add_argument("--side", choices=("client", "server"), default="client")
        if command in ("listen", "unlisten", "event-log"):
            parser.add_argument("event_name", **({"nargs": "?"} if command != "listen" else {}))
            parser.add_argument("--namespace", default="Minecraft")
            parser.add_argument("--system", dest="system_name", default="Engine")
        if command == "listen":
            parser.add_argument("--callback-code", default="")
        elif command == "event-log":
            parser.add_argument("--after", type=int, default=0)
            parser.add_argument("--limit", type=int, default=16)
        elif command == "log":
            parser.add_argument("--source", choices=("game", "debug"), default="game")
            parser.add_argument("--limit", type=int, default=100)
            filters = parser.add_mutually_exclusive_group()
            filters.add_argument("--python-only", action="store_true")
            filters.add_argument("--python-json-only", action="store_true")
        elif command == "exec":
            parser.add_argument("code")
        elif command == "exec-file":
            parser.add_argument("path", type=Path)
        elif command == "inspect-json-ui":
            parser.add_argument("--screen", help="游戏运行时的界面全名")
            parser.add_argument("--path", help="控件运行时路径")
            parser.add_argument("--offset", type=int, default=0)
            parser.add_argument("--limit", type=int, default=MAX_CHILDREN)
        elif command in ("set-json-ui", "remove-ui-control"):
            parser.add_argument("--screen", required=True, help="游戏运行时的界面全名")
            parser.add_argument("--path", required=True, help="控件运行时路径")
            if command == "set-json-ui":
                parser.add_argument("property", choices=EDITABLE_FIELDS, help="属性名")
                parser.add_argument("value", type=json.loads, help="JSON 值，例如 false 或 [20,40]")
        elif command == "join":
            parser.add_argument("--level-id", help="存档文件夹 ID，默认原测试存档")
        elif command == "result":
            parser.add_argument("request_id")
        if command in ("exec", "exec-file"):
            parser.add_argument("--capture-output", action="store_true", help="返回本次代码输出文本和按行数组")

    targets = actions.add_parser("perf-targets", help="列出性能采样可用的测试会话和本机游戏")
    targets.set_defaults(game_tool=PERFORMANCE_TARGETS)
    for command, tool, help_text in (
        ("perf-functions", "capture_game_functions", "采样 Tracy 函数耗时"),
        ("perf-fps", "sample_game_fps", "采样游戏 FPS"),
    ):
        parser = actions.add_parser(command, help=help_text)
        parser.set_defaults(game_tool=tool)
        target = parser.add_mutually_exclusive_group()
        target.add_argument("--session", dest="session_id")
        target.add_argument("--pid", type=int)
        parser.add_argument("--seconds", type=int, default=5, help="采样时长，1–60 秒")
        if command == "perf-functions":
            add_performance_result_options(parser)
    result = actions.add_parser("perf-result", help="查看性能采样结果或和基准采样对比")
    result.set_defaults(game_tool=PERFORMANCE_RESULT)
    result.add_argument("request_id")
    add_performance_result_options(result)
    stop = actions.add_parser("perf-stop", help="停止性能采样")
    stop.set_defaults(game_tool=PERFORMANCE_STOP)
    stop.add_argument("request_id")


def add_performance_result_options(parser):
    parser.add_argument("--limit", type=int, default=30, help="最多输出的函数行数，1–500")
    parser.add_argument("--query", default="", help="按函数名称或源码路径筛选")
    parser.add_argument("--baseline", dest="baseline_id", help="基准函数采样的请求 ID")


def call_menu_tool(token, name, arguments, *, port=PORT):
    connection = HTTPConnection("127.0.0.1", port, timeout=120 if name == "launch_game_test" else 8)
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": name, "arguments": arguments}}).encode("utf-8")
    try:
        connection.request("POST", "/mcp", payload, {"Content-Type": "application/json",
                                                    "Authorization": "Bearer " + token})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"菜单 MCP 返回 HTTP {response.status}，请确认菜单已打开并已启用 MCP")
        reply = json.loads(response.read())
    except OSError as error:
        raise ValueError("无法连接菜单 MCP，请打开菜单并启用本机 MCP") from error
    finally:
        connection.close()
    if "error" in reply:
        raise ValueError(reply["error"]["message"])
    result = reply["result"]
    text = result["content"][0]["text"]
    if result.get("isError"):
        raise ValueError(text)
    return json.loads(text)


def run_game_command(args):
    if args.game_command == "check-map":
        return check_local_map(args.path)
    try:
        settings = json.loads(STATE.with_name("mcp.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError("请先打开菜单并启用本机 MCP") from error
    token = settings.get("token") if isinstance(settings, dict) else None
    if not isinstance(token, str) or not token or not settings.get("enabled", True):
        raise ValueError("请先打开菜单并启用本机 MCP")
    port = settings.get("port", PORT)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("菜单的 MCP 端口无效，请在连接配置中修改")
    request = partial(call_menu_tool, token, port=port)
    if args.game_command == "launch":
        options = json.loads(args.world_options.read_text(encoding="utf-8-sig")) if args.world_options else None
        target = {"source": str(args.source.absolute())} if args.source is not None else {"id": args.project}
        arguments = dict(target, addon_ids=args.addon, player=args.player, world_options=options)
        if args.debug is not None:
            arguments["debug"] = args.debug
        if not args.cleanup:
            arguments["cleanup"] = False
        return request("launch_game_test", arguments)
    if args.game_command in ("list", "current"):
        name = "list_game_tests" if args.game_command == "list" else "get_current_game_test"
        return request(name, {})
    arguments = {key: value for key, value in vars(args).items()
                 if key not in ("download", "command", "game_command", "game_tool") and value is not None}
    if args.game_tool in PERFORMANCE_ACTIONS:
        return run_performance_command(request, args.game_tool, arguments)
    if "session_id" not in arguments:
        current = request("get_current_game_test", {})
        if current is None:
            raise ValueError("没有正在运行的测试，请启动测试或指定 --session")
        arguments["session_id"] = current["session_id"]
    if args.game_command == "exec-file":
        arguments["path"] = str(args.path.absolute())
    reply = request(args.game_tool, arguments)
    if args.game_command == "result":
        return reply
    deadline = monotonic() + 3
    while isinstance(reply, dict) and reply.get("status") == "submitted" and monotonic() < deadline:
        sleep(0.15)
        outcome = request("get_game_test_result", {"session_id": arguments["session_id"], "request_id": reply["request_id"]})
        reply.update(outcome)
    return reply


def run_performance_command(request, tool, arguments):
    if tool not in CAPTURES:
        return request(tool, arguments)
    result_options = {key: arguments.pop(key) for key in ("limit", "query", "baseline_id") if key in arguments}
    limit = result_options.get("limit", 30)
    if not 1 <= limit <= 500:
        raise ValueError("--limit 应为 1–500 的整数")
    reply = request(tool, arguments)
    query = {"request_id": reply["request_id"]}
    deadline = monotonic() + 270
    try:
        while reply["status"] == "running" and monotonic() < deadline:
            sleep(0.35)
            reply = request(PERFORMANCE_RESULT, query)
    except KeyboardInterrupt:
        request(PERFORMANCE_STOP, query)
        raise ValueError("已请求停止性能采样") from None
    if reply["status"] == "running":
        raise ValueError(f"等待采样超时，可用 game perf-result {query['request_id']} 查询")
    if reply["status"] == "completed" and result_options:
        return request(PERFORMANCE_RESULT, {**query, **result_options})
    return reply
