# -*- coding: utf-8 -*-
import mod.server.extraServerApi as serverApi
from .local_bridge import LocalBridge

ServerSystem = serverApi.GetServerSystemCls()


class ServerDebugSystem(ServerSystem):
    def __init__(self, namespace, name):
        ServerSystem.__init__(self, namespace, name)
        self.bridge = LocalBridge("server", {"serverApi": serverApi, "system": self})

    def Update(self):
        self.bridge.poll()

    def Destroy(self):
        self.bridge.destroy()
