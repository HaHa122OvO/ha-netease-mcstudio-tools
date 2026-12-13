# -*- coding: utf-8 -*-
from collections import deque
import json
from itertools import count

from .script_output import run_script


class EventCapture(object):
    def __init__(self, system, namespace):
        self.system = system
        self.globals = namespace
        self.listeners = {}
        self.records = deque(maxlen=128)
        self.sequence = count(1)
        self.callback_ids = count(1)

    @staticmethod
    def event_info(key):
        namespace, system_name, event_name = key
        return {"namespace": namespace, "system_name": system_name, "event_name": event_name}

    @staticmethod
    def snapshot(args):
        try:
            value = json.dumps(args, ensure_ascii=True)
        except (TypeError, ValueError, OverflowError, RuntimeError):
            value = repr(args)
        else:
            if len(value) <= 768:
                return {"args": json.loads(value)}
        if isinstance(value, str):
            value = value.decode("utf-8", "replace")
        return {"args_preview": value[:768]}

    def registration_args(self, key, handle):
        identifiers = tuple(value.encode("utf-8") if isinstance(value, unicode) else value for value in key)
        return identifiers + (self.system, handle, 0)

    def listen(self, key, callback_code):
        if key in self.listeners:
            return {"listener": self.event_info(key), "status": "already_listening"}
        if len(self.listeners) >= 32:
            raise ValueError("At most 32 listeners per side")
        code = compile(callback_code, "<HaLocalTestEvent>", "exec") if callback_code else None

        def handle(args):
            record = self.event_info(key)
            record.update(self.snapshot(args))
            if code is not None:
                success, output = run_script(code, dict(self.globals, args=args), limit=768)
                record.update(success=success, output=output)
            record["sequence"] = next(self.sequence)
            self.records.append(record)

        # 部分引擎版本按回调名称从监听对象上取函数
        handle.__name__ = "_ha_debug_event_%d" % next(self.callback_ids)
        setattr(self.system, handle.__name__, handle)
        try:
            if self.system.ListenForEvent(*self.registration_args(key, handle)) is False:
                raise ValueError("ListenForEvent rejected: %s" % ":".join(key))
        except Exception:
            delattr(self.system, handle.__name__)
            raise
        self.listeners[key] = handle
        return {"listener": self.event_info(key), "status": "listening"}

    def unlisten(self, key=None):
        removed = []
        for item in sorted(self.listeners):
            if key is not None and item != key:
                continue
            handle = self.listeners[item]
            if self.system.UnListenForEvent(*self.registration_args(item, handle)) is False:
                raise ValueError("UnListenForEvent rejected: %s" % ":".join(item))
            del self.listeners[item]
            delattr(self.system, handle.__name__)
            removed.append(self.event_info(item))
        return {"removed": removed}

    def get_log(self, key, after, limit):
        matches = [row for row in self.records if row["sequence"] > after and
                   (key is None or all(row[name] == value for name, value in self.event_info(key).items()))]
        return {"events": matches[:limit], "has_more": len(matches) > limit,
                "next_after": matches[min(limit, len(matches)) - 1]["sequence"] if matches else after,
                "oldest_sequence": self.records[0]["sequence"] if self.records else None}

    def run(self, action, options):
        event = options.get("event_name")
        key = (options["namespace"], options["system_name"], event) if event else None
        if action == "listen_event":
            return self.listen(key, options.get("callback_code"))
        if action == "unlisten_event":
            return self.unlisten(key)
        if action == "list_event_listeners":
            return {"listeners": [self.event_info(key) for key in sorted(self.listeners)]}
        if action == "get_event_log":
            return self.get_log(key, options["after"], options["limit"])
        raise ValueError("Unknown event action")
