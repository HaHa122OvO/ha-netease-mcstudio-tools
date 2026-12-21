"开发者平台的原生表单、作品编辑和结果窗口。"
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed
from zipfile import is_zipfile

from PIL import Image

from creator_platform.channels import read_panel, records_table, show_result
from creator_platform.rich_text import RichDescription
from creator_platform.media import ImagePreview, image_url, fetch_original, save_original
from bedrock_ui.widgets import button as themed_button, dropdown, text_input, toggle
from creator_platform.layout import (BACKGROUND, CYAN, FIELD, LINE, MUTED, SURFACE, TEXT,
                                  button, label, plain_text)
from bedrock_ui.collections import ScrollPanel, TileGrid
from bedrock_ui.dialogs import CenteredDialog, filedialog, messagebox


SECTIONS = {
    "数据与收益": ("overview", "profile", "mods list", "mods sales", "income",
               "preset list", "preset get", "preset put", "preset rename", "preset delete"),
    "站内邮件": ("mail list", "mail count", "mail show"),
    "资源中心": ("store new", "store list", "store search", "store detail", "store developer", "rank"),
    "草稿与任务": ("draft list", "draft get", "draft put", "draft delete", "jobs list",
               "jobs show", "jobs resume", "jobs resolve", "resource options", "resource requirements", "resource dlc",
               "media upload", "media crop"),
}
WRITE_COMMANDS = {"draft delete", "draft put", "preset delete", "preset put", "preset rename",
                  "jobs resume", "jobs resolve", "media upload", "mail show"}
COMMON_OPTIONS = {"home", "help", "json", "pretty", "verbose"}
OPTION_NAMES = {
    "category": "平台", "query": "搜索词", "id": "作品编号", "page": "页码", "limit": "每页数量",
    "from": "起始日期", "to": "结束日期", "status": "状态", "file": "文件", "csv": "导出 CSV",
    "sort": "排序", "asc": "升序", "type": "类别", "platform": "平台", "channel": "渠道",
    "kind": "作品类型", "reason": "原因", "at": "日期与时间", "price": "价格",
    "channel-price": "渠道价", "rank": "价格档位", "channel-rank": "渠道价档位", "notes": "审核备注",
    "conflict": "冲突检测范围", "conflict-types": "冲突类型",
}


class CommandForm:
    def __init__(self, panel, callback):
        self.panel = panel
        self.callback = callback
        self.specs = {}
        self.preferred = None
        self.variables = {}
        self.arguments = []

    def configure(self, specs):
        self.specs = dict(specs)
        if "resource create" in specs:
            source = specs["resource create"]["options"]
            self.specs["jobs resume"] = {
                "description": "恢复上传任务",
                "command": "jobs resume",
                "arguments": "",
                "options": {key: source[key] for key in ("resume", "category", "submit", "confirm-queue")},
            }
        specs = self.specs
        for widget in self.panel.winfo_children():
            widget.destroy()
        selector = themed.Frame(self.panel)
        selector.pack(fill="x", pady=(0, 10))
        available = [command for commands in SECTIONS.values() for command in commands if command in specs]
        self.labels = {specs[command]["description"].split("，")[0]: command
                       for command in available}
        self.section = themed.Combobox(selector, values=tuple(SECTIONS), state="readonly", width=10, style="Portal.TCombobox")
        self.section.pack(side="left")
        self.section.bind("<<ComboboxSelected>>", self.change_section)
        self.command = themed.Combobox(selector, state="readonly", style="Portal.TCombobox")
        self.command.pack(side="left", fill="x", expand=True, padx=8)
        self.command.bind("<<ComboboxSelected>>", self.change_command)
        self.run = button(selector, "执行查询", self.execute, primary=True)
        self.run.pack(side="right")
        self.fields = themed.Frame(self.panel)
        self.fields.pack(fill="both", expand=True)
        self.fields.columnconfigure((1, 3), weight=1)
        self.section.current(0)
        self.change_section()
        if self.preferred is not None:
            self.preselect(*self.preferred)

    def preselect(self, group, command):
        self.preferred = group, command
        if not hasattr(self, "section"):
            return
        self.section.set(group)
        self.change_section()
        for title in self.command["values"]:
            if self.labels[title] == command:
                self.command.set(title)
                self.change_command()
                break

    def change_section(self, event=None):
        allowed = SECTIONS[self.section.get()]
        self.command.configure(values=[label for label, command in self.labels.items() if command in allowed])
        self.command.current(0)
        self.change_command()

    def change_command(self, event=None):
        for widget in self.fields.winfo_children():
            widget.destroy()
        self.variables.clear()
        self.arguments.clear()
        spec = self.specs[self.labels[self.command.get()]]
        self.run.configure(text="执行操作" if spec["command"] in WRITE_COMMANDS else "执行查询")
        fields = []
        for match in re.finditer(r"([<\[])([^>\]]+)[>\]]", spec.get("arguments", "")):
            kind, name = match.groups()
            fields.append((name, {}, True, kind == "<"))
        for name, info in spec.get("options", {}).items():
            if name not in COMMON_OPTIONS:
                fields.append((name, info, False, False))
        for index, (name, info, positional, required) in enumerate(fields):
            row, side = divmod(index, 2)
            col = 2 * side
            label = OPTION_NAMES.get(name, name) + (" *" if required else "")
            themed.Label(self.fields, text=label).grid(row=row, column=col, sticky="w", padx=(0, 7), pady=4)
            kind = info.get("type")
            value = info.get("default", "")
            if kind == "boolean":
                var = widgets.BooleanVar(self.fields, value=value is True)
                widget = themed.Checkbutton(self.fields, variable=var, text=info.get("help", "启用"))
            else:
                var = widgets.StringVar(self.fields, value=value if isinstance(value, str) else "")
                options = info.get("allowed")
                widget = (themed.Combobox(self.fields, values=("", *options), state="readonly", textvariable=var, style="Portal.TCombobox")
                          if options else themed.Entry(self.fields, textvariable=var, style="Portal.TEntry"))
            widget.grid(row=row, column=col + 1, sticky="ew", padx=(0, 12), pady=4)
            if positional:
                self.arguments.append((var, required))
            else:
                self.variables[name] = (var, kind)

    def execute(self):
        positionals = []
        options = []
        for var, required in self.arguments:
            value = var.get().strip()
            if required and not value:
                messagebox.showinfo("缺少参数", "请填写标有 * 的字段。", parent=self.panel)
                return
            if value:
                positionals.append(value)
        for name, (var, kind) in self.variables.items():
            value = var.get()
            if kind == "boolean":
                if value:
                    options.append("--" + name)
            elif value.strip():
                options.append(f"--{name}={value.strip()}")
        command = self.labels[self.command.get()]
        label = self.specs[command]["description"]
        if command in WRITE_COMMANDS and not messagebox.askyesno("确认操作", label + "？", parent=self.panel):
            return
        if command == "jobs resume" and not self.variables["resume"][0].get().strip():
            messagebox.showinfo(label, "请填写上传任务编号。", parent=self.panel)
            return
        route = "resource create" if command == "jobs resume" else command
        args = [*route.split(), *options, *(["--", *positionals] if positionals else [])]
        self.callback(args, lambda result: show_result(self.panel, label, result), "正在处理请求…",
                      timeout=600 if command in ("media upload", "jobs resume") else 60)


class EditorWindow(widgets.Toplevel):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.withdraw()
        self.title(title)
        self.configure(bg=BACKGROUND)
        self.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.bind("<Escape>", lambda _: self.dismiss())
        self.bind("<F11>", self.toggle_maximized)
        self.bind("<FocusIn>", self.restore_grab)

    def restore_grab(self, event=None):
        if self.winfo_viewable() and self.grab_current() is None:
            self.grab_set()

    def show(self):
        area = self.screen().availableGeometry()
        self.resize(min(1200, area.width()), min(800, area.height()))
        self.move(area.center() - self.rect().center())
        self.showMaximized()
        self.after_idle(self.focus_when_shown)

    def focus_when_shown(self):
        if self.winfo_viewable():
            self.restore_grab()
            self.focus_set()

    def toggle_maximized(self, event=None):
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def dismiss(self, completed=None):
        self.grab_release()
        self.destroy()
        if completed:
            completed()


def choice_labels(entries, fallback=None):
    choices = {}
    for entry in entries or ():
        if not isinstance(entry, dict) or entry.get("id") is None:
            continue
        name = plain_text(entry.get("title") or entry.get("name") or entry.get("label"))
        if name and name in choices:
            name = f"{name}（{entry['id']}）"
        if name:
            choices[name] = entry["id"]
    if fallback not in (None, "") and str(fallback) not in {str(value) for value in choices.values()}:
        choices[str(fallback)] = fallback
    return choices


def choose_resource(parent, title, command, submit, selected):
    dialog, panel = read_panel(parent, title, size=(640, 450))
    toolbar = widgets.Frame(panel, bg=BACKGROUND)
    toolbar.pack(fill="x", pady=(0, 8))
    label(toolbar, "名称或编号", color=MUTED).pack(side="left")
    query = themed.Entry(toolbar, style="Portal.TEntry")
    query.pack(side="left", fill="x", expand=True, padx=8)
    footer = widgets.Frame(panel, bg=BACKGROUND)
    footer.pack(side="bottom", fill="x", pady=(8, 0))
    status = label(footer, color=MUTED)
    status.pack(side="left", fill="x", expand=True)
    table = records_table(panel, (("模组名称", 220), ("作品编号", 140)), height=8)
    rows = {}

    def choose(event=None):
        choice = table.selection()
        if choice:
            error = selected(rows[choice[0]])
            if not error:
                dialog.dismiss()
            else:
                status.configure(text=error)

    def find(event=None):
        term = query.get().strip()
        if not term:
            status.configure(text="请输入模组名称或编号。")
            return

        def display(data):
            if not dialog.winfo_exists():
                return
            rows.clear()
            table.delete(*table.get_children())
            for item in data:
                if not item.get("item_id"):
                    continue
                row = table.insert("", "end", values=(plain_text(item.get("item_name")), item["item_id"]))
                rows[row] = item
            status.configure(text=f"找到 {len(rows)} 项")
            search.state(["!disabled"])

        def fail(error):
            if dialog.winfo_exists():
                status.configure(text=str(error))
                search.state(["!disabled"])

        if submit((*command, "--", term), display, "正在查询候选作品…", on_error=fail):
            search.state(["disabled"])
            status.configure(text="正在搜索…")

    search = button(toolbar, "搜索", find, primary=True)
    search.pack(side="right")
    query.bind("<Return>", find)
    table.bind("<Double-1>", choose)
    button(footer, "使用选中模组", choose, primary=True).pack(side="right")
    dialog.show()
    query.focus_set()

class ResourceAttributes:
    def __init__(self, panel, category, item_id, values, options, submit):
        self.panel, self.category, self.item_id, self.submit = panel, category, item_id, submit
        self.requirement_key = "prerequisite_items" if category == "pe" else "requirement"
        self.tag_key = "label_type_list" if category == "pe" else "tag"
        groups = options.get("label_type") or {}
        entries = ((*groups.get("1", ()), *groups.get("2", ())) if category == "pe"
                   else (options.get("tag") or {}).get("comp", ()))
        self.labels = choice_labels(entries)
        rows = widgets.Frame(panel, bg=SURFACE)
        rows.pack(fill="x")
        rows.columnconfigure((0, 1), weight=1, uniform="attributes")
        tags = widgets.Frame(rows, bg=SURFACE)
        tags.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        label(tags, "平台标签", color=MUTED).pack(fill="x", pady=(0, 4))
        self.listbox = self.list_panel(tags, 5, multiple=True)
        if category == "pe":
            tag_actions = widgets.Frame(tags, bg=SURFACE)
            tag_actions.pack(fill="x", pady=(8, 4))
            self.tag_entry = themed.Entry(tag_actions, style="Portal.TEntry", width=12)
            self.tag_entry.pack(side="left", fill="x", expand=True)
            self.tag_entry.bind("<Return>", lambda _: self.add_tag())
            button(tag_actions, "添加自定义标签", self.add_tag, quiet=True).pack(side="left", padx=5)
            button(tag_actions, "移除", self.remove_tag, quiet=True).pack(side="left")
            self.custom_list = self.list_panel(tags, 4)
        links = widgets.Frame(rows, bg=SURFACE)
        links.grid(row=0, column=1, sticky="nsew")
        label(links, "前置模组", color=MUTED).pack(fill="x", pady=(0, 4))
        self.requirement_list = self.list_panel(links, 5)
        controls = widgets.Frame(links, bg=SURFACE)
        controls.pack(fill="x", pady=(8, 0))
        if submit is not None:
            button(controls, "查找前置模组…", self.find_requirement, quiet=True).pack(side="left")
        button(controls, "移除选中", self.remove_requirement, quiet=True).pack(side="left", padx=6)
        self.platform_tags, self.custom, self.requirements = [], [], []
        self.available = []
        self.load(values)

    @staticmethod
    def list_panel(parent, height, multiple=False):
        holder = widgets.Frame(parent, bg=SURFACE)
        holder.pack(fill="x")
        listing = widgets.Listbox(holder, height=height, bg=FIELD, fg=TEXT, selectmode="multiple" if multiple else "browse",
                             exportselection=False, highlightthickness=1, highlightbackground=LINE,
                             activestyle="none", font=("Microsoft YaHei UI", 10))
        listing.pack(side="left", fill="both", expand=True)
        scrollbar = themed.Scrollbar(holder, command=listing.yview)
        scrollbar.pack(side="right", fill="y")
        listing.configure(yscrollcommand=scrollbar.set)
        return listing

    def load(self, fields):
        if self.tag_key in fields or not self.available:
            self.platform_tags = list(fields.get(self.tag_key) or [])
            self.available = list(self.labels.values())
            ids = {str(id_) for id_ in self.available}
            self.available.extend(id_ for id_ in self.platform_tags if str(id_) not in ids)
            names = {str(value): title for title, value in self.labels.items()}
            self.listbox.delete(0, "end")
            chosen = {str(id_) for id_ in self.platform_tags}
            for index, value in enumerate(self.available):
                self.listbox.insert("end", names.get(str(value), f"已有标签 · {value}"))
                if str(value) in chosen:
                    self.listbox.selection_set(index)
        if "tags" in fields:
            self.custom = [dict(item) for item in fields.get("tags") or () if isinstance(item, dict)]
        if self.requirement_key in fields:
            self.requirements = [dict(item) for item in fields.get(self.requirement_key) or () if isinstance(item, dict)]
        self.render_lists()

    def render_lists(self):
        if self.category == "pe":
            self.custom_list.delete(0, "end")
            for item in self.custom:
                self.custom_list.insert("end", plain_text(item.get("name")) or "未命名标签")
        self.requirement_list.delete(0, "end")
        for entry in self.requirements:
            self.requirement_list.insert("end", f"{plain_text(entry.get('item_name')) or '前置模组'}  ·  {entry.get('item_id', '')}")

    def add_tag(self):
        value = self.tag_entry.get().strip()
        if value and all(tag.get("name") != value for tag in self.custom):
            self.custom.append({"name": value, "source": 0})
            self.tag_entry.delete(0, "end")
            self.render_lists()

    def remove_tag(self):
        selected = self.custom_list.curselection()
        if selected:
            self.custom.pop(selected[0])
            self.render_lists()

    def remove_requirement(self):
        selected = self.requirement_list.curselection()
        if selected:
            self.requirements.pop(selected[0])
            self.render_lists()

    def set_requirement(self, item):
        item_id = str(item.get("item_id") or "")
        if not item_id or item_id == self.item_id:
            return False
        result = {"item_id": item_id, "item_name": item.get("item_name") or ""}
        if self.category == "pe":
            self.requirements = [result]
        elif all(str(entry.get("item_id")) != item_id for entry in self.requirements):
            self.requirements.append(result)
        self.render_lists()
        return True

    def find_requirement(self):
        def pick(item):
            if not self.set_requirement(item):
                return "不能把当前作品设为自己的前置模组。"
            return ""

        choose_resource(self.panel, "查找前置模组",
                        ("resource", "requirements", "--category", self.category), self.submit, pick)

    def collect(self, fields, initial):
        selected = [self.available[index] for index in self.listbox.curselection()]
        initial_tags = initial.get(self.tag_key) or []
        if self.tag_key in fields or {str(value) for value in selected} != {str(value) for value in initial_tags}:
            fields[self.tag_key] = selected
        for key, value in ((self.requirement_key, self.requirements), ("tags", self.custom)):
            if key == "tags" and self.category != "pe":
                continue
            if key in fields or value != (initial.get(key) or []):
                fields[key] = [dict(entry) for entry in value]


class DlcSection:
    roles = {"主包": "master", "副包": "slave"}

    def __init__(self, panel, item_id, values, submit):
        self.panel, self.item_id, self.submit = panel, item_id, submit
        self.locked_role = (values or {}).get("dlc_type")
        self.enabled = widgets.BooleanVar(panel)
        toolbar = widgets.Frame(panel, bg=SURFACE)
        toolbar.pack(fill="x", pady=(0, 7))
        themed.Checkbutton(toolbar, text="启用主包 / 副包关联", variable=self.enabled,
                        command=self.update_controls).pack(side="left")
        label(toolbar, "本作品角色", color=MUTED).pack(side="left", padx=(12, 4))
        self.role = themed.Combobox(toolbar, values=tuple(self.roles), state="readonly", width=8, style="Portal.TCombobox")
        self.role.pack(side="left")
        self.role.bind("<<ComboboxSelected>>", self.change_role)
        self.listing = ResourceAttributes.list_panel(panel, 4)
        controls = widgets.Frame(panel, bg=SURFACE)
        controls.pack(fill="x", pady=(7, 0))
        self.add = button(controls, "选择关联作品…", self.search, quiet=True)
        self.add.pack(side="left")
        self.remove = button(controls, "移除选中", self.remove_slave, quiet=True)
        self.remove.pack(side="left", padx=6)
        self.status = label(controls, color=MUTED)
        self.status.pack(side="left", padx=6, fill="x", expand=True)
        self.load(values)

    def load(self, value):
        self.source = dict(value or {})
        self.master = dict(self.source.get("master") or {})
        self.slaves = [dict(entry) for entry in self.source.get("slave_list") or [] if isinstance(entry, dict)]
        self.enabled.set(self.source.get("dlc_switch") is True)
        value = self.locked_role if self.locked_role in self.roles.values() else self.source.get("dlc_type")
        self.role.set(next((title for title, key in self.roles.items() if key == value), ""))
        self.update_controls()

    def change_role(self, event=None):
        self.master = {}
        self.slaves = []
        self.update_controls()

    def update_controls(self):
        active = self.enabled.get()
        role = self.roles.get(self.role.get())
        self.role.configure(state="readonly" if active and self.locked_role not in self.roles.values() else "disabled")
        self.add.state(["!disabled" if active and role else "disabled"])
        self.remove.state(["!disabled" if active and role == "master" else "disabled"])
        self.listing.delete(0, "end")
        if role == "slave" and self.master:
            self.listing.insert("end", f"主包 · {plain_text(self.master.get('item_name'))} · {self.master.get('item_id', '')}")
        if role == "master":
            for entry in self.slaves:
                self.listing.insert("end", f"{plain_text(entry.get('item_name'))} · {entry.get('item_id', '')}")

    def remove_slave(self):
        selected = self.listing.curselection()
        if selected and self.roles.get(self.role.get()) == "master":
            self.slaves.pop(selected[0])
            self.update_controls()

    def search(self):
        choose_resource(self.panel, "查找 DLC 关联作品", ("resource", "dlc"), self.submit, self.select)

    def select(self, item):
        item_id = str(item.get("item_id") or "")
        if not item_id or item_id == self.item_id:
            return "请选其他作品。"
        related = {"item_id": item_id, "item_name": item.get("item_name") or ""}
        if self.roles.get(self.role.get()) == "master":
            if any(str(entry.get("item_id")) == item_id for entry in self.slaves):
                return "这个副包已关联。"
            if len(self.slaves) >= 20:
                return "最多关联 20 个副包。"
            self.slaves.append(related)
            self.update_controls()
        else:
            def ready(data):
                if not self.panel.winfo_exists():
                    return
                info = data.get("dlc_info") or {}
                slaves = [entry for entry in info.get("slave_list") or ()
                          if isinstance(entry, dict) and str(entry.get("item_id")) != self.item_id]
                if len(slaves) >= 20:
                    self.status.configure(text="该主包已达到 20 个副包上限。")
                else:
                    self.master, self.slaves = related, slaves
                    self.status.configure(text="已选择主包")
                    self.update_controls()

            if not self.submit(("resource", "get", "--category", "pe", "--", item_id), ready,
                               "正在核对主包关联信息…",
                               on_error=lambda error: self.status.configure(text=str(error))
                               if self.panel.winfo_exists() else None):
                return "平台还有请求正在处理，请稍后重试。"
        return ""

    def collect(self, fields, initial):
        enabled = self.enabled.get()
        role = self.roles.get(self.role.get())
        if enabled and not role:
            raise ValueError("请选择 DLC 的主包或副包角色。")
        if enabled and role == "slave" and not self.master:
            raise ValueError("请为 DLC 副包选择主包。")
        previous = initial.get("dlc_info") or {}
        if not previous and not enabled and "dlc_info" not in fields:
            return
        value = {**self.source, "dlc_switch": enabled}
        if role:
            value.update(dlc_type=role, master=self.master, slave_list=self.slaves)
        if value != previous or "dlc_info" in fields:
            fields["dlc_info"] = value


class WorkEditor:
    def __init__(self, parent, category, item_id, initial, callback, completed, *, draft=None, options=None,
                 submit=None, read_only=False, editable=True, summary=""):
        self.parent = parent
        self.category = category
        self.item_id = item_id
        self.initial = initial
        values = initial if draft is None else {**initial, **draft}
        self.callback = callback
        self.completed = completed
        self.read_only = read_only
        self.editable = editable
        self.paths = {"packages": [], "images": {}, "description_images": []}
        self.media_values = values
        self.media_tab = "展示图片与其他素材"
        self.manifest = {} if draft is None else {"fields": dict(draft)}
        self.manifest_dir = None
        config = options or {}
        self.options = config.get("options") or {}
        permissions = config.get("permissions") or {}
        price_settings = config.get("price_settings") or {}
        self.choices = {}
        self.text_fields = {}
        self.switches = {}
        self.existing_packages = [entry for entry in values.get("res") or () if isinstance(entry, dict)]
        self.removed_packages = set()
        dialog = EditorWindow(parent, "查看作品" if read_only else "编辑作品" if item_id else "发布新资源")
        self.dialog = dialog
        panel = widgets.Frame(dialog, padx=24, pady=16, bg=BACKGROUND)
        panel.pack(fill="both", expand=True)
        top = widgets.Frame(panel, bg=BACKGROUND)
        top.pack(fill="x", pady=(0, 12))
        title = widgets.Frame(top, bg=BACKGROUND)
        title.pack(side="left", fill="x", expand=True)
        label(title, plain_text(values.get("item_name") or values.get("name") or values.get("title"))
              or ("查看作品" if read_only else "编辑作品" if item_id else "新建作品"),
              size=19, bold=True, wraplength=700).pack(fill="x")
        platform = {"comp": "电脑版", "pe_multi": "手游网络游戏", "multi": "端游网络游戏"}.get(category, "手机版")
        meta = f"{platform} · 作品编号 {item_id}" if item_id else f"{platform} · 新资源"
        label(title, f"{meta} · {summary}" if summary else meta, color=CYAN).pack(fill="x", pady=(3, 0))
        self.edit_button = None
        if read_only and editable:
            self.edit_button = button(top, "编辑作品", self.begin_edit, primary=True)
            self.edit_button.pack(side="right", padx=(12, 0))

        footer = widgets.Frame(panel, bg=BACKGROUND)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        button(footer, "返回作品管理", dialog.dismiss, quiet=True).pack(side="left")
        button(footer, "切换最大化", dialog.toggle_maximized, quiet=True).pack(side="left", padx=8)
        self.save_buttons = []
        self.save_bar = widgets.Frame(footer, bg=BACKGROUND)
        if not read_only:
            self.save_bar.pack(side="right")
        for title, operation in (("保存并提审", "review"), ("保存平台草稿", "save"),
                                 ("检查清单", "preview"), ("保存本机草稿", "draft")):
            action = button(self.save_bar, title, lambda selected=operation: self.save(selected),
                            primary=operation == "save")
            action.pack(side="right", padx=(6, 0))
            self.save_buttons.append(action)
        scroller = ScrollPanel(panel)
        scroller.pack(fill="both", expand=True)

        shortcuts = widgets.Frame(panel, bg=BACKGROUND)
        shortcuts.pack(fill="x", before=scroller, pady=(0, 8))
        self.sections = {}
        self.section_buttons = {}
        self.active_section = None

        def show_section(title):
            if self.active_section == title:
                return
            if self.active_section is not None:
                self.sections[self.active_section].pack_forget()
                self.section_buttons[self.active_section].configure(style="PortalQuiet.TButton")
            self.sections[title].pack(fill="x", padx=(0, 3))
            self.section_buttons[title].configure(style="PortalPrimary.TButton")
            self.active_section = title
            if title == self.media_tab and not self.image_grid.winfo_children():
                self.render_images()
            scroller.canvas.yview_moveto(0)

        self.show_section = show_section

        def section(title):
            card = widgets.Frame(scroller.body, bg=SURFACE, padx=14, pady=10)
            self.sections[title] = card
            label(card, title, size=13, bold=True).pack(fill="x", pady=(0, 8))
            shortcut = button(shortcuts, title, lambda: show_section(title), quiet=True)
            shortcut.pack(side="left", padx=(0, 5))
            self.section_buttons[title] = shortcut
            fields = widgets.Frame(card, bg=SURFACE)
            fields.pack(fill="x")
            fields.columnconfigure((0, 1), weight=1, uniform="editor")
            return fields

        def field(where, key, title, row, column=0, span=1, choices=None):
            block = widgets.Frame(where, bg=SURFACE)
            block.grid(row=row, column=column, columnspan=span, sticky="ew", padx=(0, 9), pady=(0, 7))
            label(block, title, size=9, color=MUTED, bold=True).pack(fill="x", pady=(0, 4))
            var = widgets.StringVar(block, value=self.field_text(values.get(key)))
            self.fields[key] = var
            if choices is not None:
                self.choices[key] = choices
                widget = themed.Combobox(block, style="Portal.TCombobox", textvariable=var,
                                      values=("", *choices), state="readonly" if choices else "normal")
                self.set_field(key, values.get(key))
            else:
                widget = text_input(block, style="Portal.TEntry", textvariable=var)
            widget.pack(fill="x")
            return widget

        def text_field(where, key, title, lines):
            label(where, title, color=MUTED).pack(fill="x", pady=(0, 4))
            entry = widgets.Text(where, height=lines, bg=FIELD, fg=TEXT, wrap="word", insertbackground=TEXT,
                            highlightthickness=1, highlightbackground=LINE, padx=8, pady=5,
                            font=("Microsoft YaHei UI", 10), undo=True)
            entry.pack(fill="x", pady=(0, 8))
            entry.insert("1.0", self.field_text(values.get(key)))
            self.text_fields[key] = entry

        self.fields = {}
        basic = section("基础信息")
        field(basic, "item_name", "作品名称 *", 0, span=2)
        primary = self.options.get("pri_type", {}).get(category, ())
        primary_selector = field(basic, "pri_type", "主类别", 1,
                                 choices=choice_labels(primary, values.get("pri_type")))
        secondary_selector = field(basic, "sub_type", "次类别", 1, 1,
                                   choices=self.secondary_choices(values.get("pri_type"), values.get("sub_type")))
        self.secondary_selector = secondary_selector
        primary_selector.bind("<<ComboboxSelected>>", lambda _: self.update_secondary())
        if category == "pe":
            choices = choice_labels((self.options.get("mod_second_type") or {}).get("2", ()),
                                    values.get("mod_second_type"))
            self.mod_subtype = field(basic, "mod_second_type", "模组分类", 2, choices=choices)
            self.mod_subtype.configure(state="readonly" if str(values.get("pri_type")) == "2" and choices
                                       else "normal" if str(values.get("pri_type")) == "2" else "disabled")
        else:
            field(basic, "available_scope", "运行范围", 2, choices=choice_labels(self.options.get("available_scope"),
                                                                                  values.get("available_scope")))
        self.original = widgets.BooleanVar(basic, value=values.get("is_original") is True)
        themed.Checkbutton(basic, text="原创作品", variable=self.original).grid(
            row=3, column=0, sticky="w")

        release = section("版本与定价")
        versions = [{"id": value, "title": str(value)} for value in self.options.get("mod_version", ())]
        if category == "pe":
            field(release, "mod_version", "适配手机版版本（ModAPI）", 0,
                  choices=choice_labels(versions, values.get("mod_version")))
        else:
            field(release, "mc_version", "适用游戏版本（逗号分隔）", 0)
        prices = choice_labels([item for item in self.options.get("price_type", ()) if item.get("id") != "gift"],
                               values.get("price_type"))
        pricing = field(release, "price_type", "定价类型", 1,
                        choices=prices or {"免费": "free", "钻石": "diamond", "绿宝石": "point"})
        self.price_entries = {"price": field(release, "price", "官方价格", 1, 1)}
        self.rank_entries = {}
        self.price_ranks = price_settings.get("item_price_rank", [])
        if isinstance(self.price_ranks, str):
            try:
                self.price_ranks = json.loads(self.price_ranks)
            except ValueError:
                self.price_ranks = []
        if not isinstance(self.price_ranks, list):
            self.price_ranks = []
        rank_switch = str(price_settings.get("new_price_rank_switch", 0))
        ranked = bool(self.price_ranks) and (permissions.get("use_price_rank") is True
                                            or (rank_switch.isdecimal() and int(rank_switch) != 0))
        if permissions.get("can_office_channel") is True:
            self.price_entries["other_channel_price"] = field(release, "other_channel_price", "渠道价格", 2, 1)
        if ranked:
            ranks = [{"id": index, "title": f"第 {index + 1} 档 · {entry['price']} 钻石"}
                     for index, entry in enumerate(self.price_ranks) if isinstance(entry, dict) and "price" in entry]
            for column, (price_key, widget) in enumerate(self.price_entries.items()):
                rank_key = "price_rank" if price_key == "price" else "channel_price_rank"
                rank_picker = field(release, rank_key, "官方定价档位" if column == 0 else "渠道定价档位",
                                    3, column, choices=choice_labels(ranks, values.get(rank_key)))
                self.rank_entries[price_key] = rank_key, rank_picker
                rank_picker.bind("<<ComboboxSelected>>", lambda _, key=price_key: self.update_rank_price(key))
        pricing.bind("<<ComboboxSelected>>", lambda _: self.update_price_controls())
        self.update_price_controls()

        description = section("简介与详细介绍")
        text_field(description, "brief", "简短介绍", 2)
        self.info = RichDescription(description, values.get("info"), self.add_description_images)
        self.info.pack(fill="x")
        self.details_attachments = label(description, color=MUTED, wraplength=950)

        changes = section("版本更新说明")
        text_field(changes, "update_summary", "更新纪要", 3)
        text_field(changes, "current_change_log", "更新日志", 3)

        attributes = section("标签与前置模组")
        self.attributes = ResourceAttributes(attributes, category, item_id, values, self.options, submit)
        self.dlc = None
        if category == "pe" and permissions.get("can_set_dlc") is True and submit is not None:
            self.dlc = DlcSection(section("DLC 主副包"), item_id, values.get("dlc_info"), submit)

        packages = section("包体管理")
        package_actions = widgets.Frame(packages, bg=SURFACE)
        package_actions.pack(fill="x", pady=(0, 8))
        for title, action in (("添加包体…", self.add_packages),
                              ("替换选中…", lambda: self.add_packages(replace_selected=True)),
                              ("移除选中", self.remove_package)):
            button(package_actions, title, action, quiet=True).pack(side="left", padx=(0, 6))
        self.package_table = records_table(packages, (("状态", 106), ("包体文件", 180), ("版本 / 大小", 175)), height=5)
        label(packages, "选择文件后，用「保存平台草稿」上传。替换包体由平台上传流程提升版本。",
              color=MUTED).pack(fill="x", pady=(6, 2))
        if category == "pe":
            bar = widgets.Frame(packages, bg=SURFACE)
            bar.pack(fill="x")
            switches = [("反作弊", "anti_cheat_enable"), ("兼容旧版本", "version_compatible_enable"),
                        ("资源加密", "force_encrypt"), ("允许搜索", "searchable")]
            if permissions.get("can_set_item_update_push") is True:
                switches.append(("向玩家推送更新", "item_update_push"))
            for title, key in switches:
                current = values.get(key, key in ("searchable", "item_update_push"))
                value = widgets.BooleanVar(bar, value=current in (True, 1, "true"))
                self.switches[key] = value
                toggle(bar, title, value).pack(side="left", padx=(0, 14))

        assets = section(self.media_tab)
        actions = widgets.Frame(assets, bg=SURFACE)
        actions.pack(fill="x", pady=(0, 6))
        for title, command in (("添加展示图…", self.add_image), ("添加详情图…", self.add_description_images),
                               ("其他素材…", self.add_extra_asset), ("导入清单…", self.import_manifest)):
            button(actions, title, command, quiet=True).pack(side="left", padx=(0, 5))
        self.image_grid = TileGrid(assets, columns=3, bg=SURFACE)
        self.image_scroller = scroller
        self.image_grid.pack(fill="x", pady=(2, 4))
        self.assets = label(assets, "暂无待上传素材", color=MUTED, wraplength=1000)
        self.assets.pack(fill="x", pady=(3, 0))
        self.refresh_packages()
        self.view_widgets = []
        if read_only:
            self.lock_view(scroller.body)
        scroller.bind_wheel(scroller.body)
        show_section(next(iter(self.sections)))
        dialog.show()

    def lock_view(self, parent):
        for widget in parent.winfo_children():
            if isinstance(widget, (themed.Entry, widgets.Entry, widgets.Text, widgets.Listbox, widgets.Checkbutton,
                                   themed.Checkbutton, themed.Button, widgets.Button)):
                self.view_widgets.append((widget, str(widget.cget("state"))))
                state = "readonly" if isinstance(widget, (themed.Entry, widgets.Entry)) and not isinstance(
                    widget, themed.Combobox) else "disabled"
                widget.configure(state=state)
            self.lock_view(widget)

    def begin_edit(self):
        if not self.read_only or not self.editable:
            return
        self.read_only = False
        self.dialog.title("编辑作品")
        self.edit_button.pack_forget()
        for widget, state in self.view_widgets:
            widget.configure(state=state)
        self.view_widgets.clear()
        self.save_bar.pack(side="right")
        if self.active_section == self.media_tab:
            self.render_images()

    @staticmethod
    def field_text(value):
        if isinstance(value, list):
            return ", ".join(map(str, value))
        return "" if value is None else str(value)

    def enable_save(self, enabled=True):
        for button in self.save_buttons:
            button.configure(state="normal" if enabled else "disabled")

    def selected_value(self, key):
        value = self.fields[key].get().strip()
        return self.choices.get(key, {}).get(value, value)

    def set_field(self, key, value):
        raw = self.field_text(value)
        self.fields[key].set(next((title for title, val in self.choices.get(key, {}).items()
                                   if str(val) == raw), raw))

    def secondary_choices(self, primary, fallback=None):
        platform = "pc" if self.category == "comp" else self.category
        entries = self.options.get("sub_type", {}).get(platform, {}).get(str(primary), ())
        return choice_labels(entries, fallback)

    def update_secondary(self, value=None):
        choices = self.secondary_choices(self.selected_value("pri_type"), value)
        self.choices["sub_type"] = choices
        self.secondary_selector.configure(values=("", *choices), state="readonly" if choices else "normal")
        self.set_field("sub_type", value)
        if self.category == "pe":
            available = str(self.selected_value("pri_type")) == "2"
            self.mod_subtype.configure(state=("readonly" if self.choices.get("mod_second_type") else "normal")
                                       if available else "disabled")
            if not available:
                self.set_field("mod_second_type", None)

    def update_price_controls(self):
        price_type = self.selected_value("price_type")
        for key, widget in self.price_entries.items():
            rank = self.rank_entries.get(key)
            enabled = (price_type not in ("", "free") if key == "price"
                       else price_type in ("diamond", "unrestricted_diamond"))
            use_rank = bool(rank and price_type == "diamond")
            widget.configure(state="readonly" if use_rank else "normal" if enabled else "disabled")
            if rank:
                rank[1].configure(state="readonly" if use_rank else "disabled")

    def update_rank_price(self, price_key):
        rank_key, _ = self.rank_entries[price_key]
        chosen = self.selected_value(rank_key)
        if str(chosen).isdecimal() and int(chosen) < len(self.price_ranks):
            entry = self.price_ranks[int(chosen)]
            if isinstance(entry, dict) and "price" in entry:
                self.set_field(price_key, entry["price"])

    def refresh_packages(self):
        self.package_table.delete(*self.package_table.get_children())
        replaced = {entry["replace"] for entry in self.paths["packages"] if isinstance(entry, dict) and "replace" in entry}
        for index, entry in enumerate(self.existing_packages):
            if index in self.removed_packages:
                continue
            name = plain_text(entry.get("res_name")) or f"平台包体 {index + 1}"
            status = "待替换" if index in replaced else "已在平台"
            self.package_table.insert("", "end", iid=f"remote:{index}",
                                      values=(status, name, self.field_text(entry.get("mc_version")) or "—"))
        for index, entry in enumerate(self.paths["packages"]):
            path = Path(entry["path"] if isinstance(entry, dict) else entry)
            local = self.manifest_dir / path if self.manifest_dir is not None else path
            try:
                size = f"{local.stat().st_size / (1024 * 1024):.2f} MiB"
            except OSError:
                size = "无法读取"
            self.package_table.insert("", "end", iid=f"local:{index}",
                                      values=("待上传", path.name, size))

    def selected_package(self):
        selection = self.package_table.selection()
        if not selection:
            return None
        source, index = selection[0].split(":")
        return source, int(index)

    def add_packages(self, replace_selected=False):
        selection = self.selected_package() if replace_selected else None
        if replace_selected and selection is None:
            messagebox.showinfo("选择包体", "先在表格里选择要替换的包体。", parent=self.dialog)
            return
        filetypes = [("ZIP 包体", "*.zip")]
        if selection is None:
            paths = filedialog.askopenfilenames(parent=self.dialog, title="添加包体", filetypes=filetypes)
        else:
            path = filedialog.askopenfilename(parent=self.dialog, title="选择替换包体", filetypes=filetypes)
            paths = [path] if path else []
        if not paths:
            return
        if any(Path(path).suffix.lower() != ".zip" for path in paths):
            messagebox.showinfo("包体格式", "开发者平台包体只支持 ZIP。", parent=self.dialog)
            return
        packages = self.paths["packages"]
        if selection is None:
            packages.extend(paths)
        elif selection[0] == "local":
            index = selection[1]
            entry = packages[index]
            packages[index] = dict(entry, path=paths[0]) if isinstance(entry, dict) else paths[0]
        else:
            index = selection[1]
            packages[:] = [entry for entry in packages if not isinstance(entry, dict) or entry.get("replace") != index]
            packages.append({"path": paths[0], "replace": index})
        self.refresh_packages()

    def remove_package(self):
        selection = self.selected_package()
        if selection is None:
            return
        source, index = selection
        packages = self.paths["packages"]
        if source == "local":
            packages.pop(index)
        else:
            self.removed_packages.add(index)
            packages[:] = [entry for entry in packages if not isinstance(entry, dict) or entry.get("replace") != index]
        self.refresh_packages()

    def image_rules(self):
        all_channels = self.options.get("channel", {}).get(self.category, ())
        special = self.options.get("special_channel", {}).get(self.category, {}).get(
            str(self.selected_value("sub_type")))
        return [item for item in all_channels if isinstance(item, dict) and item.get("id") is not None
                and (item["id"] in special if isinstance(special, list) else not item.get("vip_only"))]

    def choose_image(self, channel):
        path = filedialog.askopenfilename(parent=self.dialog, filetypes=[("图片", "*.jpg *.jpeg *.png *.webp")])
        if path:
            self.paths["images"][channel] = path
            self.update_assets()

    def add_image(self):
        channels = choice_labels(self.image_rules())
        if not channels:
            messagebox.showinfo("展示图渠道", "当前分类未返回可用的展示图渠道。", parent=self.dialog)
            return
        dialog = CenteredDialog(self.dialog, "选择展示位置")
        dialog.geometry("420x160")
        panel = widgets.Frame(dialog, bg=SURFACE, padx=15, pady=10)
        panel.pack(fill="both", expand=True)
        picker = dropdown(panel, values=tuple(channels), style="Portal.TCombobox")
        picker.current(0)
        picker.pack(fill="x")

        def choose():
            channel = str(channels[picker.get()])
            dialog.dismiss(lambda: self.choose_image(channel))

        button(panel, "选择图片…", choose, primary=True).pack(anchor="e", pady=8)
        dialog.show()

    def open_image(self, title, source):
        dialog, panel = read_panel(self.dialog, title, size=(920, 670))
        label(panel, title, size=14, bold=True).pack(fill="x", pady=(0, 8))
        footer = widgets.Frame(panel, bg=BACKGROUND)
        footer.pack(side="bottom", fill="x", pady=(6, 0))
        status = label(footer, color=MUTED, wraplength=420)
        status.pack(side="left", fill="x", expand=True)
        button(footer, "关闭", dialog.dismiss).pack(side="right")

        def poll(task, completed):
            if not dialog.winfo_exists():
                return
            if not task.done():
                self.dialog.after(60, poll, task, completed)
                return
            try:
                completed(task.result())
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                status.configure(text=f"下载失败 · {error}")
                download_button.configure(state="normal")

        def download():
            download_button.configure(state="disabled")
            status.configure(text="正在读取原图…")
            poll(fetch_original(source), choose_destination)

        def choose_destination(result):
            data, extension = result
            name = re.sub(r'[<>:"/\\\\|?*\x00-\x1f]', "_", title).strip(" .") or "展示图片"
            destination = filedialog.asksaveasfilename(
                parent=dialog, title="保存原图", initialfile=name + extension,
                defaultextension=extension, filetypes=[("原始图片", "*" + extension), ("所有文件", "*.*")])
            if not destination:
                status.configure(text="")
                download_button.configure(state="normal")
                return
            status.configure(text="正在保存原图…")

            def saved(_):
                status.configure(text=f"已保存 {Path(destination).name}")
                download_button.configure(state="normal")

            poll(save_original(Path(destination), data), saved)

        download_button = themed_button(footer, "下载原图", download, style="PortalPrimary.TButton",
                                        icon="free_download_symbol")
        download_button.pack(side="right", padx=(0, 8))
        preview = ImagePreview(panel, width=900, height=600, bg=FIELD, color=MUTED, fallback="暂无图片")
        preview.configure(width=1, height=1)
        preview.pack(fill="both", expand=True)
        preview.show(source)
        dialog.show()

    def render_images(self):
        for card in self.image_grid.winfo_children():
            card.destroy()
        fields = self.manifest.get("fields", {})
        entries = fields.get("channel", self.media_values.get("channel")) or []
        saved = {
            str(entry["channel_id"]): image_url(entry.get("channel_url"))
            for entry in entries if isinstance(entry, dict) and entry.get("channel_id") is not None
        }
        rules = {str(rule["id"]): rule for rule in self.image_rules()}
        manifest_images = self.manifest.get("images")
        if not isinstance(manifest_images, dict):
            manifest_images = {}
        queued = {**manifest_images, **self.paths["images"]}
        names = {"3": "迭代图标", "5": "组件图标", "6": "推广展示图",
                 "1001": "轮播图 1", "1002": "轮播图 2", "1003": "轮播图 3"}
        channels = dict.fromkeys((*rules, *saved, *queued))
        if not channels:
            label(self.image_grid, "暂无已保存的展示图片", color=MUTED).grid(sticky="w", pady=8)
        for index, channel in enumerate(channels):
            rule = rules.get(channel, {})
            title = plain_text(rule.get("title") or rule.get("name")) or names.get(channel, f"展示位置 {channel}")
            source = saved.get(channel, "")
            pending = queued.get(channel)
            if isinstance(pending, str) and pending:
                source = Path(pending)
                if not source.is_absolute() and self.manifest_dir:
                    source = self.manifest_dir / source
            card = widgets.Frame(self.image_grid, bg=FIELD, padx=8, pady=6)
            self.image_grid.place_tile(card, index)
            label(card, title, bold=True).pack(fill="x")
            preview = ImagePreview(card, width=360, height=143, bg=BACKGROUND, color=MUTED, fallback="暂无图片")
            preview.configure(width=1)
            preview.pack(fill="x", pady=5)
            preview.show(source)
            if source:
                preview.configure(cursor="hand2")
                preview.bind("<Button-1>", lambda event, title=title, source=source: self.open_image(title, source))
            controls = widgets.Frame(card, bg=FIELD)
            controls.pack(fill="x")
            dimensions = f"{rule['width']} × {rule['height']}" if rule.get("width") and rule.get("height") else ""
            status = "待上传" if pending else "平台已保存" if saved.get(channel) else ""
            label(controls, " · ".join(filter(None, (dimensions, status))), color=MUTED).pack(side="left")
            if not self.read_only and channel in rules:
                button(controls, "替换…" if source else "选择…",
                       lambda selected=channel: self.choose_image(selected), quiet=True).pack(side="right")

        self.image_scroller.bind_wheel(self.image_grid)

    def add_description_images(self):
        paths = filedialog.askopenfilenames(
            parent=self.dialog, filetypes=[("图片", "*.jpg *.jpeg *.png *.webp")])
        if paths:
            self.paths["description_images"].extend(paths)
            self.update_assets()

    def add_extra_asset(self):
        dialog = CenteredDialog(self.dialog, "选择素材类型")
        dialog.geometry("330x155")
        panel = themed.Frame(dialog, padding=10)
        panel.pack(fill="both", expand=True)
        types = {"介绍视频": "video", "视频封面": "cover", "原创证明": "proof", "推广横幅": "banner"}
        picker = themed.Combobox(panel, values=tuple(types), state="readonly")
        picker.pack(fill="x")
        picker.current(0)

        def browse(key):
            filetypes = [("视频", "*.mp4")] if key == "video" else [("图片", "*.jpg *.jpeg *.png *.webp")]
            selected = filedialog.askopenfilename(parent=self.dialog, filetypes=filetypes)
            if selected:
                if key in ("video", "cover"):
                    self.manifest.setdefault("video", {})["path" if key == "video" else "cover"] = selected
                else:
                    self.manifest[key] = selected
                self.assets.configure(text=f"已添加 {Path(selected).name}")

        def choose():
            key = types[picker.get()]
            dialog.dismiss(lambda: browse(key))

        themed.Button(panel, text="选择文件…", command=choose).pack(side="right", pady=(8, 0))
        dialog.show()

    def update_assets(self):
        if self.active_section == self.media_tab:
            self.render_images()
        queued = list(self.paths["images"].values())
        queued.extend(self.paths["description_images"])
        names = [Path(name).name for name in queued]
        summary = "、".join(names[:5])
        if len(names) > 5:
            summary += f" 等 {len(names)} 个文件"
        self.assets.configure(text=summary or "还没有待上传文件")
        inline = self.paths["description_images"]
        if inline:
            names = "、".join(Path(path).name for path in inline)
            self.details_attachments.configure(text=f"待上传到介绍末尾  {names}")
            self.details_attachments.pack(fill="x", pady=(3, 0))
        else:
            self.details_attachments.pack_forget()

    def import_manifest(self):
        selected = filedialog.askopenfilename(parent=self.dialog, title="导入上传清单",
                                               filetypes=[("JSON 清单", "*.json")])
        if not selected:
            return
        try:
            path = Path(selected)
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(value, dict) or not isinstance(value.get("fields", {}), dict):
                raise ValueError("清单必须包含有效的 JSON 对象。")
        except (OSError, ValueError) as error:
            messagebox.showerror("无法读取清单", str(error), parent=self.dialog)
            return
        packages = value.pop("packages", [])
        fields = value.get("fields", {})
        existing = fields.get("res", self.initial.get("res") or [])
        if not isinstance(existing, list) or not all(isinstance(entry, dict) for entry in existing) or (
            not isinstance(packages, list) or any(
                not isinstance(entry, str) and (
                    not isinstance(entry, dict) or not isinstance(entry.get("path"), str)
                    or ("replace" in entry and (type(entry["replace"]) is not int
                                                 or not 0 <= entry["replace"] < len(existing)))
                ) for entry in packages
            )
        ):
            messagebox.showerror("包体清单无效", "请检查包体的文件路径与替换位置。", parent=self.dialog)
            return
        self.manifest, self.manifest_dir = value, path.parent
        self.existing_packages = existing
        self.removed_packages.clear()
        self.paths["packages"] = packages
        for key in self.fields:
            if key in fields:
                self.set_field(key, fields[key])
        if "pri_type" in fields or "sub_type" in fields:
            self.update_secondary(fields.get("sub_type"))
        self.attributes.load(fields)
        if self.dlc is not None and "dlc_info" in fields:
            self.dlc.load(fields["dlc_info"])
        self.update_price_controls()
        for key, entry in self.text_fields.items():
            if key in fields:
                entry.delete("1.0", "end")
                entry.insert("1.0", self.field_text(fields[key]))
        for key, var in self.switches.items():
            if key in fields:
                var.set(fields[key] in (True, 1, "true"))
        if "is_original" in fields:
            self.original.set(fields["is_original"] is True)
        if "info" in fields:
            self.info.load(fields["info"])
        self.refresh_packages()
        self.update_assets()
        self.assets.configure(text=f"已导入 {path.name}")

    def save(self, operation):
        if self.read_only:
            return
        manifest = {"category": self.category, **self.manifest}
        fields = dict(manifest.get("fields", {}))
        try:
            for key in self.fields:
                value = self.selected_value(key)
                old = self.initial.get(key)
                if self.field_text(value) == self.field_text(old) and key not in fields:
                    continue
                if key in ("pri_type", "sub_type", "mod_second_type", "price_rank", "channel_price_rank"):
                    fields[key] = int(value) if value != "" else None
                elif key in ("price", "other_channel_price"):
                    fields[key] = int(value) if value != "" else 0
                elif key == "mc_version":
                    fields[key] = [version.strip() for version in value.replace("，", ",").split(",") if version.strip()]
                else:
                    fields[key] = value
            if fields.get("price_type") == "free":
                fields["price"] = 0
            if "pri_type" in fields and fields["pri_type"] != self.initial.get("pri_type"):
                fields.setdefault("mod_second_type", None)
            for key, entry in self.text_fields.items():
                value = entry.get("1.0", "end-1c")
                if key in fields or value != self.field_text(self.initial.get(key)):
                    fields[key] = value
            self.attributes.collect(fields, self.initial)
            if self.dlc is not None:
                self.dlc.collect(fields, self.initial)
            for key, var in self.switches.items():
                value = var.get()
                default = key in ("searchable", "item_update_push")
                if key in fields or value != (self.initial.get(key, default) in (True, 1, "true")):
                    fields[key] = int(value) if key == "anti_cheat_enable" else value
            if "is_original" in fields or self.original.get() != (self.initial.get("is_original") is True):
                fields["is_original"] = self.original.get()
            info = self.info.value()
            if "info" in fields or info != str(self.initial.get("info") or ""):
                fields["info"] = info
            if not self.item_id and not fields.get("item_name"):
                raise ValueError("请填写作品名称。")
        except ValueError as error:
            messagebox.showerror("请检查表单", str(error), parent=self.dialog)
            return
        manifest["category"] = self.category
        manifest["fields"] = fields
        kept = {old: new for new, old in enumerate(index for index in range(len(self.existing_packages))
                                                   if index not in self.removed_packages)}
        if self.removed_packages:
            fields["res"] = [self.existing_packages[index] for index in kept]
        if self.paths["packages"]:
            manifest["packages"] = [
                dict(entry, replace=kept[entry["replace"]]) if isinstance(entry, dict) and "replace" in entry else entry
                for entry in self.paths["packages"]
            ]
        for key, files in self.paths.items():
            if key != "packages" and files:
                original = manifest.get(key, {} if isinstance(files, dict) else [])
                manifest[key] = {**original, **files} if isinstance(files, dict) else [*original, *files]
        if operation in ("save", "review"):
            title = "保存并提审" if operation == "review" else "保存平台草稿"
            prompt = ("确认上传包体、保存当前修改，并向平台提交审核？" if operation == "review"
                      else "确认上传文件并保存作品？")
            if not messagebox.askyesno(title, prompt, parent=self.dialog):
                return
        self.enable_save(False)
        if self.callback(manifest, self.manifest_dir, self.item_id, operation, self.completed, self) is False:
            self.enable_save()


def apply_work_manifest(client, manifest, base, item_id, operation):
    if operation != "draft":
        for package in manifest.get("packages") or ():
            filename = package.get("path") if isinstance(package, dict) else package
            if not isinstance(filename, str) or not filename:
                raise ValueError("上传清单中的包体缺少文件路径。")
            archive = (base or Path.cwd()) / filename
            if archive.suffix.lower() != ".zip" or not is_zipfile(archive):
                raise ValueError(f"开发者平台包体只支持有效的 ZIP 文件。请检查 {archive.name}")
    with TemporaryDirectory(prefix="ha-creator-work-") as temp:
        path = Path(temp) / "work.json"
        if base is not None:
            def localize(value):
                return str((base / value).resolve()) if isinstance(value, str) and value else value

            manifest = dict(manifest)
            if "packages" in manifest:
                manifest["packages"] = [dict(package, path=localize(package["path"])) if isinstance(package, dict)
                                        else localize(package) for package in manifest["packages"]]
            def localize_assets(group):
                for key in ("images", "description_images", "proof", "banner", "video"):
                    if key not in group:
                        continue
                    value = group[key]
                    if isinstance(value, dict):
                        group[key] = {name: localize(file) for name, file in value.items()}
                    elif isinstance(value, list):
                        group[key] = [localize(file) for file in value]
                    else:
                        group[key] = localize(value)

            localize_assets(manifest)
            if isinstance(manifest.get("sync"), dict):
                manifest["sync"] = dict(manifest["sync"])
                localize_assets(manifest["sync"])
        writing = manifest
        if operation == "draft":
            writing = dict(manifest["fields"])
        path.write_text(json.dumps(writing, ensure_ascii=False), encoding="utf-8")
        if operation == "draft":
            return client.run("draft", "put", "--category", manifest["category"], str(path), item_id or "new")
        options = {"preview": ["--dry-run"], "review": ["--submit"]}.get(operation, [])
        if item_id:
            return client.run("resource", "update", "--category", manifest["category"], *options, item_id, str(path),
                              timeout=600)
        return client.run("resource", "create", "--category", manifest["category"], *options, str(path), timeout=600)

