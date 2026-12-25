"附加包本地配置、版本和 UUID 变更"
from datetime import datetime
import json
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed
from uuid import UUID

from game_testing.bedrock_level import edited_world_settings, read_world_settings
from work_library.addon_uuid import commit_configuration, read_document, uuid_edits
from work_library.map_pack_import import KINDS, discover_packs, display_version, linked, world_lists
from bedrock_ui.theme import HIGHLIGHT
from bedrock_ui.dialogs import CenteredDialog, messagebox


def project_metadata(project, filename):
    path = project / filename
    if not path.exists() and not linked(path):
        return {}
    _, data = read_document(path)
    if not isinstance(data, dict):
        raise ValueError(f"配置格式异常：{path.name}")
    return data


def is_map_save(folder):
    level = folder / "level.dat"
    return not linked(folder) and not linked(level) and level.is_file()


def next_pack_version(version):
    return [version[0], version[1], version[2] + 1]


def apply_version_upgrades(project, selected, edits):
    selected = {pack.folder: pack for pack in selected}
    manifests = {}
    new_versions = {}
    for pack in discover_packs(project):
        path = pack.folder / "manifest.json"
        if not path.resolve().is_relative_to(project) or any(
            linked(parent) for parent in (pack.folder, *pack.folder.parents) if parent.is_relative_to(project)
        ):
            raise ValueError(f"模组包目录是链接：{pack.folder}")
        original, data = edits[path] if path in edits else read_document(path)
        manifests[path] = original, data
        before = selected.pop(pack.folder, None)
        if before is None:
            continue
        header = data["header"]
        if pack.pack_id != before.pack_id or header["version"] != before.version:
            raise ValueError(f"包版本或 UUID 已变化，请重新打开配置：{pack.folder.name}")
        updated = next_pack_version(before.version)
        header["version"] = updated
        new_versions[str(UUID(header["uuid"]))] = updated
        for module in data["modules"]:
            if module.get("version") == before.version:
                module["version"] = updated
                new_versions[str(UUID(module["uuid"]))] = updated
        edits[path] = original, data
    if selected:
        missing = next(iter(selected.values()))
        raise ValueError(f"找不到待升级的包：{missing.folder.name}")

    def update_reference(row, field):
        value = row.get(field)
        version = new_versions.get(value.casefold()) if isinstance(value, str) else None
        if version is None or row.get("version") == version:
            return False
        row["version"] = version
        return True

    for path, (original, data) in manifests.items():
        changed = False
        for dependency in data.get("dependencies", ()):
            changed = update_reference(dependency, "uuid") or changed
        if changed:
            edits[path] = original, data
    for kind in KINDS:
        for path in world_lists(project, kind):
            if not path.exists() and not linked(path):
                continue
            original, rows = edits[path] if path in edits else read_document(path)
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError(f"启用列表格式异常：{path.name}")
            changed = False
            for row in rows:
                changed = update_reference(row, "pack_id") or changed
            if changed:
                edits[path] = original, rows


def save_addon_configuration(project, rename, selected, randomize, *, settings=None, rules=None):
    if linked(project):
        raise ValueError("无法修改链接工程的配置")
    project = project.resolve(strict=True)
    initial = uuid_edits(project)[0] if randomize else ()
    edits = {path: (original, data) for path, original, data in initial}
    if selected:
        apply_version_upgrades(project, selected, edits)
    if rename is not None:
        renamed = False
        for filename, key in (("work.mcscfg", "Name"), ("studio.json", "EditName")):
            path = project / filename
            if not path.exists() and not linked(path):
                continue
            original, data = read_document(path)
            if not isinstance(data, dict):
                raise ValueError(f"配置格式异常：{path.name}")
            renamed = True
            if data.get(key) != rename:
                data[key] = rename
                edits[path] = original, data
        level = project / "level.dat"
        category = project.parent.name.casefold()
        map_save = category != "addon" and is_map_save(project)
        if category != "addon" and not map_save and (category == "map" or level.exists() or linked(level)):
            raise ValueError("地图缺少可修改的 level.dat")
        if map_save:
            original = level.read_bytes()
            updated = edited_world_settings(original, settings or {}, rules or {}, rename)
            if original != updated:
                edits[level] = original, updated
            title = project / "levelname.txt"
            if linked(title):
                raise ValueError("地图名称文件是链接：levelname.txt")
            original = title.read_bytes() if title.exists() else None
            updated = rename.encode("utf-8")
            if original:
                if original.startswith(b"\xef\xbb\xbf"):
                    updated = b"\xef\xbb\xbf" + updated
                if original.endswith(b"\r\n"):
                    updated += b"\r\n"
                elif original.endswith(b"\n"):
                    updated += b"\n"
            if original != updated:
                edits[title] = original, updated
        if not renamed:
            if not map_save:
                raise ValueError("没有找到可以保存作品名称的配置文件")
            metadata = {"UID": project.name, "Name": rename, "Type": 1,
                        "UpdateTime": datetime.now().strftime("%m/%d/%Y %H:%M:%S")}
            edits[project / "work.mcscfg"] = None, metadata
    if rename is None and (settings is not None or rules is not None):
        if not is_map_save(project):
            raise ValueError("地图缺少可修改的 level.dat")
        level = project / "level.dat"
        original = level.read_bytes()
        updated = edited_world_settings(original, {} if settings is None else settings,
                                        {} if rules is None else rules)
        if original != updated:
            edits[level] = original, updated
    documents = [(path, original, data) for path, (original, data) in edits.items()]
    return commit_configuration(project, documents, backup_parent=project.parent / ".ha-addon-config-backups",
                                create_backup=not randomize)


def get_map_settings(project):
    if not is_map_save(project):
        raise ValueError("地图缺少可读取的 level.dat")
    return read_world_settings((project / "level.dat").read_bytes())


def set_map_settings(project, *, settings=None, rules=None, name=None):
    if name is not None:
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or any(ord(c) < 32 for c in name):
            raise ValueError("作品名称应为 1 到 80 个字符，且不能包含控制字符")
        name = name.strip()
    backup = save_addon_configuration(project, name, (), False, settings=settings, rules=rules)
    return {**get_map_settings(project), "backup": str(backup) if backup else None}


class AddonConfigDialog(CenteredDialog):
    def __init__(self, owner, project, on_saved):
        super().__init__(owner, "附加包配置", animate=True)
        self.project = project
        self.on_saved = on_saved
        self.upgrades = set()
        self.randomize = False
        try:
            work = project_metadata(project.folder, "work.mcscfg")
            studio = project_metadata(project.folder, "studio.json")
        except (OSError, ValueError) as error:
            self.destroy()
            raise ValueError(str(error)) from error
        self.original_name = str(work.get("Name") or studio.get("EditName") or project.name)
        self.records = work.get("ImportHistoryList") or []
        self.name = widgets.StringVar(master=self, value=self.original_name)
        self.status = widgets.StringVar(master=self)
        try:
            self.packs = discover_packs(project.folder)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.packs = []
            self.status.set(str(error))
        self.geometry("648x522")
        self.minsize(575, 457)
        self.bind("<Escape>", lambda _: self.dismiss())

        layout = themed.Frame(self, padding=(20, 16, 20, 16))
        layout.pack(fill="both", expand=True)
        themed.Label(layout, text="作品名称").pack(anchor="w")
        self.name_entry = themed.Entry(layout, textvariable=self.name)
        self.name_entry.pack(fill="x", pady=(3, 10))

        info = themed.Frame(layout, padding=(0, 0, 0, 10))
        info.pack(fill="x")
        for column, (label, value) in enumerate((
            ("作品分区", "基岩版作品"), ("作品分类", "附加包"),
            ("编辑器版本", studio.get("EditVersion") or studio.get("CreateVersion") or "未记录"),
        )):
            info.columnconfigure(column, weight=1)
            themed.Label(info, text=label).grid(row=0, column=column, sticky="w", pady=(0, 4))
            display = themed.Entry(info, width=18)
            display.insert(0, value)
            display.state(("readonly",))
            display.grid(row=1, column=column, sticky="ew", padx=(0, 8) if column < 2 else (0, 0))

        footer = themed.Frame(layout)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        themed.Button(footer, text="确定", style="Action.TButton", command=self.save).pack(side="right")
        themed.Button(footer, text="取消", command=self.dismiss).pack(side="right", padx=(0, 8))
        themed.Button(footer, text="导入记录", command=self.open_import_records).pack(side="left")
        self.uuid_button = themed.Button(footer, text="随机 UUID", command=self.toggle_uuid)
        self.uuid_button.pack(side="left", padx=(8, 0))

        themed.Label(layout, textvariable=self.status, wraplength=580).pack(side="bottom", anchor="w", pady=(7, 0))
        controls = themed.Frame(layout)
        controls.pack(side="bottom", fill="x", pady=(7, 0))
        self.all_button = themed.Button(controls, text="全部升级", command=self.toggle_all)
        self.all_button.pack(side="right")
        themed.Label(controls, text="点击升级列勾选待升级的包").pack(side="left")

        table = themed.Frame(layout)
        table.pack(fill="both", expand=True)
        scroll = themed.Scrollbar(table)
        scroll.pack(side="right", fill="y")
        self.tree = themed.Treeview(table, columns=("kind", "pack", "current", "next", "upgrade"),
                                 show="headings", selectmode="browse", height=5, yscrollcommand=scroll.set)
        for key, heading, width in (("kind", "类型", 70), ("pack", "包目录", 211), ("current", "当前版本", 88),
                                     ("next", "升级后版本", 98), ("upgrade", "升级", 75)):
            self.tree.heading(key, text=heading)
            self.tree.column(key, width=width, stretch=key=="pack", anchor="w" if key=="pack" else "center")
        self.tree.tag_configure("pending", foreground=HIGHLIGHT)
        self.tree.pack(fill="both", expand=True)
        scroll.configure(command=self.tree.yview)
        self.tree.bind("<ButtonRelease-1>", self.click_row)
        self.tree.bind("<space>", self.toggle_selected)
        if not self.packs:
            self.uuid_button.state(("disabled",))
            self.all_button.state(("disabled",))
        self.refresh_rows()

    def refresh_rows(self):
        for i, pack in enumerate(self.packs):
            key = str(i)
            chosen = i in self.upgrades
            values = (KINDS[pack.kind], pack.folder.name, display_version(pack.version),
                      display_version(next_pack_version(pack.version)), "已选" if chosen else "升级")
            if self.tree.exists(key):
                self.tree.item(key, values=values, tags=("pending",) if chosen else ())
            else:
                self.tree.insert("", "end", iid=key, values=values)
        all_selected = bool(self.packs) and len(self.upgrades) == len(self.packs)
        self.all_button.configure(text="取消全部升级" if all_selected else "全部升级")

    def click_row(self, event):
        if self.tree.identify_column(event.x) == "#5":
            row = self.tree.identify_row(event.y)
            if row:
                self.toggle_pack(int(row))

    def toggle_selected(self, _event):
        selected = self.tree.selection()
        if selected:
            self.toggle_pack(int(selected[0]))
        return "break"

    def toggle_pack(self, index):
        self.upgrades.symmetric_difference_update({index})
        self.refresh_rows()

    def toggle_all(self):
        self.upgrades = set() if len(self.upgrades) == len(self.packs) else set(range(len(self.packs)))
        self.refresh_rows()

    def toggle_uuid(self):
        self.randomize = not self.randomize
        self.uuid_button.configure(text="已选随机 UUID" if self.randomize else "随机 UUID",
                                   style="Action.TButton" if self.randomize else "TButton")

    def open_import_records(self):
        if not isinstance(self.records, list) or not self.records:
            messagebox.showinfo("导入记录", "此作品没有导入记录。", parent=self)
            return
        dialog = CenteredDialog(self, "导入记录", animate=True)
        dialog.geometry("525x310")
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        frame = themed.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        footer = themed.Frame(frame)
        footer.pack(side="bottom", fill="x", pady=(7, 0))
        themed.Button(footer, text="关闭", command=dialog.dismiss).pack(side="right")
        scroll = themed.Scrollbar(frame)
        scroll.pack(side="right", fill="y")
        tree = themed.Treeview(frame, columns=("name", "date"), show="headings", yscrollcommand=scroll.set)
        tree.heading("name", text="名称")
        tree.heading("date", text="导入时间")
        tree.column("name", width=260)
        tree.column("date", width=170)
        for record in self.records:
            if isinstance(record, dict):
                tree.insert("", "end", values=(record.get("Name", ""), record.get("Date", "")))
        tree.pack(fill="both", expand=True)
        scroll.configure(command=tree.yview)
        dialog.show()
        self.wait_window(dialog)
        self.grab_set()
        self.focus_dialog()

    def save(self):
        name = self.name.get().strip()
        if not name:
            self.status.set("请输入作品名称")
            self.name_entry.focus_set()
            return
        rename = name if name != self.original_name else None
        try:
            backup = save_addon_configuration(self.project.folder, rename,
                                               [self.packs[i] for i in sorted(self.upgrades)], self.randomize)
        except (OSError, ValueError, TypeError, KeyError) as error:
            messagebox.showerror("保存附加包配置", str(error), parent=self)
            return
        self.dismiss(lambda: self.on_saved(name, backup))
