# -*- coding: utf-8 -*-
import sys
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

    def write(self, value):
        part = as_unicode(value)[:self.limit]
        if part:
            self.parts.append(part)
            self.limit -= len(part)

    def flush(self):
        pass

    def getvalue(self):
        return u"".join(self.parts)


def run_script(code, namespace, limit=65536):
    captured = ScriptOutput(limit)
    stdout, stderr = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = captured
    try:
        exec code in namespace
    except Exception:
        traceback.print_exc()
        return False, captured.getvalue()
    finally:
        sys.stdout, sys.stderr = stdout, stderr
    return True, captured.getvalue()
