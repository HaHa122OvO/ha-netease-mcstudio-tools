"地图模组包导入"
from dataclasses import dataclass
import json
from pathlib import Path
from queue import Empty, Queue
import shutil
import tempfile
import threading
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed
from uuid import UUID

from bedrock_ui.dialogs import CenteredDialog, filedialog, messagebox


@dataclass(frozen=True)
class Pack:
    folder: Path
    kind: str
    pack_id: str
    version: list


KINDS = {"behavior_packs": "行为包", "resource_packs": "资源包"}


def read_pack(folder):
    path = folder / "manifest.json"
    if linked(path):
        raise ValueError(f"模组清单是链接：{path}")
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    header = manifest["header"]
    types = {module["type"] for module in manifest["modules"]}
    if "resources" in types and not types.intersection(("data", "script")):
        kind = "resource_packs"
    elif "resources" not in types and types.intersection(("data", "script")):
        kind = "behavior_packs"
    else:
        raise ValueError(f"{folder.name} 的 manifest.json 未声明可识别的包类型")
    version = header["version"]
    if not isinstance(version, list) or len(version) != 3 or any(type(part) is not int for part in version):
        raise ValueError(f"{folder.name} 的版本应为三个整数")
    return Pack(folder, kind, str(UUID(header["uuid"])), version)


def discover_packs(folder):
    folder = folder.resolve()
    if (folder / "manifest.json").is_file():
        candidates = [folder]
    else:
        candidates = [child for parent in (folder, folder / "behavior_packs", folder / "resource_packs")
                      if parent.is_dir() for child in sorted(parent.iterdir())
                      if child.is_dir() and (child / "manifest.json").is_file()]
    if not candidates:
        raise ValueError("所选文件夹中没有找到含 manifest.json 的模组包")
    return [read_pack(candidate) for candidate in candidates]


def project_pack_roots(project):
    roots = [project]
    for folder in (project, project / "behavior_packs", project / "resource_packs"):
        if folder.is_dir() and not linked(folder):
            roots.extend(path for path in sorted(folder.iterdir())
                         if path.is_dir() and not path.name.startswith(".") and not linked(path))
    for path in dict.fromkeys(roots):
        try:
            yield path, read_pack(path).kind
        except (KeyError, OSError, ValueError, TypeError):
            continue


def linked(path):
    return path.is_symlink() or path.is_junction()


def skipped_entries(directory, names):
    return [name for name in names if name in (".git", "__pycache__") or linked(Path(directory) / name)]


def world_lists(world, kind):
    return [world / f"{prefix}world_{kind}.json" for prefix in ("", "netease_")
            if (world / f"{prefix}world_{kind}.json").exists()
            or linked(world / f"{prefix}world_{kind}.json")] or [world / f"world_{kind}.json"]


def read_world_pack_rows(path):
    if linked(path):
        raise ValueError(f"启用列表是链接：{path.name}")
    if not path.exists():
        return []
    return parse_world_pack_rows(path.read_text(encoding="utf-8-sig"), path.name)


def parse_world_pack_rows(text, filename):
    rows = json.loads(text)
    # 网易客户端会把没有登记项的专用启用列表写成 JSON null。
    if rows is None:
        return []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"启用列表格式异常：{filename}")
    return rows


def installed_map_packs(world):
    installed = []
    for kind in KINDS:
        enabled = {}
        for path in world_lists(world, kind):
            if not path.is_file() or linked(path):
                continue
            try:
                rows = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict) and isinstance(row.get("pack_id"), str):
                        enabled.setdefault(row["pack_id"].lower(), row.get("version"))
        directory = world / kind
        if directory.is_dir() and not linked(directory):
            for child in sorted(directory.iterdir()):
                if linked(child) or not child.is_dir():
                    continue
                if not (child / "manifest.json").is_file():
                    installed.append((None, child.name, kind, None, "有目录 · 缺少清单"))
                    continue
                try:
                    pack = read_pack(child)
                except (OSError, ValueError, KeyError, TypeError):
                    installed.append((None, child.name, kind, None, "清单无法读取"))
                    continue
                status = "已启用" if pack.pack_id in enabled else "未启用"
                enabled.pop(pack.pack_id, None)
                installed.append((pack.pack_id, child.name, kind, pack.version, status))
        for pack_id, version in enabled.items():
            installed.append((pack_id, pack_id, kind, version, "已登记 · 缺少包文件"))
    return installed


def display_version(version):
    if isinstance(version, list):
        return ".".join(map(str, version))
    return str(version) if version is not None else "—"


def editable_world(folder):
    if linked(folder):
        raise ValueError(f"地图目录是链接：{folder}")
    world = folder.resolve(strict=True)
    if not world.is_dir():
        raise ValueError(f"地图路径不是目录：{world}")
    return world


def pack_directories(world, kind):
    directory = world / kind
    if linked(directory):
        raise ValueError(f"地图的包目录是链接：{directory}")
    if directory.exists() and not directory.is_dir():
        raise ValueError(f"地图的包目录不是文件夹：{directory}")
    if not directory.is_dir():
        return []
    return [child for child in directory.iterdir() if not linked(child) and child.is_dir()
            and (child / "manifest.json").is_file()]


def planned_destinations(world, packs):
    world = editable_world(world)
    plans = []
    installed_by_kind = {}
    identities = set()
    destinations = set()
    for pack in packs:
        directory = world / pack.kind
        if pack.kind not in installed_by_kind:
            installed_by_kind[pack.kind] = [read_pack(child) for child in pack_directories(world, pack.kind)]
        installed = installed_by_kind[pack.kind]
        matches = [current for current in installed if current.pack_id == pack.pack_id
                   or current.folder.name.casefold() == pack.folder.name.casefold()]
        if len(matches) > 1:
            raise ValueError(f"同一来源匹配到多个已安装包：{pack.folder.name}")
        previous = matches[0] if matches else None
        target = previous.folder if previous else directory / pack.folder.name
        if linked(target) or (target.exists() and previous is None):
            raise ValueError(f"目标同名目录不是可更新的模组包：{target.name}")
        source = pack.folder.resolve()
        if source.is_relative_to(world) or world.is_relative_to(source):
            raise ValueError("请选择地图目录之外的模组来源")
        if target in destinations or pack.pack_id in identities:
            raise ValueError(f"选择的包重复：{pack.folder.name}")
        identities.add(pack.pack_id)
        destinations.add(target)
        plans.append((pack, target, previous))
    return plans


def sync_pack_row(rows, pack, previous):
    old_id = previous.pack_id if previous else pack.pack_id
    matching = [index for index, row in enumerate(rows)
                if str(row.get("pack_id", "")).casefold() in (old_id, pack.pack_id)]
    if not matching:
        rows.append({"pack_id": pack.pack_id, "type": "Addon", "version": pack.version})
        return
    rows[matching[0]].update(pack_id=pack.pack_id, version=pack.version)
    for index in reversed(matching[1:]):
        del rows[index]


def updated_dependencies(world, plans):
    replacements = {old.pack_id: pack for pack, _, old in plans
                    if old is not None and old.pack_id != pack.pack_id}
    if not replacements:
        return
    overwritten = {target for _, target, _ in plans}
    for kind in KINDS:
        for folder in pack_directories(world, kind):
            if folder in overwritten:
                continue
            path = folder / "manifest.json"
            if linked(path):
                raise ValueError(f"模组清单是链接：{path}")
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            changed = False
            for dependency in data.get("dependencies", ()):
                pack = replacements.get(str(dependency.get("uuid", "")).casefold())
                if pack is not None:
                    dependency.update(uuid=pack.pack_id, version=pack.version)
                    changed = True
            if changed:
                yield path, data


def stage_json(stage, filename, data):
    staged = stage / filename
    staged.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return staged


class PackRollbackError(OSError):
    pass


def commit_pack_changes(world, changes, label, *, rollback_directory=None):
    def check_target(target):
        if (linked(world) or linked(target.parent) or linked(target)
                or not target.resolve().is_relative_to(world)):
            raise ValueError(f"地图模组路径无效：{target}")

    for _, target in changes:
        check_target(target)
    backup = rollback_directory
    backed_up = []
    written = []
    try:
        for staged, target in changes:
            check_target(target)
            if target.exists():
                if backup is None:
                    backup = Path(tempfile.mkdtemp(prefix=f".{world.name}-{label}备份-", dir=world.parent))
                saved = backup / target.relative_to(world)
                saved.parent.mkdir(parents=True, exist_ok=True)
                target.replace(saved)
                backed_up.append((saved, target))
            if staged is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                staged.replace(target)
                written.append((target, staged))
    except (OSError, ValueError) as error:
        try:
            for target, staged in reversed(written):
                target.replace(staged)
            for saved, target in reversed(backed_up):
                saved.replace(target)
        except OSError as restore_error:
            raise PackRollbackError(f"地图模组未能全部恢复：{restore_error}\n原文件位于 {backup}") from error
        raise
    return backup


def import_packs(world, packs):
    world = editable_world(world)
    plans = planned_destinations(world, packs)
    if not plans:
        raise ValueError("请先选择模组文件夹")
    edits = {}
    for pack, _, previous in plans:
        for path in world_lists(world, pack.kind):
            if path not in edits:
                edits[path] = read_world_pack_rows(path)
            sync_pack_row(edits[path], pack, previous)

    with tempfile.TemporaryDirectory(prefix=".ha-import-", dir=world.parent) as staging:
        stage = Path(staging)
        changes = []
        for index, (pack, target, _) in enumerate(plans):
            staged = stage / f"pack-{index}"
            shutil.copytree(pack.folder, staged, ignore=skipped_entries)
            copied = read_pack(staged)
            if (copied.kind, copied.pack_id, copied.version) != (pack.kind, pack.pack_id, pack.version):
                raise ValueError(f"复制期间源包发生变化：{pack.folder.name}")
            changes.append((staged, target))
        edits.update(updated_dependencies(world, plans))
        for index, (path, data) in enumerate(edits.items()):
            changes.append((stage_json(stage, f"config-{index}.json", data), path))
        backup = commit_pack_changes(world, changes, "导入")
    return len(plans), sum(previous is not None for _, _, previous in plans), backup


def clear_map_packs(folder):
    world = editable_world(folder)
    directories = []
    lists = []
    count = 0
    for kind in KINDS:
        directory = world / kind
        if linked(directory):
            raise ValueError(f"地图的包目录是链接：{directory}")
        if directory.exists():
            if not directory.is_dir():
                raise ValueError(f"地图的包目录不是文件夹：{directory}")
            entries = sum(1 for _ in directory.iterdir())
            if entries:
                directories.append(directory)
                count += entries
        for path in world_lists(world, kind):
            if linked(path):
                raise ValueError(f"启用列表是链接：{path.name}")
            if path.exists():
                if not path.is_file():
                    raise ValueError(f"启用列表不是文件：{path.name}")
                lists.append(path)
    if not directories and not lists:
        return 0

    temporary = tempfile.TemporaryDirectory(prefix=".ha-clear-packs-", dir=world.parent, delete=False)
    stage = Path(temporary.name).resolve(strict=True)
    if stage.parent != world.parent or linked(Path(temporary.name)):
        raise ValueError(f"地图清空暂存目录无效：{stage}")
    try:
        changes = []
        for directory in directories:
            empty = stage / directory.name
            empty.mkdir()
            changes.append((empty, directory))
        changes.extend((stage_json(stage, f"list-{index}.json", []), path) for index, path in enumerate(lists))
        commit_pack_changes(world, changes, "清空模组", rollback_directory=stage / "originals")
    except PackRollbackError:
        raise
    except Exception:
        temporary.cleanup()
        raise
    try:
        temporary.cleanup()
    except OSError as error:
        raise OSError(f"地图已清空，但暂存文件未能全部删除：{stage}") from error
    return count


def randomize_map_uuids(folder):
    from work_library.addon_uuid import regenerate_uuids

    world = editable_world(folder)
    packs = [read_pack(path) for kind in KINDS for path in pack_directories(world, kind)]
    if not packs:
        raise ValueError("地图里没有可随机 UUID 的模组包")
    count, _ = regenerate_uuids(world, packs=packs)
    return count, len(packs)


class ImportWindow:
    def __init__(self, parent, project, addons, on_changed=lambda: None):
        self.project = project
        self.on_changed = on_changed
        self.addons = {str(index): addon for index, addon in enumerate(addons)}
        self.window = CenteredDialog(parent, "地图模组配置")
        self.window.geometry("740x465")
        self.window.minsize(640, 400)
        self.window.bind("<Escape>", lambda _: self.close())
        self.window.close_action = self.close
        self.sources = {}
        self.results = Queue()
        self.busy = False
        self.status = widgets.StringVar(master=self.window)
        self.panel = panel = themed.Frame(self.window, padding=18)
        panel.pack(fill="both", expand=True)
        themed.Label(panel, text=project.name, font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w")
        themed.Label(panel, text=str(project.folder), wraplength=610).pack(anchor="w", pady=(0, 10))
        bar = themed.Frame(panel)
        bar.pack(fill="x", pady=(0, 8))
        self.add_button = themed.Button(bar, text="从附加包选择…", command=self.show_addons)
        self.add_button.pack(side="left", padx=(0, 8))
        self.clear_pending_button = themed.Button(bar, text="清空待导入", command=self.clear)
        self.clear_pending_button.pack(side="left", padx=(0, 8))
        self.clear_installed_button = themed.Button(bar, text="清空已导入模组", command=self.clear_installed)
        self.clear_installed_button.pack(side="left")
        footer = themed.Frame(panel)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        self.uuid_button = themed.Button(footer, text="重新随机 UUID", command=self.randomize_uuids)
        self.uuid_button.pack(side="left", padx=(0, 8))
        themed.Label(footer, textvariable=self.status).pack(side="left")
        self.submit_button = themed.Button(footer, text="导入并启用", command=self.submit)
        self.submit_button.pack(side="right")
        self.close_button = themed.Button(footer, text="关闭", command=self.close)
        self.close_button.pack(side="right", padx=6)
        table_panel = themed.Frame(panel)
        table_panel.pack(fill="both", expand=True)
        scrollbar = themed.Scrollbar(table_panel)
        scrollbar.pack(side="right", fill="y")
        self.table = themed.Treeview(table_panel, columns=("name", "kind", "state", "old", "new"), show="headings",
                                  height=1, yscrollcommand=scrollbar.set)
        scrollbar.configure(command=self.table.yview)
        for column, title, width in (("name", "模组包", 220), ("kind", "类型", 70), ("state", "状态", 125),
                                      ("old", "地图版本", 80), ("new", "源版本", 80)):
            self.table.heading(column, text=title)
            self.table.column(column, width=width, stretch=column == "name")
        self.table.pack(side="left", fill="both", expand=True)
        self.picker = self.build_picker()
        self.update_table()
        self.window.show()

    def build_picker(self):
        panel = themed.Frame(self.window, padding=18)
        themed.Label(panel, text="选择本地附加包", font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w")
        search = themed.Frame(panel)
        search.pack(fill="x", pady=10)
        themed.Label(search, text="搜索名称或 ID").pack(side="left", padx=(0, 8))
        self.query = widgets.StringVar()
        self.search_entry = themed.Entry(search, textvariable=self.query)
        self.search_entry.pack(side="left", fill="x", expand=True)
        footer = themed.Frame(panel)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        themed.Button(footer, text="手动选择文件夹…", command=self.add_folder).pack(side="left")
        themed.Button(footer, text="添加选中项", command=self.add_selected).pack(side="right")
        themed.Button(footer, text="返回", command=self.show_config).pack(side="right", padx=6)
        listing = themed.Frame(panel)
        listing.pack(fill="both", expand=True)
        scrollbar = themed.Scrollbar(listing)
        scrollbar.pack(side="right", fill="y")
        self.addon_table = themed.Treeview(listing, columns=("name", "date"), show="headings",
                                       selectmode="extended", height=1, yscrollcommand=scrollbar.set)
        self.addon_table.heading("name", text="附加包名称")
        self.addon_table.heading("date", text="修改日期")
        self.addon_table.column("name", width=420)
        self.addon_table.column("date", width=120, stretch=False)
        self.addon_table.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=self.addon_table.yview)
        self.addon_table.bind("<Double-Button-1>", self.add_selected)
        self.query.trace_add("write", self.filter_addons)
        self.filter_addons()
        return panel

    def show_addons(self):
        self.panel.pack_forget()
        self.picker.pack(fill="both", expand=True)
        self.search_entry.focus_set()

    def show_config(self):
        self.picker.pack_forget()
        self.panel.pack(fill="both", expand=True)

    def filter_addons(self, *_):
        self.addon_table.delete(*self.addon_table.get_children())
        query = self.query.get().strip().casefold()
        for key, addon in self.addons.items():
            if query in addon.name.casefold() or query in addon.folder.name.casefold():
                self.addon_table.insert("", "end", iid=key, values=(addon.name, f"{addon.updated:%Y-%m-%d}"))

    def add_selected(self, _event=None):
        keys = self.addon_table.selection()
        if keys:
            self.add_sources([self.addons[key].folder for key in keys])

    def add_folder(self):
        if self.busy:
            return
        selected = filedialog.askdirectory(parent=self.window, title="选择附加包工程或单个模组包",
                                           initialdir=self.project.folder.parent.parent / "AddOn")
        if selected:
            self.add_sources([Path(selected)])

    def add_sources(self, folders):
        try:
            batch = [pack for folder in folders for pack in discover_packs(folder)]
            sources = self.sources | {pack.pack_id: pack for pack in batch}
            if len({pack.pack_id for pack in batch}) != len(batch):
                raise ValueError("所选目录包含重复的模组 UUID")
            plans = planned_destinations(self.project.folder, sources.values())
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror("添加模组文件夹", str(error), parent=self.window)
            return
        self.sources = sources
        self.update_table(plans)
        self.show_config()

    def clear(self):
        if not self.busy:
            self.sources.clear()
            self.update_table()

    def update_table(self, plans=None):
        installed = installed_map_packs(self.project.folder)
        self.can_clear = self.project.folder.is_dir()
        self.can_randomize = any(pack_id is not None and state != "已登记 · 缺少包文件"
                                 for pack_id, _, _, _, state in installed)
        if plans is None and self.sources:
            try:
                plans = planned_destinations(self.project.folder, self.sources.values())
            except (OSError, ValueError, KeyError, TypeError):
                plans = []
        updates = {(old.kind, old.pack_id): pack for pack, _, old in plans or () if old is not None}
        pending = {(pack.kind, pack.pack_id): pack for pack in self.sources.values()}
        self.table.delete(*self.table.get_children())
        for pack_id, name, kind, version, state in installed:
            selected = updates.get((kind, pack_id)) or pending.get((kind, pack_id))
            if selected:
                pending.pop((selected.kind, selected.pack_id), None)
                state += " · 待覆盖" if (kind, pack_id) in updates else " · 待导入"
            self.table.insert("", "end", values=(name, KINDS[kind], state, display_version(version),
                                                 display_version(selected.version) if selected else "—"))
        for pack in pending.values():
            self.table.insert("", "end", values=(pack.folder.name, KINDS[pack.kind], "待导入", "—",
                                                 display_version(pack.version)))
        self.update_buttons()

    def update_buttons(self):
        choices = ((self.add_button, True), (self.close_button, True),
                   (self.submit_button, bool(self.sources)), (self.clear_pending_button, bool(self.sources)),
                   (self.clear_installed_button, self.can_clear), (self.uuid_button, self.can_randomize))
        for button, available in choices:
            button.state(["!disabled"] if available and not self.busy else ["disabled"])

    def close(self):
        if not self.busy:
            if self.picker.winfo_manager():
                self.show_config()
            else:
                self.window.dismiss()

    def submit(self):
        if not self.busy and self.sources:
            self.start_job("导入模组", self.run_import, tuple(self.sources.values()))

    def clear_installed(self):
        if self.busy:
            return
        if messagebox.askyesno("清空已导入模组",
                               "将永久删除地图 behavior_packs 和 resource_packs 里的全部内容，"
                               "并清空模组启用列表。此操作不创建备份。继续吗？",
                               parent=self.window, default="no"):
            self.start_job("清空已导入模组", self.run_clear_installed)

    def randomize_uuids(self):
        if not self.busy:
            self.start_job("重新随机 UUID", self.run_randomize)

    def start_job(self, title, action, *args):
        self.busy = True
        self.update_buttons()
        self.status.set(f"{title}中…")

        def work():
            try:
                result = action(*args)
            except Exception as error:
                self.results.put((str(error) or type(error).__name__, None))
            else:
                self.results.put((None, result))

        threading.Thread(target=work).start()
        self.window.after(100, self.finish, title)

    def run_import(self, packs):
        count, updated, backup = import_packs(self.project.folder, packs)
        result = f"已启用 {count} 个模组包，新增 {count - updated} 个，覆盖 {updated} 个"
        return result + (f"\n备份目录 {backup}" if backup else "")

    def run_clear_installed(self):
        count = clear_map_packs(self.project.folder)
        return f"已清空行为包和资源包目录，共删除 {count} 项，并清空模组启用列表"

    def run_randomize(self):
        count, packs = randomize_map_uuids(self.project.folder)
        return f"已更新 {packs} 个模组包的 {count} 个 UUID"

    def finish(self, title):
        try:
            error, result = self.results.get_nowait()
        except Empty:
            self.window.after(100, self.finish, title)
            return
        self.busy = False
        self.status.set("")
        if error:
            self.update_table()
            messagebox.showerror(title, error, parent=self.window)
            return
        if title == "导入模组":
            self.sources.clear()
        self.update_table()
        self.on_changed()
        messagebox.showinfo(title, result, parent=self.window)
