"联机大厅的运营配置和排序键编辑。"

import json
import re
import tkinter as tk
from tkinter import ttk

from bedrock_ui.syntax_text import SyntaxText
from bedrock_ui.widgets import dropdown, text_input
from creator_platform.api import PortalError, request
from creator_platform.forms import EditorWindow
from creator_platform.layout import BACKGROUND, FIELD, MUTED, RED, SURFACE, TEXT, button, date_text, label


ENVIRONMENTS = {"self_test": "手机自测环境", "obt": "正式服环境"}
OPERATIONS_TITLE = "运营管理配置"
SORT_TITLE = "存储数据支持排序配置"


class InvalidConfig(ValueError):
    def __init__(self, environment, reason, line=None, column=None):
        self.environment = environment
        self.line = line
        self.column = column
        location = f"第 {line} 行，第 {column} 列" if line is not None else ""
        super().__init__(" · ".join(filter(None, (ENVIRONMENTS[environment], location, reason))))


def _reject_constant(constant):
    raise ValueError(f"JSON 不支持数值 {constant}")


def _unique_object(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError(f"字段名重复 {key!r}")
        values[key] = value
    return values


def validated_config(environment, value):
    if not value.strip():
        return ""
    try:
        data = json.loads(value, parse_constant=_reject_constant, object_pairs_hook=_unique_object)
        if not isinstance(data, (dict, list)):
            raise ValueError("最外层须是 JSON 对象或数组")
        return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    except json.JSONDecodeError as error:
        messages = {
            "Expecting property name enclosed in double quotes": "字段名须用双引号包裹，请检查是否有多余逗号",
            "Expecting ':' delimiter": "属性名与值之间缺少冒号",
            "Expecting ',' delimiter": "项目之间缺少逗号，或括号未正确闭合",
            "Expecting value": "缺少有效值，请检查空值或末尾多余的逗号",
            "Extra data": "JSON 结束后还有多余内容",
            "Unterminated string starting at": "字符串没有闭合",
        }
        reason = messages.get(error.msg, error.msg)
        raise InvalidConfig(environment, reason, error.lineno, error.colno) from None
    except (ValueError, RecursionError) as error:
        raise InvalidConfig(environment, str(error)) from None


def lobby_item_path(item_id):
    if not re.fullmatch(r"[0-9]+", item_id):
        raise PortalError("联机大厅作品编号无效。", "invalid_input")
    return f"/items/categories/pe/{item_id}"


def load_lobby_configuration(home, item_id):
    data = request(home, lobby_item_path(item_id), timeout=30)
    if not isinstance(data, dict):
        raise PortalError("官网返回的联机大厅配置格式异常。")
    return next((data[key] for key in ("item", "detail", "data") if isinstance(data.get(key), dict)), data)


def save_operations(home, item_id, note, values):
    if not note.strip():
        raise PortalError("请填写配置说明。", "invalid_input")
    payload = {"config_note": note.strip()}
    for environment in ENVIRONMENTS:
        config = validated_config(environment, values.get(environment, ""))
        if config:
            payload[f"{environment}_config"] = config
    return request(home, lobby_item_path(item_id) + "/lobby_set_op_config",
                   body=payload, method="POST", timeout=30)


def save_sort_key(home, item_id, action, environment, key):
    if action not in ("add", "remove") or environment not in ENVIRONMENTS or not key.strip():
        raise PortalError("请输入有效的排序键。", "invalid_input")
    return request(home, lobby_item_path(item_id) + f"/{action}/lobby_op_sort_key",
                   body={"env": environment, "key": key.strip()}, method="POST", timeout=30)


class LobbyConfigWindow:
    def __init__(self, parent, title, work_name, item_id, submit):
        self.dialog = EditorWindow(parent, title)
        self.submit = submit
        self.actions = []
        self.panel = tk.Frame(self.dialog, bg=BACKGROUND, padx=22, pady=14)
        self.panel.pack(fill="both", expand=True)
        label(self.panel, title, size=19, bold=True).pack(anchor="w")
        label(self.panel, f"{work_name} · {item_id}", color=MUTED).pack(anchor="w", pady=(4, 12))
        self.footer = tk.Frame(self.panel, bg=BACKGROUND)
        self.footer.pack(side="bottom", fill="x", pady=(10, 0))
        button(self.footer, "返回作品管理", self.dialog.dismiss, quiet=True).pack(side="left")
        button(self.footer, "切换全屏", self.dialog.toggle_fullscreen, quiet=True).pack(side="left", padx=8)
        self.status = label(self.panel, "", color=MUTED, wraplength=780)
        self.status.pack(side="bottom", fill="x", pady=(8, 0))
        self.status.configure(anchor="w")

    def message(self, text, *, error=False):
        self.status.configure(text=text, fg=RED if error else MUTED)

    def run(self, operation, completed, progress):
        def finish(data):
            if self.dialog.winfo_exists():
                for action in self.actions:
                    action.configure(state="normal")
                completed(data)

        def failed(error):
            if self.dialog.winfo_exists():
                for action in self.actions:
                    action.configure(state="normal")
                self.message(str(error), error=True)

        if self.submit(operation, finish, progress, failed):
            self.message(progress)
            for action in self.actions:
                action.configure(state="disabled")


class LobbyOperationsWindow(LobbyConfigWindow):
    def __init__(self, parent, work_name, item_id, item, submit, save):
        super().__init__(parent, OPERATIONS_TITLE, work_name, item_id, submit)
        self.save = save
        self.fields = {}
        history = [row for row in item.get("lobby_config_op_log") or () if isinstance(row, dict)]
        self.history = history or [{}]
        bar = tk.Frame(self.panel, bg=SURFACE, padx=9, pady=7)
        bar.pack(fill="x", pady=(0, 8))
        label(bar, "配置说明", bg=SURFACE).pack(side="left", padx=(0, 8))
        self.note = text_input(bar, style="Portal.TEntry")
        self.note.pack(side="left", fill="x", expand=True)
        if history:
            versions = tuple(f"{index + 1} · {date_text(row.get('create_time'))} · {row.get('config_note') or '无说明'}"
                             for index, row in enumerate(history))
            self.version = dropdown(bar, values=versions, style="Portal.TCombobox", width=36)
            self.version.current(0)
            self.version.pack(side="left", padx=8)
            button(bar, "载入历史配置", lambda: self.load_version(self.version.current())).pack(side="left")
        columns = tk.Frame(self.panel, bg=BACKGROUND)
        columns.pack(fill="both", expand=True)
        columns.columnconfigure((0, 1), weight=1, uniform="environments")
        columns.rowconfigure(0, weight=1)
        for column, (key, title) in enumerate(ENVIRONMENTS.items()):
            area = tk.Frame(columns, bg=SURFACE, padx=9, pady=7)
            area.grid(row=0, column=column, sticky="nsew", padx=(0, 5) if column == 0 else (5, 0))
            label(area, title, bg=SURFACE, bold=True).pack(anchor="w", pady=(0, 6))
            editor = SyntaxText(area, language="json", width=1, height=1, wrap="none", undo=True, bg=FIELD, fg=TEXT,
                             insertbackground=TEXT, borderwidth=0, highlightthickness=0,
                             padx=8, pady=7, font=("Cascadia Mono", 11))
            vertical = ttk.Scrollbar(area, orient="vertical", command=editor.yview)
            horizontal = ttk.Scrollbar(area, orient="horizontal", command=editor.xview)
            horizontal.pack(side="bottom", fill="x")
            vertical.pack(side="right", fill="y")
            editor.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
            editor.pack(side="left", fill="both", expand=True)
            editor.tag_configure("error", background="#713832")
            self.fields[key] = editor
        save_button = button(self.footer, "提交配置", self.save_current, primary=True)
        save_button.pack(side="right")
        self.actions.append(save_button)
        button(self.footer, "校验并格式化", lambda: self.validate(format_text=True)).pack(side="right", padx=8)
        self.load_version(0)
        self.dialog.show()

    def load_version(self, index):
        row = self.history[index]
        self.note.delete(0, "end")
        self.note.insert(0, row.get("config_note") or "")
        first_error = None
        for environment, editor in self.fields.items():
            value = row.get(f"{environment}_config")
            text = value if isinstance(value, str) else "" if value is None else json.dumps(value, ensure_ascii=False)
            try:
                text = validated_config(environment, text)
            except InvalidConfig as error:
                if first_error is None:
                    first_error = error
            editor.delete("1.0", "end")
            editor.insert("1.0", text)
            editor.edit_reset()
            editor.mark_set("insert", "1.0")
            editor.see("1.0")
        if first_error is None:
            self.message("")
        else:
            self.show_config_error(first_error)

    def show_config_error(self, error):
        editor = self.fields[error.environment]
        if error.line is not None:
            start = f"{error.line}.0"
            editor.tag_add("error", start, f"{error.line + 1}.0")
            editor.mark_set("insert", f"{error.line}.{error.column - 1}")
            editor.see("insert")
        editor.focus_set()
        self.message(str(error), error=True)

    def validate(self, *, format_text=False):
        for editor in self.fields.values():
            editor.tag_remove("error", "1.0", "end")
        try:
            values = {environment: validated_config(environment, editor.get("1.0", "end-1c"))
                      for environment, editor in self.fields.items()}
        except InvalidConfig as error:
            self.show_config_error(error)
            return None
        if format_text:
            for environment, value in values.items():
                editor = self.fields[environment]
                if value != editor.get("1.0", "end-1c"):
                    editor.edit_separator()
                    editor.delete("1.0", "end")
                    editor.insert("1.0", value)
                    editor.edit_separator()
            self.message("两套环境的 JSON 校验通过。")
        return values

    def save_current(self):
        values = self.validate()
        if values is None:
            return
        note = self.note.get().strip()
        if not note:
            self.note.focus_set()
            self.message("请填写配置说明。", error=True)
            return
        self.run(lambda: self.save(note, values), lambda _: self.message("运营配置已提交。"), "正在提交运营配置…")


class LobbySortWindow(LobbyConfigWindow):
    def __init__(self, parent, work_name, item_id, item, submit, save):
        super().__init__(parent, SORT_TITLE, work_name, item_id, submit)
        self.save = save
        stored = item.get("lobby_sort_key")
        self.keys = {environment: list((stored or {}).get(environment) or ()) if isinstance(stored, dict) else []
                     for environment in ENVIRONMENTS}
        columns = tk.Frame(self.panel, bg=BACKGROUND)
        columns.pack(fill="both", expand=True)
        columns.columnconfigure((0, 1), weight=1, uniform="environments")
        columns.rowconfigure(0, weight=1)
        self.tables = {}
        self.inputs = {}
        for column, (environment, title) in enumerate(ENVIRONMENTS.items()):
            area = tk.Frame(columns, bg=SURFACE, padx=9, pady=8)
            area.grid(row=0, column=column, sticky="nsew", padx=(0, 5) if column == 0 else (5, 0))
            label(area, title, bg=SURFACE, bold=True).pack(anchor="w", pady=(0, 6))
            controls = tk.Frame(area, bg=SURFACE)
            controls.pack(side="bottom", fill="x", pady=(8, 0))
            entry = self.inputs[environment] = text_input(controls, style="Portal.TEntry", width=16)
            entry.pack(side="left", fill="x", expand=True)
            entry.bind("<Return>", lambda _, key=environment: self.add(key))
            add = button(controls, "添加键", lambda key=environment: self.add(key), primary=True)
            remove = button(controls, "删除所选", lambda key=environment: self.remove(key))
            add.pack(side="left", padx=5)
            remove.pack(side="left")
            self.actions.extend((add, remove))
            table = self.tables[environment] = ttk.Treeview(area, columns=("key",), show="headings",
                                                            selectmode="browse", style="Portal.Treeview")
            table.heading("key", text="数据键", anchor="w")
            table.column("key", anchor="w")
            scrollbar = ttk.Scrollbar(area, orient="vertical", command=table.yview)
            scrollbar.pack(side="right", fill="y")
            table.configure(yscrollcommand=scrollbar.set)
            table.pack(fill="both", expand=True)
            self.refresh(environment)
        self.dialog.show()

    def refresh(self, environment):
        table = self.tables[environment]
        table.delete(*table.get_children())
        for key in self.keys[environment]:
            table.insert("", "end", values=(key,))

    def add(self, environment):
        entry = self.inputs[environment]
        key = entry.get().strip()
        if not key or key in self.keys[environment]:
            self.message("请输入排序键。" if not key else f"{ENVIRONMENTS[environment]}已存在此排序键。", error=True)
            return

        def done(_):
            self.keys[environment].append(key)
            self.refresh(environment)
            if entry.get().strip() == key:
                entry.delete(0, "end")
            self.message(f"{ENVIRONMENTS[environment]}已添加排序键。")

        self.run(lambda: self.save("add", environment, key), done, "正在添加排序键…")

    def remove(self, environment):
        table = self.tables[environment]
        selected = table.selection()
        if not selected:
            self.message("请先选择一个排序键。", error=True)
            return
        key = self.keys[environment][table.index(selected[0])]

        def done(_):
            self.keys[environment].remove(key)
            self.refresh(environment)
            self.message(f"{ENVIRONMENTS[environment]}已删除排序键。")

        self.run(lambda: self.save("remove", environment, key), done, "正在删除排序键…")
