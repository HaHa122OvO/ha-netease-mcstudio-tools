# -*- coding: utf-8 -*-
import os
from uuid import uuid4

import mod.client.extraClientApi as clientApi
from .local_bridge import LocalBridge
from .mod_ui_reload import ModUiReload
from .world_control import install_world_control

ClientSystem = clientApi.GetClientSystemCls()
UI_RELOAD_EVENT = "UIDefReloadSceneStackAfter"


class ClientDebugSystem(ClientSystem):
    def __init__(self, namespace, name):
        ClientSystem.__init__(self, namespace, name)
        self.bridge = LocalBridge("client", {"clientApi": clientApi, "system": self})
        self.ListenForEvent(clientApi.GetEngineNamespace(), clientApi.GetEngineSystemName(),
                            "OnLocalPlayerStopLoading", self, self.on_world_loaded)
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
        print("[HaTest] WorldLoaded")

    def Update(self):
        self.bridge.poll()
        self.mod_ui_reload.update()

    def Destroy(self):
        try:
            if self.ui_reload_events is not None:
                self.ui_reload_events.UnListenForEngineClient(UI_RELOAD_EVENT, self, self.on_ui_reloaded)
        finally:
            try:
                self.bridge.destroy()
            finally:
                self.UnListenAllEvents()
