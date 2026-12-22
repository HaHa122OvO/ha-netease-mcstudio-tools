"跟踪一次游戏测试的启动阶段和进程资源。"
from dataclasses import dataclass
import os
import re
from time import monotonic

import pywintypes
import win32gui
import win32process


PREPARATION = ("检查工程", "准备独立测试存档", "复制并启用附加包", "写入测试配置", "启动游戏进程")
CLIENT_STEP = re.compile(rb"SerialWorkList \[OnAppStart\] (\w+) (starting|ending) step(?: \(([\d.]+) sec\))?")
LOADING_STATE = re.compile(rb"LoadingProgressTickingSystem::setLoadingState-LoadingState changed from (\w+) to (\w+)")
CLIENT_PHASES = {
    "initStep1": "初始化图形",
    "initializeFrameBuilder": "初始化帧构建器",
    "initLoadRendererAssets": "读取渲染资源",
    "initHttp": "初始化网络",
    "initUser": "初始化测试用户",
    "initPacks": "初始化模组包",
    "initWaitForSkinRepo": "加载皮肤资源",
    "initOreUISystem": "初始化游戏界面",
    "initOreUIRendering": "加载游戏界面渲染",
    "initWaitForResourceRepository": "等待资源库",
    "initLoadingBarMaterials": "加载进度界面材质",
    "waitForAudio": "等待音频初始化",
    "initWaitForContentManager": "等待游戏内容管理器",
}
WORLD_PHASES = (
    (b"_startLocalServer-Populate resource packs finished", "本地服务器已准备资源包"),
    (b"_startLocalServer: Creating new NetworkSession", "建立本地世界会话"),
    (b"[Server]Level-ServerResourcesLoadingStarted", "读取本地服务器资源"),
    (b"[Server]Level-LevelInitialized", "本地服务端世界已初始化"),
    (b"[Client]Level-LevelConstructed", "创建客户端世界"),
    (b"[Client]Level-LevelInitialized", "客户端世界已初始化，等待地形"),
)
MAX_STARTUP_READ = 256 * 1024
WORLD_LOAD_STEPS = len(WORLD_PHASES) + 2


class GameStartup:
    "读取启动阶段日志，和游戏日志的筛选及暂停状态独立。"

    def __init__(self):
        self.started = monotonic()
        self.changed = self.started
        self.index = 0
        self.stage = PREPARATION[0]
        self.detail = ""
        self.process_started = None
        self.finished = None
        self.ready = False
        self.offset = 0
        self.pending = b""
        self.world_loading = False
        self.world_step = 0
        self.terrain_ready = False
        self.ui_initialized = False
        self.requires_ui = False
        self.join_started = None
        self.client_timings = {}
        self.prep_timings = {}
        self.next_poll = 0.0

    def prepare(self, index, detail=""):
        now = monotonic()
        if index != self.index:
            self.prep_timings[self.stage] = now - self.changed
            self.index = index
            self.stage = PREPARATION[index]
            self.changed = now
        self.detail = detail

    def spawned(self):
        now = monotonic()
        self.prep_timings[self.stage] = now - self.changed
        self.process_started = now
        self.set_stage("游戏进程已创建", "等待客户端输出")

    def set_stage(self, stage, detail=""):
        if (stage, detail) != (self.stage, self.detail):
            self.changed = monotonic()
            self.stage, self.detail = stage, detail

    def confirm_world(self, detail):
        self.terrain_ready = True
        self.world_step = WORLD_LOAD_STEPS - 1
        if self.requires_ui and not self.ui_initialized:
            self.set_stage("地形加载完成，等待 UI 初始化", "UiInitFinished")
            return
        self.ready = True
        self.world_step = WORLD_LOAD_STEPS
        self.finished = monotonic()
        if self.requires_ui:
            self.set_stage("加入游戏完成，UI 已初始化", "UiInitFinished")
        else:
            self.set_stage("世界加载完成", detail)

    def begin_join(self, offset, *, requires_ui):
        self.join_started = monotonic()
        self.finished = None
        self.ready = self.terrain_ready = self.ui_initialized = False
        self.requires_ui = requires_ui
        self.offset = offset
        self.pending = b""
        self.next_poll = 0.0
        self.world_loading = True
        self.world_step = 0
        self.set_stage("正在加入游戏", "等待本地世界会话")

    def fail_join(self, message):
        if self.join_started is not None and not self.ready:
            self.finished = monotonic()
            self.set_stage("加入游戏失败", message)

    def progress_info(self):
        return {"stage": self.stage, "detail": self.detail, "ready": self.ready,
                "world_step": self.world_step, "world_steps": WORLD_LOAD_STEPS,
                "terrain_ready": self.terrain_ready, "ui_initialized": self.ui_initialized,
                "waiting_for_ui": self.requires_ui and self.terrain_ready and not self.ui_initialized,
                "launcher_timings": self.prep_timings.copy(), "client_timings": self.client_timings.copy()}

    def observe(self, line):
        if line.rstrip(b"\r").endswith(b"[HaTest] WorldLoaded"):
            self.confirm_world("客户端地形加载事件已确认")
            return
        if self.terrain_ready:
            return
        if match := CLIENT_STEP.search(line):
            step = match[1].decode("ascii", "replace")
            name = CLIENT_PHASES.get(step, "客户端初始化")
            if match[2] == b"starting":
                self.set_stage(name, step)
            elif match[3]:
                self.client_timings[step] = float(match[3])
                if self.detail == step:
                    self.set_stage(name, f"{step} · 已完成 {self.client_timings[step]:.2f} 秒")
            return
        if match := LOADING_STATE.search(line):
            previous, current = match.groups()
            if current == b"Done" and (self.world_loading or previous == b"BuildingTerrain"):
                self.confirm_world("游戏日志已确认")
            elif current == b"BuildingTerrain":
                self.world_loading = True
                self.world_step = max(self.world_step, len(WORLD_PHASES))
                self.set_stage("加载世界地形", "BuildingTerrain")
            else:
                self.set_stage("游戏加载阶段", current.decode("ascii", "replace"))
            return
        for step, (marker, title) in enumerate(WORLD_PHASES, 1):
            if marker in line:
                self.world_loading = True
                if step >= self.world_step:
                    self.world_step = step
                    self.set_stage(title)
                return

    def poll(self, path, exit_code, debug=None):
        if self.finished is not None or self.process_started is None:
            return
        now = monotonic()
        if exit_code is None and now < self.next_poll:
            return
        self.next_poll = now + 0.20
        if self.requires_ui and exit_code is None and debug is not None:
            self.ui_initialized = debug.ui_initialized()
            if self.terrain_ready or debug.terrain_loaded():
                self.confirm_world("客户端地形加载事件已确认")
                if self.ready:
                    return
        data = b""
        try:
            with path.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                if size < self.offset:
                    self.offset = 0
                    self.pending = b""
                stream.seek(self.offset)
                data = stream.read(MAX_STARTUP_READ)
            if data:
                self.offset += len(data)
                lines = (self.pending + data).split(b"\n")
                self.pending = lines.pop()[-2048:]
                for line in lines:
                    self.observe(line)
                    if self.ready:
                        return
        except OSError:
            pass
        if exit_code is not None and len(data) < MAX_STARTUP_READ:
            if self.pending:
                self.observe(self.pending)
                if self.ready:
                    return
            self.finished = now
            self.set_stage("游戏在加载完成前已退出", f"退出代码 {exit_code}")

    def summary(self):
        elapsed = (self.finished if self.finished is not None else monotonic()) - (self.join_started or self.started)
        current = f"{self.stage} · {elapsed:.1f} 秒"
        if self.detail:
            current += f" · {self.detail}"
        return current

    def timings(self):
        if self.process_started is None:
            return ""
        prep = self.process_started - self.started
        slow = sorted(self.client_timings, key=self.client_timings.get, reverse=True)[:2]
        parts = [f"启动器准备 {prep:.2f} 秒"]
        parts.extend(f"{CLIENT_PHASES.get(step, step)} {self.client_timings[step]:.2f} 秒"
                     for step in slow if self.client_timings[step] >= 0.1)
        return "  ·  ".join(parts)


@dataclass(frozen=True)
class ProcessResources:
    working_set: int
    peak_working_set: int
    cpu: float | None
    read_rate: float | None
    write_rate: float | None


class ProcessMonitor:
    "只在日志页可见时采样，基于游戏进程的原始句柄读取资源计数。"

    def __init__(self, process):
        self.process = process
        self.sampled_at = None
        self.last = None
        self.resources = None
        self.window = ""
        self.cores = os.cpu_count() or 1

    def sample(self, now):
        if self.sampled_at is not None and now - self.sampled_at < 1:
            return
        self.sampled_at = now
        if self.process.poll() is not None:
            self.window = "已关闭"
            return
        self.window = self.window_state()
        try:
            handle = int(self.process._handle)
            times = win32process.GetProcessTimes(handle)
            memory = win32process.GetProcessMemoryInfo(handle)
            io = win32process.GetProcessIoCounters(handle)
        except (OSError, pywintypes.error, AttributeError):
            self.resources = None
            self.last = None
            return
        current = (now, (times["KernelTime"] + times["UserTime"]) / 10_000_000,
                   io["ReadTransferCount"], io["WriteTransferCount"])
        cpu = read = write = None
        if self.last is not None:
            elapsed = now - self.last[0]
            cpu = 100 * max(0, current[1] - self.last[1]) / elapsed / self.cores
            read = max(0, current[2] - self.last[2]) / elapsed
            write = max(0, current[3] - self.last[3]) / elapsed
        self.last = current
        self.resources = ProcessResources(memory["WorkingSetSize"], memory["PeakWorkingSetSize"], cpu, read, write)

    def window_state(self):
        states = []

        def visit(hwnd, _):
            if win32gui.IsWindowVisible(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == self.process.pid:
                if hwnd == win32gui.GetForegroundWindow():
                    states.append(3)
                else:
                    states.append(1 if win32gui.IsIconic(hwnd) else 2)
            return True

        try:
            win32gui.EnumWindows(visit, None)
        except pywintypes.error:
            return "无法读取"
        return ("未创建可见窗口", "已最小化", "可见", "前台")[max(states, default=0)]
