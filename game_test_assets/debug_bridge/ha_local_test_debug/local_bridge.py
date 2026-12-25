# -*- coding: utf-8 -*-
import base64
import json
import os
import sys
from threading import RLock
import traceback

from . import python_log
from .event_capture import EventCapture
from .script_output import as_unicode, output_fields, run_script


EVENT_ACTIONS = ("listen_event", "unlisten_event", "list_event_listeners", "get_event_log")
UI_INSPECT_ACTION = "inspect_runtime_ui"
BRIDGE_VERSION = "9"
RENDER_RELOAD_APIS = {"reload_materials": "ReloadAllMaterials", "reload_shaders": "ReloadAllShaders"}
UI_INIT_SIGNAL = "client.ui-initialized"
UI_STACK_SIGNAL = "client.ui-stack"
WORLD_LOADED_SIGNAL = "client.world-loaded"
CLIENT_SIGNALS = (UI_INIT_SIGNAL, UI_STACK_SIGNAL, WORLD_LOADED_SIGNAL)
_RELOAD_LOCK = RLock()
_RELOADED = {}


class RequestEvent(object):
    """在游戏的 Update 中无阻塞地读取请求通知。"""

    def __init__(self, prefix, side):
        from ctypes import WinDLL, wintypes

        kernel = WinDLL("kernel32")
        kernel.OpenEventA.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCSTR)
        kernel.OpenEventA.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        self.handle = kernel.OpenEventA(0x00100000, False, "%s.%s" % (prefix, side))
        self.kernel = kernel

    def signaled(self):
        return self.handle and self.kernel.WaitForSingleObject(self.handle, 0) == 0

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


class LocalBridge(object):
    def __init__(self, side, namespace):
        self.dir = os.getenv("HA_LOCAL_TEST_DEBUG_DIR", "")
        self.token = os.getenv("HA_LOCAL_TEST_DEBUG_TOKEN", "")
        self.side = side
        self.globals = namespace
        self.events = EventCapture(namespace["system"], namespace)
        self.ticks = 0
        self.request = os.path.join(self.dir, side + ".json")
        self.ready = os.path.join(self.dir, side + ".ready")
        self.result = os.path.join(self.dir, side + ".result")
        self.tagging_logs = False
        self.request_event = None
        if self.dir and self.token:
            prefix = os.getenv("HA_LOCAL_TEST_REQUEST_EVENT")
            if prefix:
                try:
                    event = RequestEvent(prefix, side)
                    if event.handle:
                        self.request_event = event
                except (ImportError, AttributeError, OSError):
                    pass
            self.clear_client_signals()
            with open(self.ready, "w") as stream:
                stream.write(BRIDGE_VERSION)
            python_log.acquire()
            self.tagging_logs = True

    def clear_client_signals(self):
        if self.side == "client" and self.dir and self.token:
            for name in CLIENT_SIGNALS:
                try:
                    os.remove(os.path.join(self.dir, name))
                except OSError:
                    pass

    def respond(self, request_id, success, value, data=None, quiet=False, output=None, limit=None):
        result = {"request_id": request_id, "success": success, "message": as_unicode(value)[:65536]}
        if data is not None:
            result["data"] = data
        if quiet:
            result["quiet"] = True
        if output is not None:
            result.update(output)
        payload = json.dumps(result)
        if limit is not None and len(payload) > limit:
            payload = json.dumps({"request_id": request_id, "success": True, "quiet": True,
                                  "ui_result_truncated": True})
        temporary = self.result + ".tmp"
        with open(temporary, "wb") as stream:
            stream.write(payload)
        os.rename(temporary, self.result)

    def run_user_code(self, code, output=None):
        """为临时脚本提供本端常用的 ModAPI 对象，保留用户定义的变量。"""
        api = self.globals.get(self.side + "Api")
        if api is not None:
            for name, getter in (("engineCompFactory", "GetEngineCompFactory"), ("levelId", "GetLevelId"),
                                 ("MinecraftEnum", "GetMinecraftEnum")):
                if name not in self.globals:
                    read = getattr(api, getter, None)
                    if callable(read):
                        try:
                            value = read()
                        except (RuntimeError, ValueError):
                            # 世界还在加载时，等待下次执行再获取相关对象。
                            continue
                        if value is not None:
                            self.globals[name] = value
        return run_script(code, self.globals, output=output)

    def execute_file(self, options, output=None):
        source = base64.b64decode(options["source"])
        if len(source) > 131072:
            raise ValueError("Python file is bigger than 128 KiB")
        filename = options["filename"]
        code = compile(source, filename.encode("utf-8"), "exec")
        old_file = self.globals.get("__file__")
        old_name = self.globals.get("__name__")
        self.globals["__file__"] = filename
        self.globals["__name__"] = "__main__"
        # 支持脚本从同目录导入辅助模块
        directory = os.path.dirname(filename)
        old_path = sys.path[:]
        sys.path.insert(0, directory)
        try:
            return self.run_user_code(code, output=output)
        finally:
            sys.path[:] = old_path
            for name, value in (("__file__", old_file), ("__name__", old_name)):
                if value is None:
                    self.globals.pop(name, None)
                else:
                    self.globals[name] = value

    def reload_modules(self, modules):
        if not modules:
            return True, u"本端没有需要热更的脚本", {"handled": []}
        from common.utils import xupdate
        world = as_unicode(os.getenv("HA_LOCAL_TEST_WORLD", ""))
        if not world:
            raise ValueError("Missing local test world")
        updated, shared, unloaded, failed = [], [], [], []
        with _RELOAD_LOCK:
            for entry in modules:
                name = entry["name"].encode("ascii")
                module = sys.modules.get(name)
                if module is None:
                    unloaded.append(name)
                    continue
                revision = (id(module), entry["revision"])
                if _RELOADED.get(name) == revision:
                    shared.append(name)
                    continue
                try:
                    parts = entry["path"].split("/")
                    if len(parts) < 2 or any(part in ("", ".", "..") or ":" in part or "\\" in part for part in parts):
                        raise ValueError("Invalid script path")
                    pack = os.path.join(world, "behavior_packs", parts[0])
                    root_module = sys.modules.get(name.split(".", 1)[0])
                    roots = getattr(root_module, "__path__", ())
                    normalized = os.path.normcase(os.path.abspath(pack))
                    if roots and not any(os.path.normcase(os.path.abspath(as_unicode(item))).rstrip("\\/") in (
                            normalized, os.path.join(normalized, name.split(".", 1)[0].lower()))
                            for item in roots):
                        raise ValueError("Loaded module belongs to another pack")
                    path = os.path.join(pack, *parts[1:])
                    with open(path, "rb") as stream:
                        compile(stream.read(), path.encode("utf-8"), "exec")
                    result = xupdate.update(name)
                    if result is False:
                        raise RuntimeError("xupdate.update returned False")
                except Exception:
                    failed.append(u"%s: %s" % (as_unicode(name), as_unicode(traceback.format_exc())))
                else:
                    _RELOADED[name] = revision
                    updated.append(name)
        counts = u"更新 %d 个，共用模块已更新 %d 个，未加载 %d 个，失败 %d 个" % (
            len(updated), len(shared), len(unloaded), len(failed))
        details = [counts]
        for label, names in ((u"已更新", updated), (u"共用模块", shared), (u"未加载", unloaded)):
            if names:
                details.append(u"%s：%s" % (label, u"、".join(names)))
        details.extend(failed)
        return not failed, u"\n".join(details), {"handled": updated + shared + unloaded}

    def poll(self):
        if not self.dir or not self.token:
            return
        self.ticks += 1
        event = self.request_event
        interval = 8 if event is not None else 2
        if not (event is not None and event.signaled()) and self.ticks % interval:
            return
        if not os.path.isfile(self.request):
            return
        request_id = None
        captured = None
        try:
            with open(self.request, "rb") as stream:
                raw = stream.read(300000)
            os.remove(self.request)
            request = json.loads(raw)
            if request.get("token") != self.token:
                return
            request_id = request.get("request_id")
            action = request.get("action")
            options = request.get("options", {})
            if action in ("execute", "execute_file") and options.get("capture_output"):
                captured = {}
            if action == "execute":
                code = request.get("code", "")
                if len(code.encode("utf-8")) > 32768:
                    raise ValueError("Python fragment is too large")
                success, output = self.run_user_code(compile(code, "<HaLocalTest>", "exec"), output=captured)
                self.respond(request_id, success, output or "Python executed", output=captured)
            elif action == "execute_file":
                success, output = self.execute_file(options, captured)
                self.respond(request_id, success, output or "Python file executed", output=captured)
            elif self.side == "client" and action == UI_INSPECT_ACTION:
                if not os.path.isfile(os.path.join(self.dir, UI_INIT_SIGNAL)):
                    self.respond(request_id, False, u"等待游戏 UI 初始化完成（UiInitFinished）", quiet=True)
                else:
                    from .runtime_ui import read_ui
                    data = read_ui(options, self.globals.get("clientApi"))
                    self.respond(request_id, True, u"已处理运行时 UI 请求", data, quiet=True, limit=65536)
            elif action in EVENT_ACTIONS:
                self.respond(request_id, True, action, self.events.run(action, options))
            elif action == "reload_modules":
                success, message, data = self.reload_modules(options.get("modules", []))
                self.respond(request_id, success, message, data)
            elif self.side == "client" and action == "reload":
                from common.utils import xupdate
                world = os.getenv("HA_LOCAL_TEST_WORLD")
                if not world:
                    self.respond(request_id, False, u"找不到当前测试存档")
                else:
                    result = xupdate.updata_all(world)
                    self.respond(request_id, result is not False, u"客户端热更返回：%s" % as_unicode(result))
            elif self.side == "client" and action == "prepare_ui_reload":
                system = self.globals["system"]
                if system.ui_reload_events is None:
                    system.mod_ui_reload.publish("prepared", request_id, success=False,
                                                 message=u"客户端无法监听 JSON UI 重载完成事件")
                else:
                    system.mod_ui_reload.prepare(request_id)
            elif self.side == "client" and action == "cancel_ui_reload":
                self.globals["system"].mod_ui_reload.cancel(request_id)
            elif self.side == "client" and action == "read_fps":
                import mod.client.extraClientApi as clientApi
                component = clientApi.GetEngineCompFactory().CreateGame(clientApi.GetLevelId())
                self.respond(request_id, True, "", {"fps": component.GetFps()}, quiet=True)
            elif self.side == "client" and action in RENDER_RELOAD_APIS:
                import mod.client.extraClientApi as clientApi
                api = RENDER_RELOAD_APIS[action]
                reload_files = getattr(clientApi, api, None)
                if reload_files is None:
                    self.respond(request_id, False, u"当前客户端未提供 %s" % api)
                else:
                    success = bool(reload_files())
                    status = u"成功" if success else u"失败"
                    self.respond(request_id, success, u"%s %s" % (api, status))
            elif self.side == "client" and action == "restart":
                import clientlevel
                result = clientlevel.restart_local_game()
                message = u"客户端已调用重载存档" if result is not False else u"客户端拒绝重载存档"
                self.respond(request_id, result is not False, message)
            else:
                raise ValueError("Unsupported action: %s" % action)
        except Exception:
            if not os.path.isfile(self.result):
                message = as_unicode(traceback.format_exc())
                if captured is not None and not captured:
                    captured = output_fields(message[:65536], len(message) > 65536)
                self.respond(request_id, False, message, output=captured)

    def destroy(self):
        if self.request_event is not None:
            self.request_event.close()
            self.request_event = None
        try:
            self.events.unlisten()
        except Exception:
            traceback.print_exc()
        if self.tagging_logs:
            self.tagging_logs = False
            python_log.release()
        if self.dir and self.token and os.path.isfile(self.ready):
            try:
                os.remove(self.ready)
            except OSError:
                pass
