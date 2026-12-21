# -*- coding: utf-8 -*-
import sys
from thread import get_ident
from threading import RLock
import traceback


def as_unicode(value):
    if isinstance(value, str):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return value.decode("gb18030", "replace")
    return value


class ScriptOutput(object):
    def __init__(self, limit):
        self.limit = limit
        self.parts = []
        self.truncated = False

    def write(self, value):
        value = as_unicode(value)
        part = value[:self.limit]
        self.truncated = self.truncated or len(part) != len(value)
        if part:
            self.parts.append(part)
            self.limit -= len(part)

    def flush(self):
        pass

    def getvalue(self):
        return u"".join(self.parts)


class ExecutionStream(object):
    def __init__(self, previous, captured):
        self.previous = previous
        self.captured = captured
        self.owner = get_ident()

    def __getattr__(self, name):
        return getattr(self.previous, name)

    def write(self, value):
        stream = self.captured if get_ident() == self.owner else self.previous
        return stream.write(value)

    def writelines(self, values):
        for value in values:
            self.write(value)

    def flush(self):
        if get_ident() != self.owner:
            self.previous.flush()


_EXECUTION_LOCK = RLock()


def output_fields(text, truncated=False):
    return {"output": text, "output_lines": text.splitlines(), "output_truncated": truncated}


def run_script(code, namespace, limit=65536, output=None):
    with _EXECUTION_LOCK:
        captured = ScriptOutput(limit)
        stdout, stderr = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = ExecutionStream(stdout, captured), ExecutionStream(stderr, captured)
        success = True
        try:
            exec code in namespace
        except (Exception, SystemExit):
            success = False
            captured.write(traceback.format_exc())
        finally:
            sys.stdout, sys.stderr = stdout, stderr
        text = captured.getvalue()
        if output is not None:
            output.update(output_fields(text, captured.truncated))
        return success, text
