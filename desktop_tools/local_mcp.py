"本机 Streamable HTTP MCP 服务"
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from base64 import b64encode
import hmac
import json
from pathlib import Path
import secrets
import threading
from time import monotonic

from creator_platform.mcp import PORTAL_SCHEMAS, PORTAL_TOOLS, call_portal_tool
from game_testing.map_source import check_local_map
from game_testing.options import DEFAULT_LOCAL_DEBUG, WORLD_OPTIONS_SCHEMA
from game_testing.commands import CAPTURE_OUTPUT, EXTRA_GAME_TOOLS, GAME_TEST_ACTIONS
from performance.commands import PERFORMANCE_ACTIONS, PERFORMANCE_TOOLS
from desktop_tools.python_test import execute_local_python
from work_library.python_packages import complete_python_packages
from work_library.project_commands import PROJECT_TOOLS, PROJECT_TOOL_NAMES
from desktop_tools.project_file_backup import backup_project_file, list_project_file_backups, restore_project_file
from desktop_tools.project_files import list_project_file_categories, list_project_files, project_text, write_project_text
from desktop_tools.structure_tools import MCP_TOOLS as STRUCTURE_TOOL_NAMES, TOOLS as STRUCTURE_TOOLS, invoke as call_structure_tool
from desktop_tools.json_ui_images import NAME as JSON_UI_RENDER, TOOL as JSON_UI_TOOL, render_json_ui
from desktop_tools.model_tools import CATALOG as MODEL_TOOLS, ENTITY_BATCH, TOOLS as MODEL_SCHEMAS, invoke as call_model_tool
from desktop_tools.pylint_check import DEFAULT_TIMEOUT as PYLINT_TIMEOUT, MCP_NAME as PYLINT_CHECK, MCP_TOOL as PYLINT_TOOL, check_python

PORT = 8765
VERSION = "2025-06-18"
SESSION_IDLE_SECONDS = 15 * 60
POSITION_SCHEMA = {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 3, "maxItems": 3,
                   "description": "仅结构文件适用。局部坐标 [x, y, z]，指定时只处理该方块的方块实体 NBT"}
STRUCTURE_PATH = {"id": {"type": "string"}, "path": {"type": "string"}}

PROJECT_FILE_TOOLS = (
    {"name": "backup_project_file", "description": "按原始字节备份作品内指定文件，支持结构、贴图、脚本和其他文件。返回备份 ID 和 ZIP 路径",
     "inputSchema": {"type": "object", "properties": {**STRUCTURE_PATH, "revision": {"type": "string"}},
                     "required": ["id", "path"], "additionalProperties": False},
     "annotations": {"destructiveHint": False}},
    {"name": "list_project_file_backups", "description": "查询当前作品的文件备份，可按作品内相对路径筛选",
     "inputSchema": {"type": "object", "properties": {**STRUCTURE_PATH,
                     "limit": {"type": "integer", "minimum": 1, "maximum": 500}},
                     "required": ["id"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True}},
    {"name": "restore_project_file", "description": "按备份 ID 还原当前作品的文件。覆盖前自动备份现有版本，dry_run 仅预览",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "backup_id": {"type": "string"},
                     "revision": {"type": "string"}, "dry_run": {"type": "boolean", "default": False}},
                     "required": ["id", "backup_id"], "additionalProperties": False},
     "annotations": {"destructiveHint": True}},
    {"name": "complete_python_packages", "description": "补全作品行为包中缺失的 __init__.py，已有文件保留，可用 preview 只列出缺失文件",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "preview": {"type": "boolean"}},
                     "required": ["id"]}, "annotations": {"idempotentHint": True, "destructiveHint": False}},
    {"name": "list_project_file_categories", "description": "查看当前作品实际包含的可编辑游戏文件分类和数量",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "list_project_files", "description": "列出行为包与资源包中的游戏文件，可用分类名称或 kind 筛选。包括结构、实体、物品、方块、动画、脚本等",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"},
                     "kind": {"type": "string", "description": "示例 structure、entities、方块。可先调用 list_project_file_categories"}},
                     "required": ["id"]}, "annotations": {"readOnlyHint": True}},
    {"name": "read_project_file", "description": "按作品相对路径读取游戏文件。结构返回 SNBT，可传 position 仅读取单个方块实体，支持字符分页",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "path": {"type": "string"},
                     "position": POSITION_SCHEMA, "offset": {"type": "integer", "minimum": 0},
                     "limit": {"type": "integer", "minimum": 1, "maximum": 262144}}, "required": ["id", "path"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "write_project_file", "description": "校验后写回现有游戏文件。结构可用 position 单独编辑方块实体，提供 find 时只替换唯一匹配",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "path": {"type": "string"},
                     "position": POSITION_SCHEMA, "revision": {"type": "string"}, "find": {"type": "string"},
                     "text": {"type": "string"}}, "required": ["id", "path", "text"]}},
)
PROJECT_FILE_NAMES = {tool["name"] for tool in PROJECT_FILE_TOOLS}
TOOLS = (
    {"name": "execute_local_python", "description": "在菜单内置的 Python 中运行本机脚本，返回输出和退出状态。提供代码或本地绝对 .py 路径，无需启动游戏",
     "inputSchema": {"type": "object", "properties": {"code": {"type": "string", "maxLength": 32768},
                     "path": {"type": "string"}, "timeout": {"type": "integer", "minimum": 1, "maximum": 120, "default": 20},
                     "capture_output": CAPTURE_OUTPUT},
                     "oneOf": [{"required": ["code"]}, {"required": ["path"]}]}},
    {"name": "list_projects", "description": "按名称或 ID 搜索作品库",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}},
     "annotations": {"readOnlyHint": True}},
    {"name": "get_project", "description": "查看作品类型、更新时间和目录",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "preview_export", "description": "预览作品导出范围及 Python 文件清理数量",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "packs_only": {"type": "boolean"}},
                     "required": ["id"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "check_local_map", "description": "按游戏测试的规则检查本机地图 ZIP、MCWORLD 或文件夹",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "本机地图压缩包或文件夹的绝对路径"}},
         "required": ["path"], "additionalProperties": False},
     "annotations": {"readOnlyHint": True}},
    {"name": "launch_game_test", "description": "按作品 ID 或本机地图路径启动网易版独立测试，外部地图无需导入作品库",
     "inputSchema": {"type": "object", "properties": {"id": {"type": "string"},
                     "source": {"type": "string", "description": "地图 ZIP、MCWORLD 或文件夹的本机绝对路径"},
                     "addon_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 16},
                     "player": {"type": "string", "maxLength": 64},
                     "debug": {"type": "boolean", "default": DEFAULT_LOCAL_DEBUG, "description": "是否开启本地调试"},
                     "cleanup": {"type": "boolean", "default": True, "description": "自动清理测试存档，关闭则保留"},
                     "world_options": WORLD_OPTIONS_SCHEMA}, "oneOf": [{"required": ["id"]}, {"required": ["source"]}]}},
    {"name": "list_game_tests", "description": "查询本工具界面与 MCP 启动的测试会话及日志路径",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
    {"name": "get_current_game_test", "description": "返回当前游戏测试的会话 ID、加载进度、UI 初始化状态和日志路径。没有运行中的会话时返回 null",
     "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
    {"name": "read_game_test_log", "description": "读取测试会话最近的游戏日志或调试执行结果",
     "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"},
                     "source": {"enum": ["game", "debug"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                     "python_json_only": {"type": "boolean"}, "python_only": {"type": "boolean"}},
                     "required": ["session_id"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "hot_reload_game_python", "description": "同步 Python 改动并热更客户端和服务端对应脚本，返回两端结果",
     "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}}, "required": ["session_id"]}},
    {"name": "reload_game_world", "description": "同步当前测试的行为包和资源包后，重新加载测试存档",
     "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}}, "required": ["session_id"]}},
    {"name": "execute_game_python", "description": "在已开启调试的本地测试会话中运行 Python 2.7 代码",
     "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"},
                     "side": {"enum": ["client", "server"]}, "code": {"type": "string", "maxLength": 32768},
                     "capture_output": CAPTURE_OUTPUT},
                     "required": ["session_id", "side", "code"]}},
) + (JSON_UI_TOOL, PYLINT_TOOL) + MODEL_SCHEMAS + STRUCTURE_TOOLS + PROJECT_FILE_TOOLS + PROJECT_TOOLS + EXTRA_GAME_TOOLS + PERFORMANCE_TOOLS + PORTAL_TOOLS


def project_info(project):
    return {"id": project.folder.name, "name": project.name, "kind": project.kind,
            "updated": project.updated.isoformat(), "path": str(project.folder)}


class McpSessions:
    def __init__(self):
        self.lock = threading.Lock()
        self.deadlines = {}

    def create(self):
        identifier = secrets.token_urlsafe(24)
        with self.lock:
            self.deadlines[identifier] = monotonic() + SESSION_IDLE_SECONDS
        return identifier

    def update(self, identifier, *, close=False):
        with self.lock:
            now = monotonic()
            deadline = self.deadlines.pop(identifier, 0)
            if deadline <= now:
                return False
            if not close:
                self.deadlines[identifier] = now + SESSION_IDLE_SECONDS
            return True

    def count(self):
        with self.lock:
            now = monotonic()
            for identifier in [key for key, deadline in self.deadlines.items() if deadline <= now]:
                del self.deadlines[identifier]
            return len(self.deadlines)

    def clear(self):
        with self.lock:
            self.deadlines.clear()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, payload=None, *, session_id=None):
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if session_id:
            self.send_header("Mcp-Session-Id", session_id)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def authorized(self):
        if self.path != "/mcp":
            self.reply(404)
            return False
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}") or "Origin" in self.headers:
            self.reply(403)
            return False
        auth = self.headers.get("Authorization", "").encode("utf-8")
        if not hmac.compare_digest(auth, ("Bearer " + self.server.access_token).encode("ascii")):
            self.reply(401)
            return False
        version = self.headers.get("MCP-Protocol-Version")
        if version and version not in (VERSION, "2025-03-26"):
            self.reply(400)
            return False
        return True

    def do_GET(self):
        if self.authorized() and self.valid_session():
            self.reply(405)

    def do_DELETE(self):
        if not self.authorized():
            return
        identifier = self.headers.get("Mcp-Session-Id")
        if not identifier:
            self.reply(400)
        elif self.server.sessions.update(identifier, close=True):
            self.reply(204)
        else:
            self.reply(404)

    def valid_session(self):
        identifier = self.headers.get("Mcp-Session-Id")
        # CLI clients that send a standalone call can keep using the stateless path.
        if identifier is not None and not self.server.sessions.update(identifier):
            self.reply(404)
            return False
        return True

    def do_POST(self):
        if not self.authorized() or not self.valid_session():
            return
        self.connection.settimeout(5)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 2 * 1024 * 1024:
                raise ValueError
            message = json.loads(self.rfile.read(length))
        except (OSError, ValueError):
            self.reply(400)
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self.reply(400)
            return
        identifier = message.get("id")
        method = message.get("method")
        if "id" not in message:
            self.reply(202)
            return
        params = message.get("params", {})
        response = {"jsonrpc": "2.0", "id": identifier}
        session_id = None
        if not isinstance(params, dict):
            response["error"] = {"code": -32602, "message": "Invalid params"}
        elif method == "initialize":
            requested = params.get("protocolVersion")
            session_id = self.headers.get("Mcp-Session-Id") or self.server.sessions.create()
            response["result"] = {"protocolVersion": requested if requested == "2025-03-26" else VERSION,
                                  "capabilities": {"tools": {}},
                                  "serverInfo": {"name": "ha-developer-menu", "version": "1.0"}}
        elif method == "ping":
            response["result"] = {}
        elif method == "tools/list":
            response["result"] = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                name = params.get("name")
                value = self.call_tool(name, params.get("arguments", {}))
                images = value.pop("images_png", []) if isinstance(value, dict) else []
                if isinstance(value, dict) and (png := value.pop("image_png", None)) is not None:
                    images.append(png)
                content = [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]
                for png in images:
                    content.append({"type": "image", "data": b64encode(png).decode("ascii"), "mimeType": "image/png"})
                response["result"] = {"content": content}
            except ValueError as error:
                response["result"] = {"isError": True, "content": [{"type": "text", "text": str(error)}]}
        else:
            response["error"] = {"code": -32601, "message": "Method not found"}
        self.reply(200, response, session_id=session_id)

    def call_tool(self, name, args):
        if not isinstance(name, str):
            raise ValueError("工具名称应为字符串")
        if not isinstance(args, dict):
            raise ValueError("工具参数应为对象")
        if name in MODEL_TOOLS and name != ENTITY_BATCH:
            return call_model_tool(name, args, absolute=True)
        if name == PYLINT_CHECK:
            path = args.get("path")
            if not isinstance(path, str) or not Path(path).is_absolute():
                raise ValueError("MCP 检查目标必须是本机绝对路径")
            return check_python(path, args.get("timeout", PYLINT_TIMEOUT), strict=args.get("strict", False))
        if name in PORTAL_SCHEMAS:
            return call_portal_tool(name, args)
        if name == "execute_local_python":
            path = args.get("path")
            if path is not None and (not isinstance(path, str) or not Path(path).is_absolute()):
                raise ValueError("MCP 文件路径必须是本机绝对路径")
            try:
                return execute_local_python(args.get("code"), path, args.get("timeout", 20),
                                            capture_output=args.get("capture_output", False))
            except OSError as error:
                raise ValueError(str(error)) from error
        if name == "check_local_map":
            path = args.get("path")
            if not isinstance(path, str) or not Path(path).is_absolute():
                raise ValueError("MCP 地图来源必须是本机绝对路径")
            return check_local_map(Path(path))
        if name == "launch_game_test":
            source = args.get("source")
            if "source" in args and (not isinstance(source, str) or not Path(source).is_absolute()):
                raise ValueError("MCP 地图来源必须是本机绝对路径")
            try:
                return self.server.launch_test(args.get("id"), args.get("addon_ids", []),
                                               args.get("player", "Developer"), args.get("debug", DEFAULT_LOCAL_DEBUG),
                                               args.get("world_options"), source=source, cleanup=args.get("cleanup", True))
            except (OSError, KeyError, TypeError) as error:
                raise ValueError(str(error)) from error
        if name == "list_game_tests":
            return self.server.list_tests()
        if name == "get_current_game_test":
            return next((session for session in reversed(self.server.list_tests()) if session["running"]), None)
        if name in PERFORMANCE_ACTIONS:
            try:
                return self.server.performance_action(name, args)
            except (OSError, TypeError) as error:
                raise ValueError(str(error)) from error
        if name in GAME_TEST_ACTIONS:
            try:
                return self.server.game_test_action(name, args)
            except (OSError, TypeError) as error:
                raise ValueError(str(error)) from error
        if name in PROJECT_TOOL_NAMES:
            try:
                return self.server.project_action(name, args)
            except (OSError, KeyError, TypeError, RuntimeError, SyntaxError) as error:
                raise ValueError(str(error)) from error
        projects = self.server.projects()
        if name == "list_projects":
            query = args.get("query", "")
            if not isinstance(query, str):
                raise ValueError("query 应为字符串")
            query = query.casefold()
            return [project_info(p) for p in projects
                    if query in p.name.casefold() or query in p.folder.name.casefold()]
        if name in ("get_project", "preview_export", JSON_UI_RENDER, ENTITY_BATCH) or name in PROJECT_FILE_NAMES or name in STRUCTURE_TOOL_NAMES:
            matches = [p for p in projects if p.folder.name == args.get("id")]
            if len(matches) != 1:
                raise ValueError("未找到唯一匹配的项目 ID")
            if name == ENTITY_BATCH:
                return call_model_tool(name, args, absolute=True, project=matches[0])
            if name == JSON_UI_RENDER:
                try:
                    return render_json_ui(matches[0], args)
                except (OSError, RecursionError, OverflowError, TypeError) as error:
                    raise ValueError(str(error)) from error
            if name in STRUCTURE_TOOL_NAMES:
                try:
                    return call_structure_tool(matches[0], name, args)
                except OSError as error:
                    raise ValueError(str(error)) from error
            if name in PROJECT_FILE_NAMES:
                try:
                    if name == "backup_project_file":
                        return backup_project_file(matches[0], args.get("path"), args.get("revision"))
                    if name == "list_project_file_backups":
                        return list_project_file_backups(matches[0], args.get("path"), args.get("limit", 50))
                    if name == "restore_project_file":
                        return restore_project_file(matches[0], args.get("backup_id"), args.get("revision"),
                                                    dry_run=args.get("dry_run", False))
                    project = matches[0]
                    path = args.get("path")
                    if name == "complete_python_packages":
                        return complete_python_packages(matches[0].folder, preview=args.get("preview", False))
                    if name == "list_project_file_categories":
                        return list_project_file_categories(matches[0])
                    if name == "list_project_files":
                        return list_project_files(matches[0], args.get("kind"))
                    if name == "read_project_file":
                        limit = args.get("limit", 32768)
                        if type(limit) is not int or not 1 <= limit <= 262144:
                            raise ValueError("limit 必须是 1 到 262144 的整数")
                        return project_text(matches[0], args.get("path"), args.get("offset", 0), limit, args.get("position"))
                    return write_project_text(matches[0], args.get("path"), args.get("text"),
                                              args.get("revision"), args.get("find"), args.get("position"))
                except (OSError, TypeError, OverflowError, RecursionError, EOFError, SyntaxError) as error:
                    raise ValueError(str(error)) from error
            if name == "preview_export":
                packs_only = args.get("packs_only", False)
                if not isinstance(packs_only, bool):
                    raise ValueError("packs_only 应为布尔值")
                try:
                    return self.server.preview_export(matches[0], packs_only)
                except (OSError, KeyError, TypeError) as error:
                    raise ValueError(str(error)) from error
            return project_info(matches[0])
        raise ValueError("未知工具")


class LocalMcp:
    def __init__(self, projects, preview_export, launch_test, list_tests, game_test_action, port=PORT, access_token=None,
                 *, performance_action, project_action):
        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.sessions = McpSessions()
        self.server.access_token = access_token or secrets.token_urlsafe(24)
        self.server.projects = projects
        self.server.preview_export = preview_export
        self.server.launch_test = launch_test
        self.server.list_tests = list_tests
        self.server.game_test_action = game_test_action
        self.server.performance_action = performance_action
        self.server.project_action = project_action
        self.url = f"http://127.0.0.1:{self.server.server_port}/mcp"
        self.token = self.server.access_token
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    def connection_count(self):
        return self.server.sessions.count()

    def update_token(self, token):
        if self.token != token:
            self.server.access_token = self.token = token
            self.server.sessions.clear()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
