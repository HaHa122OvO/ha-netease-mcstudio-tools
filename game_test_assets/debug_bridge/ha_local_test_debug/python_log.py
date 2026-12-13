# -*- coding: utf-8 -*-
"在本地测试系统运行期间为游戏解释器的输出流添加标记。"
import sys
from threading import RLock


class TaggedStream(object):
    def __init__(self, original):
        self.original = original
        self.buffer = ""
        self.lock = RLock()

    def __getattr__(self, name):
        return getattr(self.original, name)

    def _emit(self, line):
        self.original.write(("[Python] " + line + "\n") if line.strip() else "\n")

    def write(self, text):
        if isinstance(text, unicode):
            text = text.encode("utf-8")
        with self.lock:
            lines = (self.buffer + text).split("\n")
            self.buffer = lines.pop()
            for line in lines:
                self._emit(line)
            if len(self.buffer) >= 65536:
                self._emit(self.buffer)
                self.buffer = ""

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def flush(self):
        with self.lock:
            if self.buffer:
                self._emit(self.buffer)
                self.buffer = ""
            flush = getattr(self.original, "flush", None)
            if flush:
                flush()


_users = 0
_stdout = None
_stderr = None


def acquire():
    global _users, _stdout, _stderr
    if _users == 0:
        _stdout = TaggedStream(sys.stdout)
        _stderr = TaggedStream(sys.stderr)
        sys.stdout = _stdout
        sys.stderr = _stderr
    _users += 1


def release():
    global _users, _stdout, _stderr
    if _users == 0:
        return
    _users -= 1
    if _users:
        return
    for name, wrapper in (("stdout", _stdout), ("stderr", _stderr)):
        if getattr(sys, name) is wrapper:
            setattr(sys, name, wrapper.original)
        try:
            wrapper.flush()
        except (OSError, ValueError, IOError):
            pass
    _stdout = _stderr = None
