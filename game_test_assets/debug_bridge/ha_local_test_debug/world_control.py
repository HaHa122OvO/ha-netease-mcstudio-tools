# -*- coding: utf-8 -*-
import json
import os
import traceback
from time import time

from .script_output import as_unicode


class WorldControl(object):
    "在客户端应用的计时器上处理存档切换，退出世界后继续监听。"
    def __init__(self, directory, token, level_id, engine):
        self.directory = directory
        self.token = token
        self.level_id = level_id
        self.engine = engine
        # 存档重载会清空模组全局变量，应用计时器仍持有此实例。
        self.files = os
        self.codec = json
        self.now = time
        self.format_error = traceback.format_exc
        self.to_unicode = as_unicode
        self.request = os.path.join(directory, "world.json")
        self.result = os.path.join(directory, "world.result")
        self.client_ready = os.path.join(directory, "client.ready")
        self.ready = os.path.join(directory, "world.ready")
        self.announced = False
        self.pending = None
        self.reply = None

    def respond(self, request_id, success, message):
        self.pending = None
        self.reply = {"request_id": request_id, "success": success, "message": message}

    def poll(self):
        if not self.files.path.isdir(self.directory):
            return False
        try:
            if not self.announced:
                with open(self.ready, "wb") as stream:
                    stream.write("1")
                self.announced = True
            self.update()
            if self.reply is not None and not self.files.path.isfile(self.result):
                temporary = self.result + ".tmp"
                with open(temporary, "wb") as stream:
                    stream.write(self.codec.dumps(self.reply))
                self.files.rename(temporary, self.result)
                self.reply = None
        except (IOError, OSError, ValueError):
            # 桌面端可能正在移除请求或清理会话目录。
            pass
        return True

    def update(self):
        if self.pending is not None:
            request_id, joining, expires = self.pending
            if self.files.path.isfile(self.client_ready) == joining:
                self.respond(request_id, True, u"测试存档已连接" if joining else u"已退出测试存档")
            elif self.now() >= expires:
                self.respond(request_id, False, u"游戏未完成存档切换")
            return
        if self.reply is not None or self.files.path.isfile(self.result) or not self.files.path.isfile(self.request):
            return
        with open(self.request, "rb") as stream:
            command = self.codec.load(stream)
        self.files.remove(self.request)
        if command.get("token") != self.token:
            return
        request_id, expires = command["request_id"], command["expires"]
        action = command.get("action")
        if self.now() >= expires:
            self.respond(request_id, False, u"存档切换请求已过期")
            return
        if action not in ("start_local_game", "quit_local_game"):
            self.respond(request_id, False, u"未知的存档操作")
            return
        joining = action == "start_local_game"
        if self.files.path.isfile(self.client_ready) == joining:
            self.respond(request_id, False, u"测试存档已连接" if joining else u"当前没有可退出的测试存档")
            return
        try:
            result = self.engine.start_local_game(self.level_id) if joining else self.engine.quit_local_game()
        except Exception:
            detail = self.to_unicode(self.format_error().strip().splitlines()[-1])
            self.respond(request_id, False, detail)
            return
        if result is False:
            self.respond(request_id, False, u"游戏拒绝执行存档切换")
        else:
            self.pending = (request_id, joining, expires)


def install_world_control(system, directory, token):
    world = os.getenv("HA_LOCAL_TEST_WORLD", "")
    level_id = os.path.basename(os.path.normpath(world))
    if not level_id.startswith("ha_test_"):
        return
    try:
        import clientlevel
        app = system._GetApp()
        previous = getattr(app, "_ha_test_world_control", None)
        if previous is not None and (previous.directory, previous.token) == (directory, token):
            return
        control = WorldControl(directory, token, level_id, clientlevel)
        if not hasattr(app, "_ha_test_world_control"):
            def poll_current():
                # 一个进程只保留一个轮询。桌面端回收会话目录后释放旧控制器。
                current = app._ha_test_world_control
                if current is not None and not current.poll():
                    app._ha_test_world_control = None

            app.GetClientCocosTimer().addRepeatTimer(0.15, poll_current)
        app._ha_test_world_control = control
    except (ImportError, AttributeError, IOError, OSError, RuntimeError) as error:
        print("[HaTest] WorldControl: %r" % (error,))
