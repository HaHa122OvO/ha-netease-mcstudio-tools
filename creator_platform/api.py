"网易平台的 Python 适配层，复用本应用的 Windows 登录会话。"
from base64 import b64decode
from hashlib import sha256
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pywintypes
import win32cred
import win32crypt


ORIGIN = "https://mcdev.webapp.163.com"
API = "https://mc-launcher.webapp.163.com"
SESSION_KEY = "login_session_v1"


class PortalError(Exception):
    def __init__(self, message, code="", details=None):
        super().__init__(message)
        self.code = code
        self.details = details


def session_headers(home):
    scope = sha256(str(home.absolute()).lower().encode("utf-8")).hexdigest()[:16]
    target = f"mcdev_income:{scope}:{SESSION_KEY}"

    def credential(name):
        return win32cred.CredRead(name, win32cred.CRED_TYPE_GENERIC, 0)["CredentialBlob"]

    try:
        try:
            blob = credential(target)
            data = json.loads(blob)
            chunks = data.get("__mcdev_chunks__")
            if type(chunks) is int and 0 < chunks <= 64 and len(data) == 1:
                data = json.loads(b"".join(credential(f"{target}#{i}") for i in range(chunks)))
        except pywintypes.error as error:
            if error.winerror not in (1168, 1312):
                raise
            saved = json.loads((home / "session.dpapi").read_bytes())
            _, raw = win32crypt.CryptUnprotectData(
                b64decode(saved[SESSION_KEY], validate=True), target.encode("utf-8"), None, None, 1,
            )
            data = json.loads(raw)
        if not isinstance(data, dict) or int(data["expires_at"]) <= time.time() * 1000:
            raise ValueError
        token = data.get("token") if data.get("kind") == "oversea" else None
        cookies = {"oversea_authcode": token} if token else data["cookies"]
        if not isinstance(cookies, dict):
            raise ValueError
        cookie = "; ".join(
            f"{key}={value}" for key, value in cookies.items()
            if re.fullmatch(r"[A-Za-z0-9_.-]+", key) and isinstance(value, str)
            and re.fullmatch(r"[!-~]+", value) and ";" not in value
        )
        if not cookie:
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, pywintypes.error):
        raise PortalError("登录会话已失效，请重新登录。", "auth_required") from None
    headers = {"Cookie": cookie, "Accept": "application/json", "Origin": ORIGIN, "Referer": ORIGIN + "/"}
    if token:
        headers["ACCOUNT-TOKEN"] = token
    return headers


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _platform_message(data):
    if not isinstance(data, dict):
        return ""
    for resource in (data, data.get("data")):
        if isinstance(resource, dict):
            for key in ("msg", "message", "error"):
                value = resource.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()[:400]
    return ""


def request(home, path, *, params=None, body=None, method=None, timeout=12):
    headers = session_headers(home)
    if body is not None:
        headers["Content-Type"] = "application/json;charset=UTF-8"
    query = "?" + urlencode(params) if params else ""
    encoded = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = Request(API + path + query, headers=headers, data=encoded,
                  method=method or ("PUT" if body is not None else "GET"))
    try:
        with build_opener(_NoRedirect()).open(req, timeout=timeout) as response:
            data = json.load(response)
    except HTTPError as error:
        if error.code == 401 or (error.code == 403 and method != "POST"):
            raise PortalError("会话已过期，请重新登录。", "auth_expired") from None
        if error.code < 500:
            message = ""
            if method == "POST":
                try:
                    message = _platform_message(json.loads(error.read(65536)))
                except (OSError, ValueError):
                    pass
            raise PortalError(message or f"平台拒绝了这次操作（HTTP {error.code}）。", "platform_rejected") from None
        data = None
    except (URLError, OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        if body is not None:
            raise PortalError("提交结果待确认，请重新打开配置核对。"
                              if method == "POST" else "回复结果待确认，请先刷新列表核对。", "outcome_unknown")
        raise PortalError("暂时无法读取平台数据。", "request_failed")
    if data.get("status") in ("no_login", "unauthorized"):
        raise PortalError("会话已过期，请重新登录。", "auth_expired")
    if data.get("status") != "ok":
        raise PortalError(_platform_message(data) or "平台拒绝了这次操作。", "platform_rejected")
    return data.get("data")


def update_mailbox(home, action, mail_ids=()):
    if action == "read_all":
        return request(home, "/mailbox/read_mail/", method="POST", timeout=30,
                       body={"read_all": True, "mail_id_list": []})
    if action == "delete_read" and mail_ids:
        return request(home, "/mailbox/delete_many/", method="POST", timeout=30,
                       body={"mail_id_list": list(mail_ids)})
    raise ValueError("请选择要删除的已读邮件")


def player_messages(home, operation, kind, *arguments, content=None):
    if kind not in ("comment", "feedback"):
        raise PortalError("无效的玩家记录类型。")
    path = f"/items/{kind}/pe/"
    if operation == "reply":
        identifier, = arguments
        content = (content or "").strip()
        if (not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier)
                or not 0 < len(content.encode("utf-16-le")) // 2 <= (100 if kind == "comment" else 500)):
            raise PortalError("请检查回复文字长度和记录编号。", "invalid_input")
        request(home, path + identifier + "/reply", body={"content": content})
        return {"replied": True}
    start, span, order, query = arguments
    params = {"start": start, "span": span}
    if order == "ASC":
        params["order"] = order
    if query.strip():
        params["fuzzy_key"] = query.strip()
    data = request(home, path, params=params)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list) or not isinstance(data.get("count"), (int, float)):
        raise PortalError("玩家记录列表格式异常。")
    return {"items": data["data"], "total": data["count"]}
