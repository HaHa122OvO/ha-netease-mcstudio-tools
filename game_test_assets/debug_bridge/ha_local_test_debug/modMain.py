# -*- coding: utf-8 -*-
import os

from mod.common.mod import Mod

NAMESPACE = "ha_local_test_debug"


@Mod.Binding(name=NAMESPACE, version="1.0.0")
class LocalTestMod(object):
    @Mod.InitClient()
    def init_client(self):
        if not os.getenv("HA_LOCAL_TEST_DEBUG_DIR") or not os.getenv("HA_LOCAL_TEST_DEBUG_TOKEN"):
            return
        import mod.client.extraClientApi as api
        api.RegisterSystem(NAMESPACE, "client", NAMESPACE + ".client_system.ClientDebugSystem")

    @Mod.InitServer()
    def init_server(self):
        if not os.getenv("HA_LOCAL_TEST_DEBUG_DIR") or not os.getenv("HA_LOCAL_TEST_DEBUG_TOKEN"):
            return
        import mod.server.extraServerApi as api
        api.RegisterSystem(NAMESPACE, "server", NAMESPACE + ".server_system.ServerDebugSystem")
