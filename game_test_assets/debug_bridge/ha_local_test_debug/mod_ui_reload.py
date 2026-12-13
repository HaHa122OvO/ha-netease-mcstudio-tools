# -*- coding: utf-8 -*-
"在本地测试客户端重载 JSON UI 时恢复模组界面。"

from collections import namedtuple
import json
import os
from time import time
import traceback

import mod.client.extraClientApi as clientApi


UiSnapshot = namedtuple("UiSnapshot", "request manager definitions screens needs_hud expires_at")


def addon_definitions(manager):
    definitions = {}
    for key, definition in manager.screen_def.items():
        if isinstance(definition, (tuple, list)) and len(definition) == 4:
            cls = definition[0]
            if isinstance(cls, basestring) and cls and not cls.startswith(("mod.", "client.ui.")):
                definitions[key] = list(definition)
    return definitions


def open_screens(manager, definitions):
    stacks = (
        ("hud", getattr(manager, "_ui_stack", ()) or ()),
        ("hud", (getattr(manager, "_ui_bind", {}) or {}).values()),
        ("screen", (getattr(manager, "_ui_screen_stack", ()) or ())[1:]),
    )
    seen = set()
    screens = []
    for kind, nodes in stacks:
        for node in nodes:
            if id(node) in seen:
                continue
            key_getter = getattr(node, "get_org_key" if kind == "screen" else "get_def_key", None)
            if key_getter is None:
                continue
            key = key_getter()
            if key not in definitions or key == "NETEASE_FORBUTTONCANCEL":
                continue
            if kind == "screen" and (not isinstance(key, basestring) or ":" not in key):
                continue
            seen.add(id(node))
            # 兼容模组自行记录的原始创建参数，避免把旧界面对象带进新界面。
            params = getattr(node, "_mcdk_reload_param", None)
            if isinstance(params, dict):
                params = dict(params)
            elif kind == "hud":
                params = {"isHud": True, "inputMode": 0}
            else:
                params = None
            screens.append((kind, key, params))
    return screens


class ModUiReload(object):
    def __init__(self, directory):
        self.directory = directory
        self.snapshot = None
        self.hud_wait_until = None
        self.hud_next_check = 0

    def publish(self, phase, request, **fields):
        path = os.path.join(self.directory, "client.ui-" + phase)
        temporary = path + ".tmp"
        fields["request_id"] = request
        encoded = json.dumps(fields, ensure_ascii=True).encode("ascii")
        with open(temporary, "wb") as stream:
            stream.write(encoded)
        try:
            if os.path.isfile(path):
                os.remove(path)
            os.rename(temporary, path)
        finally:
            if os.path.isfile(temporary):
                os.remove(temporary)

    def prepare(self, request):
        if self.snapshot is not None:
            self.publish("prepared", request, success=False, message=u"上一次模组界面恢复尚未结束")
            return
        try:
            from client.ui import uiManager
            manager = uiManager.instance()
            definitions = addon_definitions(manager)
            screens = open_screens(manager, definitions)
        except Exception:
            traceback.print_exc()
            self.publish("prepared", request, success=False, message=u"无法读取当前 ModSDK 界面")
            return

        self.snapshot = UiSnapshot(request, manager, definitions, screens,
                                   any(kind == "hud" for kind, _, _ in screens), time() + 7)
        try:
            if definitions or screens:
                manager.clear_stack()
                manager.uninit()
            self.publish("prepared", request, success=True)
        except Exception:
            traceback.print_exc()
            self.restore(False)
            self.publish("prepared", request, success=False, message=u"暂停 ModSDK 界面失败，已尝试恢复")

    def on_reload(self):
        if self.snapshot is not None and self.hud_wait_until is None:
            self.hud_wait_until = time() + 1
            self.hud_next_check = 0

    def cancel(self, request):
        if self.snapshot is not None and self.snapshot.request == request and self.hud_wait_until is None:
            self.restore(False)

    def update(self):
        if self.snapshot is None:
            return
        now = time()
        if self.hud_wait_until is None:
            # 启动器退出或按键未被游戏处理时，客户端自行恢复界面。
            if now >= self.snapshot.expires_at:
                self.restore(False)
            return
        if now < self.hud_next_check:
            return
        self.hud_next_check = now + 0.05
        if now >= self.hud_wait_until or not self.snapshot.needs_hud:
            self.restore(True)
            return
        try:
            import gui
            ready = gui.get_layer("hud.hud_screen", "/variables_button_mappings_and_controls/main")
        except (AttributeError, ImportError, RuntimeError):
            ready = False
        if ready:
            self.restore(True)

    def restore(self, confirmed):
        snapshot, self.snapshot = self.snapshot, None
        manager = snapshot.manager
        self.hud_wait_until = None
        restored = 0
        registered = 0
        pushed = False
        failures = []
        if snapshot.definitions or snapshot.screens:
            # 清理重载或中途出错后留下的管理器状态，之后仍尝试初始化。
            try:
                manager.uninit()
            except Exception:
                traceback.print_exc()
            try:
                manager.init()
                manager.screen_def.update(snapshot.definitions)
                registered = len(snapshot.definitions)
            except Exception:
                traceback.print_exc()
                failures.append(u"ModSDK 界面管理器初始化失败")
            else:
                for kind, key, params in snapshot.screens:
                    try:
                        if kind == "hud":
                            node = manager.create_ui(snapshot.definitions[key], params)
                        else:
                            namespace, name = key.split(":", 1)
                            node = clientApi.PushScreen(namespace, name, params)
                        if node is None:
                            failures.append(key)
                        else:
                            restored += 1
                            pushed = pushed or kind == "screen"
                    except Exception:
                        traceback.print_exc()
                        failures.append(key)
                if not pushed:
                    try:
                        import gui
                        manager.set_input_mode(0)
                        gui.set_focus_forbit(0)
                    except Exception:
                        traceback.print_exc()
        self.publish("restored", snapshot.request, confirmed=confirmed, registered=registered,
                     restored=restored, total=len(snapshot.screens), failed=failures)
