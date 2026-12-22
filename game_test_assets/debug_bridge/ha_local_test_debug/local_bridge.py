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
RENDER_RELOAD_APIS = {"reload_materials": "ReloadAllMaterials", "reload_shaders": "ReloadAllShaders"}
UI_INIT_SIGNAL = "client.ui-initialized"
UI_STACK_SIGNAL = "client.ui-stack"
WORLD_LOADED_SIGNAL = "client.world-loaded"
CLIENT_SIGNALS = (UI_INIT_SIGNAL, UI_STACK_SIGNAL, WORLD_LOADED_SIGNAL)
_RELOAD_LOCK = RLock()
_RELOADED = {}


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
        if self.dir and self.token:
            self.clear_client_signals()
            with open(self.ready, "w") as stream:
                stream.write("8")
            python_log.acquire()
            self.tagging_logs = True

    def clear_client_signals(self):
        if self.side == "client" and self.dir and self.token:
            for name in CLIENT_SIGNALS:
                try:
                    os.remove(os.path.join(self.dir, name))
                except OSError:
                    pass

    def respond(self, request_id, success, value, data=None, quiet=False, output=None):
        result = {"request_id": request_id, "success": success, "message": as_unicode(value)[:65536]}
        if data is not None:
            result["data"] = data
        if quiet:
            result["quiet"] = True
        if output is not None:
            result.update(output)
        temporary = self.result + ".tmp"
        with open(temporary, "wb") as stream:
            stream.write(json.dumps(result))
        os.rename(temporary, self.result)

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
            return run_script(code, self.globals, output=output)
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
        self.ticks += 1
        if self.ticks % 8 or not self.dir or not self.token or not os.path.isfile(self.request):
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
                success, output = run_script(compile(code, "<HaLocalTest>", "exec"), self.globals, output=captured)
                self.respond(request_id, success, output or "Python executed", output=captured)
            elif action == "execute_file":
                success, output = self.execute_file(options, captured)
                self.respond(request_id, success, output or "Python file executed", output=captured)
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
