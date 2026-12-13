"菜单 MCP 和命令行共用的性能采样请求"
from dataclasses import dataclass, field
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from performance.tracy import (Capture, CaptureCancelled, GameTarget, capture_functions, find_targets, game_listeners,
                           sample_fps, sample_performance)


CAPTURES = {
    "capture_game_functions": capture_functions,
    "sample_game_fps": sample_fps,
}
PERFORMANCE_RESULT = "get_game_performance_result"
PERFORMANCE_STOP = "stop_game_performance"
PERFORMANCE_TARGETS = "list_performance_targets"
PERFORMANCE_ACTIONS = {*CAPTURES, PERFORMANCE_RESULT, PERFORMANCE_STOP, PERFORMANCE_TARGETS}
TARGET_FIELDS = {
    "session_id": {"type": "string"},
    "pid": {"type": "integer", "minimum": 1},
    "seconds": {"type": "integer", "default": 5, "minimum": 1, "maximum": 60},
}
RESULT_FIELDS = {
    "limit": {"type": "integer", "default": 30, "minimum": 1, "maximum": 500},
    "query": {"type": "string"},
    "baseline_id": {"type": "string"},
}
REQUEST = {"request_id": {"type": "string"}}


def performance_tool(name, description, properties, *, required=(), read_only=False):
    return {
        "name": name, "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": list(required)},
        "annotations": {"readOnlyHint": read_only},
    }


PERFORMANCE_TOOLS = (
    performance_tool(PERFORMANCE_TARGETS, "列出本机可选的游戏进程、测试会话、Tracy 端口和 FPS 调试连接状态",
                     {}, read_only=True),
    performance_tool("capture_game_functions",
                     "提交 Tracy 函数耗时采样。默认最近的运行会话，可指定 session_id 或 PID。用返回的 request_id 查询结果",
                     TARGET_FIELDS),
    performance_tool("sample_game_fps",
                     "提交 FPS 采样，需要已连接本地调试的游戏测试。用返回的 request_id 查询结果",
                     TARGET_FIELDS),
    performance_tool(PERFORMANCE_RESULT,
                     "查询性能采样进度或结果。函数耗时结果可按名称和路径筛选，可用另一份已完成采样的 request_id 作为 baseline_id",
                     {**REQUEST, **RESULT_FIELDS}, required=("request_id",), read_only=True),
    performance_tool(PERFORMANCE_STOP, "停止菜单提交的性能采样", REQUEST, required=("request_id",)),
)


@dataclass
class PerformanceRequest:
    target: GameTarget
    action: str
    seconds: int
    cancel: Event = field(default_factory=Event)
    worker: Thread | None = None
    message: str = "正在连接游戏…"
    status: str = "running"
    result: Capture | tuple[float, ...] | None = None


def function_results(capture, limit, query, baseline):
    times = {(row.name, row.source, row.line): row.own_ms for row in baseline.rows} if baseline else {}
    normalize = baseline is not None and baseline.seconds != capture.seconds
    rows = []
    matching = 0
    for row in capture.rows:
        if query and query not in f"{row.name} {row.source}".casefold():
            continue
        matching += 1
        if len(rows) == limit:
            continue
        data = {"name": row.name, "source": row.source, "line": row.line, "own_ms": row.own_ms,
                "total_ms": row.total_ms, "calls": row.calls,
                "average_own_ms": row.own_ms / row.calls if row.calls else 0.0}
        if baseline is not None:
            old = times.get((row.name, row.source, row.line))
            if old is None:
                delta = None
            elif normalize:
                delta = row.own_ms / capture.seconds - old / baseline.seconds
            else:
                delta = row.own_ms - old
            data["own_delta"] = delta
        rows.append(data)
    result = {"port": capture.port, "frames": capture.frames, "zones": capture.zones, "matching": matching,
              "total_functions": len(capture.rows), "rows": rows}
    if baseline is not None:
        result["own_delta_unit"] = "ms/s" if normalize else "ms"
    return result


class PerformanceCommands:
    def __init__(self, sessions):
        self.sessions = sessions
        self.requests = {}
        self.lock = Lock()
        self.closed = False

    def call(self, name, args):
        if name == PERFORMANCE_RESULT:
            return self.result(args)
        if name == PERFORMANCE_STOP:
            with self.lock:
                job = self.get_request(args.get("request_id"))
                if job.status == "running":
                    job.cancel.set()
                    job.message = "正在停止…"
                return self.describe(args["request_id"], job)

        sessions = tuple(self.sessions())
        listeners = game_listeners()
        targets = find_targets(sessions, listeners)
        if name == PERFORMANCE_TARGETS:
            session_ids = {session.process.pid: session.world.name for session in sessions
                           if session.exit_state != "closing" and session.process.poll() is None}
            return [{"pid": target.pid, "name": target.label, "session_id": session_ids.get(target.pid),
                     "tracy_ports": sorted(listeners.get(target.pid, ())),
                     "fps_ready": target.debug is not None and target.debug.ready("client")} for target in targets]
        return self.submit(name, args, targets, sessions)

    def submit(self, name, args, targets, sessions):
        seconds = args.get("seconds", 5)
        if type(seconds) is not int or not 1 <= seconds <= 60:
            raise ValueError("采样时长应为 1–60 秒")
        session_id, pid = args.get("session_id"), args.get("pid")
        active = {session.world.name: session.process.pid for session in sessions
                  if session.exit_state != "closing" and session.process.poll() is None}
        if session_id is not None:
            if not isinstance(session_id, str) or session_id not in active:
                raise ValueError("找不到正在运行的测试会话")
            if pid is not None:
                raise ValueError("请选择 session_id 或 pid")
            pid = active[session_id]
        if pid is None:
            if active:
                pid = next(reversed(active.values()))
            elif len(targets) == 1:
                pid = targets[0].pid
        if type(pid) is not int or pid <= 0:
            raise ValueError("请先启动测试，或从 list_performance_targets 选择 PID")
        target = next((item for item in targets if item.pid == pid), None)
        if target is None:
            raise ValueError("找不到所选的游戏进程")
        if name == "sample_game_fps" and (target.debug is None or not target.debug.ready("client")):
            raise ValueError("FPS 采样需要菜单启动、启用本地调试并已进入测试世界")
        with self.lock:
            if self.closed:
                raise ValueError("菜单正在关闭")
            if any(job.target.pid == pid and job.status == "running" for job in self.requests.values()):
                raise ValueError("此游戏正在进行性能采样")
            request_id = uuid4().hex
            job = PerformanceRequest(target, name, seconds)
            job.worker = Thread(target=self.run, args=(job,), daemon=True)
            self.requests[request_id] = job
            try:
                job.worker.start()
            except RuntimeError:
                del self.requests[request_id]
                raise ValueError("无法启动性能采样线程") from None
            return self.describe(request_id, job)

    def run(self, job):
        def notify(message):
            with self.lock:
                if not job.cancel.is_set():
                    job.message = message

        result = None
        try:
            result = sample_performance(CAPTURES[job.action], job.target, job.seconds, job.cancel, notify)
        except CaptureCancelled:
            status, message = "cancelled", "已停止采样"
        except Exception as error:
            status, message = "failed", str(error) or type(error).__name__
        else:
            status, message = "completed", "采样完成"
        with self.lock:
            job.status, job.message, job.result = status, message, result
            finished = [key for key, request in self.requests.items() if request.status != "running"]
            for key in finished[:-12]:
                del self.requests[key]

    def get_request(self, request_id):
        if not isinstance(request_id, str) or request_id not in self.requests:
            raise ValueError("找不到性能采样请求")
        return self.requests[request_id]

    @staticmethod
    def describe(request_id, job):
        return {"request_id": request_id, "status": job.status, "message": job.message,
                "pid": job.target.pid, "seconds": job.seconds, "action": job.action}

    def result(self, args):
        request_id = args.get("request_id")
        limit, query = args.get("limit", 30), args.get("query", "")
        if type(limit) is not int or not 1 <= limit <= 500 or not isinstance(query, str):
            raise ValueError("limit 应为 1–500 的整数，query 应为字符串")
        with self.lock:
            job = self.get_request(request_id)
            response = self.describe(request_id, job)
            value = job.result
            baseline_id = args.get("baseline_id")
            baseline = self.get_request(baseline_id).result if baseline_id is not None else None
            if baseline_id is not None and (job.action != "capture_game_functions" or not isinstance(baseline, Capture)):
                raise ValueError("基准必须是一份已完成的函数耗时采样")
        if response["status"] == "completed":
            if isinstance(value, Capture):
                response.update(function_results(value, limit, query.strip().casefold(), baseline))
            else:
                ordered = sorted(value)
                count = len(ordered)
                response.update(average_fps=sum(value)/count, min_fps=ordered[0], max_fps=ordered[-1],
                                p5_fps=ordered[(count-1)*5//100], samples=value)
        return response

    def close(self):
        with self.lock:
            self.closed = True
            running = [job for job in self.requests.values() if job.status == "running"]
            for job in running:
                job.cancel.set()
        deadline = monotonic() + 2
        for job in running:
            job.worker.join(timeout=max(0, deadline - monotonic()))

