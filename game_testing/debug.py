"工具启动的本地游戏进程与 Python 测试系统之间的请求通道"
from collections import OrderedDict
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import secrets
import shutil
import tempfile
from threading import Condition
from time import monotonic, time
from uuid import uuid4

import pywintypes
import win32event

from game_testing.pack_sync import TestPackSync
from work_library.map_pack_import import linked, read_world_pack_rows

PACK_NAME = "ha_local_test_debug"
ROOT_ENV = "HA_LOCAL_TEST_DEBUG_DIR"
TOKEN_ENV = "HA_LOCAL_TEST_DEBUG_TOKEN"
REQUEST_EVENT_ENV = "HA_LOCAL_TEST_REQUEST_EVENT"
META_NAME = ".ha_test_sources.json"
FPS_ACTION = "read_fps"
HOT_RELOAD_SIDES = ("server", "client")
WORLD_SIDE = "world"
WORLD_ACTIONS = {"start_local_game": "加入游戏", "quit_local_game": "退出存档"}
WORLD_REQUEST_WAIT = 90
WORLD_JOIN_WAIT = 600
FOREIGN_WORLD = "world.foreign"
RENDER_RELOADS = {"reload_materials": "重载材质", "reload_shaders": "重载 Shader"}
UI_RELOAD = "reload_json_ui"
UI_INSPECT_ACTION = "inspect_runtime_ui"
BRIDGE_VERSION = 9
UI_RELOAD_LABEL = "重载 JSON UI"
UI_RELOAD_SIGNAL = "client.ui-reloaded"
UI_INIT_SIGNAL = "client.ui-initialized"
UI_STACK_SIGNAL = "client.ui-stack"
WORLD_LOADED_SIGNAL = "client.world-loaded"
UI_WAIT_MESSAGE = "等待游戏 UI 初始化完成（UiInitFinished）。如果仍在使用旧版测试会话，请重新启动游戏测试。"
UI_RELOAD_WAIT = 6
UI_RESTORE_WAIT = 9
UI_RELOAD_PHASES = ("prepared", "restored")
ACTION_LABELS = {"reload": "热更 Python", "restart": "重载存档", UI_RELOAD: UI_RELOAD_LABEL, **RENDER_RELOADS}
ADDED_ACTIONS = ("execute_file", "listen_event", "unlisten_event", "list_event_listeners", "get_event_log")
DEBUG_FILES = {f"{side}.{suffix}" for side in ("client", "server", WORLD_SIDE)
               for suffix in ("ready", "json", "tmp", "result", "result.tmp")} | {
                   UI_RELOAD_SIGNAL, UI_INIT_SIGNAL, UI_STACK_SIGNAL, WORLD_LOADED_SIGNAL, FOREIGN_WORLD} | {
                   f"client.ui-{phase}{suffix}" for phase in UI_RELOAD_PHASES for suffix in ("", ".tmp")
               }


def require_ui_initialized(session):
    """确认当前测试客户端已收到 UiInitFinished。"""
    if session.debug is None or session.process.poll() is not None or session.exit_state == "closing":
        raise ValueError("请先进入启用了本地调试的测试存档")
    if not session.debug.ui_initialized():
        raise ValueError(UI_WAIT_MESSAGE)


def script_module(world, destination, data):
    relative = destination.relative_to(world / "behavior_packs")
    parts = list(relative.parts[1:])
    if not parts:
        return None, ()
    parts[-1] = Path(parts[-1]).stem
    if parts[-1] == "__init__":
        parts.pop()
    if not parts or not all(re.fullmatch(r"[A-Za-z_]\w*", part, flags=re.ASCII) for part in parts):
        return None, ()

    sides = HOT_RELOAD_SIDES
    for part in reversed(parts):
        words = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|$)", part)
        names = {word.lower() for word in words} & set(HOT_RELOAD_SIDES)
        if len(names) == 1:
            sides = tuple(names)
            break
    else:
        imports = tuple(side for side in HOT_RELOAD_SIDES if re.search(
            rb"(?m)^\s*(?:import|from)\s+mod\." + side.encode("ascii") + rb"\b", data))
        if len(imports) == 1:
            sides = imports

    return {"name": ".".join(parts), "path": relative.as_posix(), "revision": uuid4().hex}, sides


def install_debug_pack(world, templates, source_pairs, pack_sources):
    pack_dir = world / "behavior_packs" / PACK_NAME
    pack_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(templates, pack_dir)
    pack_id = str(uuid4())
    version = [1, 0, 0]
    manifest = {
        "format_version": 1,
        "header": {"description": "Local test session", "name": "Ha local test tools",
                   "uuid": pack_id, "version": version, "min_engine_version": [1, 18, 0]},
        "modules": [{"type": "data", "description": "Local test tools", "uuid": str(uuid4()), "version": version}],
    }
    (pack_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    activation = [path for path in (world / "world_behavior_packs.json", world / "netease_world_behavior_packs.json")
                  if path.is_file()] or [world / "world_behavior_packs.json"]
    for path in activation:
        rows = read_world_pack_rows(path)
        rows.append({"pack_id": pack_id, "type": "Addon", "version": version})
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    sources = {"python": source_pairs, "packs": pack_sources}
    (world / META_NAME).write_text(json.dumps(sources, ensure_ascii=False), encoding="utf-8")


def watch_python_changes(channel, stop, running, notify, interval=0.8):
    previous = channel.python_snapshot()
    pending = False
    while not stop.wait(interval) and running():
        current = channel.python_snapshot()
        changed = any(previous.get(path) != stamp for path, stamp in current.items())
        previous = current
        if changed:
            pending = True
            continue
        if not pending or any(not channel.ready(side) or side in channel.pending for side in HOT_RELOAD_SIDES):
            continue
        try:
            channel.send("client", "reload")
        except (OSError, ValueError) as error:
            if all(channel.ready(side) and side not in channel.pending for side in HOT_RELOAD_SIDES):
                notify(str(error))
                pending = False
        else:
            pending = False
            notify(None)


class DebugChannel:
    def __init__(self, world, parent, *, startup=None, log_path=None):
        self.world = world
        self.world_data = world.resolve()
        self.startup = startup
        self.log_path = log_path
        self.token = secrets.token_urlsafe(32)
        sources = json.loads((world / META_NAME).read_text(encoding="utf-8"))
        self.sources = sources if isinstance(sources, list) else sources["python"]
        self.pack_sync = None if isinstance(sources, list) else TestPackSync(world, sources["packs"])
        parent.mkdir(parents=True, exist_ok=True)
        self.parent = parent.resolve()
        self.root = Path(tempfile.mkdtemp(prefix=world.name + "-", dir=self.parent))
        self.closed = False
        self.reclaimed = False
        self.pending = {}
        self.quiet_requests = set()
        self.world_deadline = 0.0
        self.reload_results = {}
        self.python_updates = {side: {} for side in HOT_RELOAD_SIDES}
        self.replies = OrderedDict()
        self.action_reports = SimpleQueue()
        self.pending_lock = Condition()
        self.event_prefix = f"Local\\HaDeveloperMenu.Request.{uuid4().hex}"
        try:
            self.request_events = {side: win32event.CreateEvent(None, False, False, f"{self.event_prefix}.{side}")
                                   for side in HOT_RELOAD_SIDES}
        except pywintypes.error:
            self.request_events = {}

    def environment(self):
        env = dict(os.environ, **{ROOT_ENV: str(self.root), TOKEN_ENV: self.token})
        if self.request_events:
            env[REQUEST_EVENT_ENV] = self.event_prefix
        else:
            env.pop(REQUEST_EVENT_ENV, None)
        return env

    def notify_request(self, side):
        """请求文件就绪后通知游戏，事件不可用时由游戏轮询接收。"""
        handle = self.request_events.get(side)
        if handle is not None:
            try:
                win32event.SetEvent(handle)
            except pywintypes.error:
                pass

    def foreign_world_requested(self):
        return not self.closed and (self.root / FOREIGN_WORLD).is_file()

    def world_joined(self):
        return self.foreign_world_requested() or self.ready("client")

    def ready(self, side):
        return (not self.closed and (side == WORLD_SIDE or not self.foreign_world_requested())
                and (self.root / f"{side}.ready").is_file())

    def ui_initialized(self):
        return self.ready("client") and (self.root / UI_INIT_SIGNAL).is_file()

    def terrain_loaded(self):
        return self.ready("client") and (self.root / WORLD_LOADED_SIGNAL).is_file()

    def ui_stack_revision(self):
        try:
            return (self.root / UI_STACK_SIGNAL).read_bytes() or None
        except OSError:
            return None

    def _save_folder(self, level_id):
        if (not isinstance(level_id, str) or not level_id or level_id in (".", "..")
                or level_id[-1] in " ." or any(char in '<>:"/\\|?*' or ord(char) < 32 for char in level_id)):
            raise ValueError("存档 ID 应为 minecraftWorlds 下的文件夹名称")
        worlds = self.world.parent
        folder = worlds / level_id
        level_dat = folder / "level.dat"
        own_entry = folder == self.world and folder.is_junction() and folder.resolve() == self.world_data
        if linked(worlds) or (linked(folder) and not own_entry) or linked(level_dat) or not level_dat.is_file():
            raise ValueError(f"找不到可用的本地存档：{level_id}")
        return folder

    def local_worlds(self):
        saves = []
        for folder in self.world.parent.iterdir():
            try:
                self._save_folder(folder.name)
            except ValueError:
                continue
            title = folder / "levelname.txt"
            name = folder.name
            if not linked(title):
                try:
                    with title.open("rb") as stream:
                        name = stream.read(4096).decode("utf-8-sig", errors="replace").strip() or name
                except OSError:
                    pass
            saves.append((folder.name, " ".join(name.splitlines())))
        return sorted(saves, key=lambda item: (item[0] != self.world.name, item[1].casefold(), item[0]))

    def close(self):
        with self.pending_lock:
            if self.reclaimed:
                return
            self.closed = True
            self.request_events.clear()
            for _, action in self.pending.values():
                if action in ACTION_LABELS:
                    self.action_reports.put(("ERROR", f"{ACTION_LABELS[action]}中断：测试会话已退出或关闭"))
            self.pending.clear()
            self.quiet_requests.clear()
            self.reload_results.clear()
            self.pending_lock.notify_all()
            try:
                if self.parent.resolve() != self.parent or linked(self.root):
                    self.reclaimed = True
                    return
                keep_directory = False
                for path in self.root.iterdir():
                    if path.name in DEBUG_FILES and not linked(path) and path.is_file():
                        path.unlink(missing_ok=True)
                    else:
                        keep_directory = True
                if not keep_directory:
                    self.root.rmdir()
            except FileNotFoundError:
                pass
            except OSError:
                return
            self.reclaimed = True

    def _reserve(self, side, action, code, path, request_id=None, *, capture_output=False):
        if side == WORLD_SIDE:
            valid_action = action in WORLD_ACTIONS
        else:
            valid_action = side in HOT_RELOAD_SIDES and action in (
                "execute", "reload", "restart", FPS_ACTION, UI_RELOAD, UI_INSPECT_ACTION,
                *ADDED_ACTIONS, *RENDER_RELOADS)
        if not valid_action:
            raise ValueError("无效的测试命令")
        if action in (*RENDER_RELOADS, FPS_ACTION, UI_RELOAD, UI_INSPECT_ACTION) and side != "client":
            raise ValueError("此调试操作需要在客户端运行")
        if len(code.encode("utf-8")) > 32768:
            raise ValueError("测试代码最多 32 KiB")
        with self.pending_lock:
            if self.closed:
                raise ValueError("本地测试通道已关闭")
            if side == WORLD_SIDE:
                if not self.ready(side):
                    raise ValueError("存档控制未连接，请先用当前版本启动并进入测试存档")
                if any(end in self.pending for end in HOT_RELOAD_SIDES):
                    raise ValueError("游戏调试仍在处理，请稍后切换存档")
                if self.world_joined() != (action == "quit_local_game"):
                    raise ValueError("当前没有可退出的存档" if action == "quit_local_game" else "请先退出当前存档")
            elif WORLD_SIDE in self.pending:
                raise ValueError("正在切换存档，请稍后执行调试操作")
            if action in (UI_RELOAD, UI_INSPECT_ACTION) and not self.ui_initialized():
                raise ValueError(UI_WAIT_MESSAGE)
            label = {"client": "客户端", "server": "服务端", WORLD_SIDE: "存档控制"}[side]
            if not self.ready(side):
                raise ValueError(f"测试存档的{label}尚未连接")
            if capture_output or action in ("reload", *ADDED_ACTIONS, *RENDER_RELOADS, FPS_ACTION, UI_INSPECT_ACTION):
                version = (self.root / f"{side}.ready").read_text(encoding="ascii").strip()
                minimum = (BRIDGE_VERSION if action == UI_INSPECT_ACTION else 7 if capture_output
                           else 5 if action == "reload" else 4 if action == FPS_ACTION
                           else 3 if action in RENDER_RELOADS else 2)
                if not version.isascii() or not version.isdecimal() or not minimum <= int(version) <= BRIDGE_VERSION:
                    raise ValueError("当前测试使用旧版调试包，请重新启动游戏测试")
            if side in self.pending or path.exists():
                raise ValueError(f"{label}的上一个请求仍在等待处理")
            request_id = request_id or uuid4().hex
            self.pending[side] = request_id, action
            return request_id

    def _sync_for_action(self, action):
        if self.pack_sync is None:
            raise ValueError("请重新启动一次测试，启用重载前的模组同步")
        kind = "resource_packs" if action in RENDER_RELOADS else None
        copied, removed, lists = self.pack_sync.sync(cancelled=lambda: self.closed, kind=kind)
        if not (copied or removed or lists):
            return "模组包无改动"
        return f"已复制 {copied} 个文件，移除 {removed} 个文件，更新 {lists} 份启用列表"

    def send(self, side, action, code="", *, quiet=False, **options):
        if side == WORLD_SIDE and action == "start_local_game" and "level_id" in options:
            folder = self._save_folder(options["level_id"])
            if folder == self.world:
                options.pop("level_id")
            elif not self.ready(WORLD_SIDE) or (self.root / "world.ready").read_bytes().strip() != b"2":
                raise ValueError("请重新启动一次本地测试，再选择其他存档")
        if action == "reload" and side in HOT_RELOAD_SIDES:
            return self.reload_python()
        path = self.root / f"{side}.json"
        temporary = self.root / f"{side}.tmp"
        label = ACTION_LABELS.get(action)
        request_id = None
        phase = "提交"
        try:
            request_id = self._reserve(side, action, code, path, capture_output=options.get("capture_output", False))
            if label:
                phase = "同步"
                detail = self._sync_for_action(action)
                self.action_reports.put(("INFO", f"{label} · 同步成功：{detail}"))
                phase = "提交"
            with self.pending_lock:
                if self.closed:
                    raise ValueError("本地测试通道已关闭")
                try:
                    request = {"token": self.token, "request_id": request_id, "action": action,
                               "code": code, "options": options}
                    if side == WORLD_SIDE:
                        timeout = WORLD_JOIN_WAIT if action == "start_local_game" else WORLD_REQUEST_WAIT
                        request["expires"] = time() + timeout
                        self.world_deadline = monotonic() + timeout
                    join_offset = None
                    if action == "start_local_game" and self.startup is not None:
                        try:
                            join_offset = self.log_path.stat().st_size
                        except OSError:
                            join_offset = 0
                    temporary.write_text(json.dumps(request), encoding="utf-8")
                    if quiet:
                        self.quiet_requests.add(request_id)
                    temporary.replace(path)
                    self.notify_request(side)
                    if join_offset is not None:
                        self.startup.begin_join(join_offset, requires_ui="level_id" not in options)
                finally:
                    temporary.unlink(missing_ok=True)
        except Exception as error:
            if request_id is not None:
                with self.pending_lock:
                    if self.pending.get(side) == (request_id, action):
                        self.pending.pop(side)
                    self.quiet_requests.discard(request_id)
                    self.pending_lock.notify_all()
            if label:
                self.action_reports.put(("ERROR", f"{label} · {phase}失败：{error}"))
            raise
        return request_id

    def _ui_reload_signal(self):
        path = self.root / UI_RELOAD_SIGNAL
        try:
            if linked(path):
                return ""
            with path.open("r", encoding="ascii") as signal:
                return signal.read(40).strip()
        except (OSError, UnicodeError):
            return ""

    def _request_ui_reload(self, request_id, action):
        path = self.root / "client.json"
        temporary = path.with_suffix(".tmp")
        request = {"token": self.token, "request_id": request_id, "action": action}
        try:
            temporary.write_text(json.dumps(request), encoding="utf-8")
            temporary.replace(path)
            self.notify_request("client")
        finally:
            temporary.unlink(missing_ok=True)

    def _wait_ui_phase(self, request_id, phase, active, timeout):
        path = self.root / f"client.ui-{phase}"
        deadline = monotonic() + timeout
        with self.pending_lock:
            while active():
                if path.is_file() and not linked(path):
                    try:
                        result = json.loads(path.read_text(encoding="ascii"))
                    except (OSError, ValueError):
                        result = {}
                    if result.get("request_id") == request_id:
                        return result
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                self.pending_lock.wait(min(0.05, remaining))
        return {}

    def _reload_with_restore(self, request_id, trigger, active):
        with self.pending_lock:
            if not active():
                raise ValueError("测试会话已结束")
            self._request_ui_reload(request_id, "prepare_ui_reload")
        prepared = self._wait_ui_phase(request_id, "prepared", active, 3)
        if not prepared.get("success"):
            with self.pending_lock:
                if active() and not prepared:
                    (self.root / "client.json").unlink(missing_ok=True)
            raise ValueError(prepared.get("message") or "等待客户端保存模组界面超时或会话已结束")
        try:
            with self.pending_lock:
                if not active():
                    raise ValueError("测试会话已结束")
                trigger()
        except (OSError, ValueError):
            with self.pending_lock:
                if active():
                    try:
                        self._request_ui_reload(request_id, "cancel_ui_reload")
                    except OSError:
                        pass
            raise
        return self._wait_ui_phase(request_id, "restored", active, UI_RESTORE_WAIT)

    def _wait_native_reload(self, trigger, active):
        with self.pending_lock:
            if not active():
                raise ValueError("测试会话已结束")
            previous = self._ui_reload_signal()
            trigger()
            deadline = monotonic() + UI_RELOAD_WAIT
            while previous and active():
                signal = self._ui_reload_signal()
                if signal and signal != previous:
                    return True
                remaining = deadline - monotonic()
                if remaining <= 0:
                    break
                self.pending_lock.wait(min(0.15, remaining))
        return False

    def reload_ui(self, trigger, running):
        if self.pack_sync is None:
            raise ValueError("请重新启动一次测试，启用重载前的模组同步")
        request_id = self._reserve("client", UI_RELOAD, "", self.root / "client.json")
        active = lambda: not self.closed and running() and self.ui_initialized()
        try:
            version = (self.root / "client.ready").read_text(encoding="ascii").strip()
            copied, removed, _ = self.pack_sync.sync(cancelled=lambda: not active(), ui_only=True)
            restoration = None
            if version in ("6", "7", "8", "9"):
                restoration = self._reload_with_restore(request_id, trigger, active)
                confirmed = restoration.get("confirmed", False)
            else:
                confirmed = self._wait_native_reload(trigger, active)
            if not active():
                raise ValueError("等待 UI 重载时测试会话已结束")
            status = "游戏已确认 JSON UI 重载完成" if confirmed else "已发送 Ctrl+R，尚未收到游戏重载确认"
            message = f"{status} · 同步 {copied} 个、移除 {removed} 个 JSON"
            failed = (restoration or {}).get("failed", [])
            if restoration:
                message += f" · 恢复 {restoration['restored']}/{restoration['total']} 个模组界面"
                if failed:
                    message += " · 恢复失败：" + "、".join(failed)
            elif restoration is None:
                message += " · 重新启动测试可启用模组界面恢复"
            self.action_reports.put(("INFO" if confirmed and not failed else "WARN", message))
            return {"status": "completed" if confirmed else "triggered", "confirmed": confirmed,
                    "copied": copied, "removed": removed, "restoration": restoration, "message": message}
        except (OSError, ValueError) as error:
            self.action_reports.put(("ERROR", f"{UI_RELOAD_LABEL}失败：{error}"))
            raise
        finally:
            with self.pending_lock:
                if self.pending.get("client") == (request_id, UI_RELOAD):
                    self.pending.pop("client")
                self.pending_lock.notify_all()

    def reload_python(self):
        request_id = uuid4().hex
        paths = {side: self.root / f"{side}.json" for side in HOT_RELOAD_SIDES}
        staged = {side: path.with_suffix(".tmp") for side, path in paths.items()}
        reserved = []
        published = set()
        phase = "提交"
        try:
            with self.pending_lock:
                for side in HOT_RELOAD_SIDES:
                    self._reserve(side, "reload", "", paths[side], request_id)
                    reserved.append(side)
                self.reload_results[request_id] = {}
            phase = "同步"
            copied = self.sync_python()
            detail = f"已复制 {copied} 个脚本" if copied else "脚本无改动"
            self.action_reports.put(("INFO", f"热更 Python · 同步成功：{detail}"))
            phase = "提交"
            with self.pending_lock:
                if self.closed:
                    raise ValueError("本地测试通道已关闭")
                for side in HOT_RELOAD_SIDES:
                    request = {"token": self.token, "request_id": request_id, "action": "reload_modules",
                               "options": {"modules": list(self.python_updates[side].values())}}
                    payload = json.dumps(request).encode("utf-8")
                    if len(payload) > 300000:
                        raise ValueError("热更模块列表超过调试通道容量，请使用重载存档")
                    staged[side].write_bytes(payload)
                for side in HOT_RELOAD_SIDES:
                    staged[side].replace(paths[side])
                    published.add(side)
                    self.notify_request(side)
        except Exception as error:
            with self.pending_lock:
                for side in reserved:
                    if side not in published:
                        try:
                            staged[side].unlink(missing_ok=True)
                        except OSError as cleanup:
                            self.action_reports.put(("ERROR", f"热更 Python · 清理请求失败：{cleanup}"))
                        self.pending.pop(side, None)
                if not published:
                    self.reload_results.pop(request_id, None)
                self.pending_lock.notify_all()
            self.action_reports.put(("ERROR", f"热更 Python · {phase}失败：{error}"))
            raise
        return request_id

    def take_action_reports(self):
        while True:
            try:
                yield self.action_reports.get_nowait()
            except Empty:
                return

    def take_result(self, side):
        path = self.root / f"{side}.result"
        with self.pending_lock:
            if self.closed:
                return None
            current = self.pending.get(side)
            if path.is_file():
                result = json.loads(path.read_text(encoding="utf-8"))
                path.unlink()
                if side == WORLD_SIDE and (current is None or result.get("request_id") != current[0]):
                    return None
            elif side == WORLD_SIDE and current is not None and monotonic() >= self.world_deadline:
                (self.root / f"{side}.json").unlink(missing_ok=True)
                result = {"request_id": current[0], "success": False, "message": "等待存档切换超时，请查看游戏窗口"}
            else:
                return None
            if current is not None and current[1] != UI_RELOAD and (result.get("request_id") or current[0]) == current[0]:
                request_id, action = self.pending.pop(side)
                result["action"] = action
                if action == "start_local_game" and self.startup is not None:
                    if not result["success"]:
                        self.startup.fail_join(result.get("message", ""))
                    elif not self.startup.requires_ui and self.startup.finished is None:
                        self.startup.set_stage("正在加入其他存档", "等待游戏加载地形")
                if request_id in self.quiet_requests:
                    self.quiet_requests.remove(request_id)
                    result["quiet"] = True
                batch = self.reload_results.get(request_id)
                if batch is None:
                    self.save_reply(request_id, {**result, "side": side})
                else:
                    batch[side] = result
                    for name in (result.get("data") or {}).get("handled", ()):
                        self.python_updates[side].pop(name, None)
                    if not any(entry[0] == request_id for entry in self.pending.values()):
                        results = self.reload_results.pop(request_id)
                        success = len(results) == len(HOT_RELOAD_SIDES) and all(item.get("success") for item in results.values())
                        messages = [f"{'客户端' if item == 'client' else '服务端'}：{entry.get('message', '')}"
                                    for item, entry in results.items()]
                        self.save_reply(request_id, {"action": "reload", "side": "both", "success": success,
                                                     "message": "\n".join(messages), "results": results})
                self.pending_lock.notify_all()
        return result

    def save_reply(self, request_id, result):
        self.replies[request_id] = {**result, "request_id": request_id, "status": "completed"}
        if len(self.replies) > 32:
            self.replies.popitem(last=False)

    def get_reply(self, request_id, wait=0):
        with self.pending_lock:
            def pending():
                return any(item[0] == request_id for item in self.pending.values())

            self.pending_lock.wait_for(lambda: not pending(), timeout=wait)
            if request_id in self.replies:
                return self.replies[request_id]
            if pending():
                return {"status": "submitted", "request_id": request_id}
        raise ValueError("未找到该请求的结果，会话已关闭或结果已过期")

    def python_files(self):
        for original, relative in self.sources:
            original = Path(original)
            target = self.world_data / relative
            for base, dirs, files in os.walk(original):
                directory = Path(base)
                dirs[:] = [name for name in dirs if not name.startswith(".") and name != "__pycache__"
                           and not linked(directory / name)]
                for file in files:
                    source = directory / file
                    if file.lower().endswith(".py") and not file.startswith(".") and not linked(source):
                        yield source, target / source.relative_to(original)

    def python_snapshot(self):
        snapshot = {}
        for source, _ in self.python_files():
            try:
                stat = source.stat()
            except OSError:
                continue
            snapshot[source] = (stat.st_mtime_ns, stat.st_size)
        return snapshot

    def sync_python(self):
        # 通过游戏目录联接进图时，写入仍以测试副本的真实目录为边界。
        if self.world.resolve() != self.world_data or not self.world_data.is_dir():
            raise ValueError("当前测试存档入口已失效")
        behavior = self.world_data / "behavior_packs"
        copied = 0
        for source, destination in self.python_files():
            if not destination.is_relative_to(behavior) or destination.resolve() != destination or linked(destination):
                raise ValueError(f"测试脚本路径越界：{destination}")
            data = source.read_bytes()
            if destination.is_file() and destination.read_bytes() == data:
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                staged = Path(stream.name)
                stream.write(data)
            try:
                staged.replace(destination)
                copied += 1
                module, sides = script_module(self.world_data, destination, data)
                if module is not None:
                    for side in HOT_RELOAD_SIDES:
                        self.python_updates[side].pop(module["name"], None)
                    for side in sides:
                        self.python_updates[side][module["name"]] = module
            finally:
                staged.unlink(missing_ok=True)
        return copied
