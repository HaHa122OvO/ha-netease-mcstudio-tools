"显示和保存本机 MCP 的连接设置。"
import json
import secrets
from tempfile import NamedTemporaryFile
from pathlib import Path
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed

from bedrock_ui.dialogs import CenteredDialog
from bedrock_ui.widgets import button, dropdown, text_input


def format_connection(port, token, format_name):
    url = f"http://127.0.0.1:{port}/mcp"
    header = f"Bearer {token}"
    if format_name == "TOML":
        return (f"[mcp_servers.ha-developer-menu]\nurl = {json.dumps(url)}\nenabled = true\n\n"
                f"[mcp_servers.ha-developer-menu.http_headers]\nAuthorization = {json.dumps(header)}\n")
    return json.dumps({"mcpServers": {"ha-developer-menu": {"url": url, "headers": {"Authorization": header}}}}, indent=2)


def save_mcp_settings(path, enabled, port, token):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".mcp-", mode="w", encoding="utf-8", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"enabled": enabled, "port": port, "token": token}, stream, indent=2)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class McpConfigDialog(CenteredDialog):
    def __init__(self, app):
        super().__init__(app.window, "MCP 连接配置")
        self.app = app
        self.geometry("650x420")
        form = themed.Frame(self, padding=14)
        form.pack(fill="both", expand=True)
        row = themed.Frame(form)
        row.pack(fill="x", pady=(0, 8))
        themed.Label(row, text="本机端口").pack(side="left")
        self.port = widgets.StringVar(master=self, value=str(app.mcp_port))
        text_input(row, textvariable=self.port, width=10).pack(side="left", padx=7)
        themed.Label(row, text="格式").pack(side="left", padx=(12, 0))
        self.format = dropdown(row, values=("JSON", "TOML"), width=9)
        self.format.current(1)
        self.format.pack(side="left", padx=7)

        self.token = app.mcp_token
        self.token_value = widgets.StringVar(master=self, value=self.token)
        key_row = themed.Frame(form)
        key_row.pack(fill="x", pady=(0, 8))
        themed.Label(key_row, text="访问密钥").pack(side="left")
        text_input(key_row, textvariable=self.token_value, show="*", state="readonly").pack(side="left", fill="x", expand=True, padx=7)
        button(key_row, "重新生成", self.regenerate).pack(side="right")

        self.preview = widgets.Text(form, height=11, wrap="none", font=("Consolas", 10))
        self.preview.pack(fill="both", expand=True)
        self.note = themed.Label(form, wraplength=570)
        self.note.pack(anchor="w", pady=(6, 2))
        actions = themed.Frame(form)
        actions.pack(fill="x")
        button(actions, "关闭", self.dismiss).pack(side="right")
        button(actions, "保存并复制", lambda: self.apply(True), style="Action.TButton").pack(side="right", padx=6)
        button(actions, "保存设置", lambda: self.apply(False)).pack(side="right")
        self.format.bind("<<ComboboxSelected>>", lambda _: self.update_preview())
        self.port.trace_add("write", lambda *_: self.update_preview())
        self.bind("<Escape>", lambda _: self.dismiss())
        self.update_preview()
        self.show()

    def regenerate(self):
        self.token = secrets.token_urlsafe(24)
        self.token_value.set(self.token)
        self.update_preview()
        self.note.configure(text="保存后新密钥生效，已连接的客户端需更新配置。")

    def read_port(self):
        value = self.port.get().strip()
        if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 65535:
            raise ValueError("端口应为 1 到 65535 的整数")
        return int(value)

    def update_preview(self):
        try:
            preview = format_connection(self.read_port(), self.token, self.format.get())
        except ValueError as error:
            preview = str(error)
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", preview)
        self.preview.configure(state="disabled")

    def apply(self, copy):
        try:
            port = self.read_port()
            self.app.apply_mcp_settings(port, self.token)
        except (OSError, ValueError) as error:
            self.note.configure(text=str(error))
            return
        if copy:
            self.clipboard_clear()
            self.clipboard_append(format_connection(port, self.token, self.format.get()))
        self.note.configure(text="设置已保存，配置已复制。" if copy else "设置已保存。")
