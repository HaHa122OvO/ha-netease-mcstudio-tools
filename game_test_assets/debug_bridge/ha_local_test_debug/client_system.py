# -*- coding: utf-8 -*-
import os
from uuid import uuid4

import mod.client.extraClientApi as clientApi
from .local_bridge import LocalBridge, UI_INIT_SIGNAL, UI_STACK_SIGNAL, WORLD_LOADED_SIGNAL
from .mod_ui_reload import ModUiReload
from .world_control import install_world_control

ClientSystem = clientApi.GetClientSystemCls()
UI_RELOAD_EVENT = "UIDefReloadSceneStackAfter"


class ClientDebugSystem(ClientSystem):
    def __init__(self, namespace, name):
        ClientSystem.__init__(self, namespace, name)
        self.bridge = LocalBridge("client", {"clientApi": clientApi, "system": self})
        self.stack_dirty = False
        namespace, system = clientApi.GetEngineNamespace(), clientApi.GetEngineSystemName()
        self.ListenForEvent(namespace, system, "OnLocalPlayerStopLoading", self, self.on_world_loaded)
        self.ListenForEvent(namespace, system, "UiInitFinished", self, self.on_ui_initialized)
        self.ListenForEvent(namespace, system, "PushScreenEvent", self, self.on_stack_changed)
        self.ListenForEvent(namespace, system, "PopScreenAfterClientEvent", self, self.on_stack_changed)
        self.ui_reload_events = None
        self.mod_ui_reload = ModUiReload(self.bridge.dir)
        if self.bridge.dir and self.bridge.token:
            install_world_control(self, self.bridge.dir, self.bridge.token)
            try:
                from common import eventUtil
                events = eventUtil.instance
                events.ListenForEngineClient(UI_RELOAD_EVENT, self, self.on_ui_reloaded)
                self.ui_reload_events = events
                self.on_ui_reloaded(None)
            except (ImportError, AttributeError, RuntimeError):
                pass

    def on_ui_reloaded(self, _event):
        self.mod_ui_reload.on_reload()
        try:
            path = os.path.join(self.bridge.dir, "client.ui-reloaded")
            with open(path, "wb") as signal:
                signal.write(uuid4().hex.encode("ascii"))
        except (IOError, OSError):
            pass

    def on_world_loaded(self, _event):
        self.write_signal(WORLD_LOADED_SIGNAL)
        print("[HaTest] WorldLoaded")

    def on_ui_initialized(self, _event):
        self.write_signal(UI_INIT_SIGNAL)
        self.stack_dirty = True

    def on_stack_changed(self, _event):
        self.stack_dirty = True

    def write_signal(self, name, value=b"1"):
        if not self.bridge.dir or not self.bridge.token:
            return False
        try:
            with open(os.path.join(self.bridge.dir, name), "wb") as stream:
                stream.write(value)
            return True
        except (IOError, OSError):
            return False

    def Update(self):
        if self.stack_dirty:
            # 将同一帧中的栈变化合并，回调退出后再通知桌面读取。
            self.stack_dirty = not self.write_signal(UI_STACK_SIGNAL, uuid4().hex.encode("ascii"))
        self.bridge.poll()
        self.mod_ui_reload.update()

    def Destroy(self):
        try:
            if self.ui_reload_events is not None:
                self.ui_reload_events.UnListenForEngineClient(UI_RELOAD_EVENT, self, self.on_ui_reloaded)
        finally:
            try:
                self.bridge.clear_client_signals()
                self.bridge.destroy()
            finally:
                self.UnListenAllEvents()
