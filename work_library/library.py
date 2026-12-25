"本地 MC Studio 作品库"
from contextlib import contextmanager
from dataclasses import dataclass
import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from time import monotonic
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import font, themed
from uuid import uuid4
import winreg
import zipfile
import zlib

from fissix.pgen2.parse import ParseError
from fissix.pgen2.tokenize import TokenError

from PIL import Image, ImageOps
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy
from bedrock_ui.qt_api import pil_pixmap
from work_library.addon_config import AddonConfigDialog, get_map_settings, is_map_save, set_map_settings
from work_library.map_pack_import import ImportWindow, discover_packs, linked, project_pack_roots, skipped_entries
from bedrock_ui.dialogs import CenteredDialog, ask_text, filedialog, messagebox, simpledialog
from game_testing.launcher import GameTestDialog, find_game_versions
from game_testing.map_source import preview_test_map
from game_testing.retained import clear_test_worlds, convert_test, delete_retained_test, resume_test, retained_tests
from work_library.pack_layout import complete_pack_directories, required_pack_directories, validate_pack_directory
from work_library.recycle_project import recycle_project
from work_library.export_source import PythonCleanup, analyze_docstring_uses, strip_python_source
from work_library.python_packages import complete_python_packages
from bedrock_ui.collections import CheckList, ScrollPanel
from bedrock_ui.navigation import PageNavigation, SearchField
from bedrock_ui.skin import PixelMenu, icon_tooltip, pixel_icon, skin_for, texture_frame
from bedrock_ui.widgets import button as menu_button, dropdown, progress, toggle
from bedrock_ui.theme import ACCENT, BG, CARD, FIELD, INK, MUTED, PAPER, PAPER_INK, PAPER_MUTED, RIM

DEFAULT_DOWNLOAD = Path("C:/MCStudioDownload")
STATE = Path(os.environ["LOCALAPPDATA"]) / "HaDeveloperMenu" / "library.json"
LOCATION = STATE.with_name("location.json")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "HaDeveloperMenu"
STORED_BACKUP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ogg", ".mp3", ".opus", ".flac",
    ".mp4", ".webm", ".zip", ".mcpack", ".mcaddon", ".mcworld", ".7z", ".gz",
}


@dataclass(frozen=True)
class DownloadLocation:
    download: Path
    cpp: Path
    accounts: tuple[Path, ...]

    def select(self, account):
        for cpp in self.accounts:
            if cpp.parent.name.casefold() == account.casefold():
                return DownloadLocation(self.download, cpp, self.accounts)
        raise ValueError(f"没有找到本地作品账号 {account}")


@dataclass
class Project:
    folder: Path
    kind: str
    name: str
    updated: datetime
    cover: Path | None


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def account_workspaces(download):
    """遍历 work 的直属子目录，通过账号自己的 Cpp 目录识别账号。"""
    work = os.path.join(download, "work")
    try:
        accounts = []
        with os.scandir(work) as entries:
            for entry in entries:
                if entry.name.startswith(".") or not entry.is_dir(follow_symlinks=False) or linked(Path(entry.path)):
                    continue
                cpp = Path(os.path.join(work, entry.name, "Cpp"))
                if cpp.is_dir() and not linked(cpp):
                    accounts.append(cpp)
        return tuple(sorted(accounts, key=lambda cpp: cpp.parent.name.casefold()))
    except (FileNotFoundError, NotADirectoryError):
        return ()


def resolve_download(folder):
    """支持下载根目录、work 目录、账号目录和 Cpp 目录。"""
    selected = Path(folder).resolve()
    # 从路径形状推断下载根目录，只枚举对应的 work 一级。
    download = selected
    if selected.name.casefold() == "work":
        download = selected.parent
    elif selected.parent.name.casefold() == "work":
        download = selected.parent.parent
    elif selected.name.casefold() == "cpp" and selected.parent.parent.name.casefold() == "work":
        download = selected.parent.parent.parent
    accounts = account_workspaces(download)
    if selected == download or selected == Path(os.path.join(download, "work")):
        return DownloadLocation(download, accounts[0], accounts) if accounts else None
    cpp = next((cpp for cpp in accounts if selected in (cpp, cpp.parent)), None)
    return DownloadLocation(download, cpp, accounts) if cpp else None


def download_candidates():
    saved = read_json(LOCATION).get("download")
    if isinstance(saved, str) and saved:
        yield Path(saved)
    yield DEFAULT_DOWNLOAD
    yield Path.home() / "MCStudioDownload"
    for variable in ("LOCALAPPDATA", "APPDATA", "PUBLIC", "ProgramData"):
        location = os.environ.get(variable)
        if location:
            base = Path(location)
            yield base / "MCStudioDownload"
            yield base / "Netease" / "MCStudioDownload"
    drives = ctypes.windll.kernel32.GetLogicalDrives()
    for index in range(26):
        drive = f"{chr(65 + index)}:\\"
        if drives & (1 << index) and ctypes.windll.kernel32.GetDriveTypeW(drive) == 3:
            yield Path(drive) / "MCStudioDownload"


def locate_download():
    checked = set()
    for candidate in download_candidates():
        if candidate in checked:
            continue
        checked.add(candidate)
        try:
            resolved = resolve_download(candidate)
        except OSError:
            continue
        if resolved:
            return resolved
    return None


def grid_geometry(width, height, text_height):
    columns = max(1, width // 230)
    cover_width = max(1, width // columns - 28)
    cover_height = max(62, round(cover_width * 9 / 16))
    rows = max(1, height // (cover_height + text_height))
    return columns, rows, (cover_width, cover_height)


def placeholder_cover(size, kind, skin):
    image = Image.new("RGBA", size)
    pixel, _ = skin.source("world_glyph_color_2x" if kind == "地图" else "icon_crafting")
    scale = max(1, min(3, min(size) // max(pixel.size)))
    pixel = pixel.resize((pixel.width * scale, pixel.height * scale), Image.Resampling.NEAREST)
    image.alpha_composite(pixel, ((image.width - pixel.width) // 2, (image.height - pixel.height) // 2))
    return image


def read_updated_time(value, folder):
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).astimezone()
        except ValueError:
            for pattern in ("%Y/%m/%d %H:%M:%S", "%m/%d/%Y %H:%M:%S"):
                try:
                    return datetime.strptime(value, pattern).astimezone()
                except ValueError:
                    continue
    return datetime.fromtimestamp(folder.stat().st_mtime).astimezone()


def update_project_timestamp(project):
    from mod_editor.documents import Configuration, Document

    folder = project.folder
    if linked(folder):
        raise ValueError("不能写入链接目录的作品时间")
    folder = folder.resolve(strict=True)
    updated = datetime.now().astimezone().replace(microsecond=0)
    path = folder / "work.mcscfg"
    if path.exists() or linked(path):
        record = Configuration(path, folder, folder, "其他 JSON", "工程", path.stem)
        document = Document(record)
        data = document.node(())
        if not isinstance(data, dict):
            raise ValueError("work.mcscfg 的根节点应为对象")
        old = data.get("UpdateTime")
        pattern = "%Y/%m/%d %H:%M:%S"
        if isinstance(old, str) and re.match(r"^\d{1,2}/\d{1,2}/\d{4} ", old):
            pattern = "%m/%d/%Y %H:%M:%S"
        value = updated.strftime(pattern)
        document.source = (document.replace(("UpdateTime",), value) if "UpdateTime" in data
                           else document.replace((), data | {"UpdateTime": value}))
        document.save()
    else:
        os.utime(folder, (folder.stat().st_atime, updated.timestamp()))
    project.updated = updated


def read_project(folder, label):
    config = read_json(folder / "work.mcscfg")
    studio = read_json(folder / "studio.json") if not config.get("Name") else {}
    if not config and not studio and (label != "地图" or not is_map_save(folder)):
        return None
    name = config.get("Name") or studio.get("EditName")
    if not name and label == "地图":
        level_name = folder / "levelname.txt"
        if not linked(level_name):
            try:
                name = level_name.read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeError):
                pass
    name = name or folder.name
    updated = read_updated_time(config.get("UpdateTime"), folder)
    cover = next((folder / filename for filename in ("world_icon.jpeg", "world_icon.png", "pack_icon.png")
                  if (folder / filename).is_file()), None)
    if cover is None and label == "附加包":
        cover = next(folder.glob("*/pack_icon.png"), None)
    return Project(folder, label, str(name), updated, cover)


def scan_projects(root):
    projects = []
    for kind, label in (("Map", "地图"), ("AddOn", "附加包")):
        directory = root / kind
        if not directory.is_dir():
            continue
        for folder in directory.iterdir():
            if folder.is_dir():
                project = read_project(folder, label)
                if project is not None:
                    projects.append(project)
    return sorted(projects, key=lambda project: project.updated, reverse=True)


def rewrite_copy_metadata(staged, source, target, name, kind):
    metadata = {}
    for filename in ("work.mcscfg", "studio.json"):
        path = staged / filename
        if path.is_file():
            content = read_json(path)
            if not content:
                raise ValueError(f"无法读取工程配置：{filename}")
            metadata[filename] = content
    if not metadata:
        raise ValueError("工程目录缺少 MC Studio 配置")

    config = metadata.get("work.mcscfg", {})
    studio = metadata.get("studio.json", {})
    old_ids = {value.casefold() for value in (source.name, config.get("UID"), studio.get("Id"))
               if isinstance(value, str) and value}
    pattern = re.compile(r"(?:" + "|".join(map(re.escape, {str(source), source.as_posix()}))
                         + r")(?![\w.-])", re.IGNORECASE)

    def relocate(value):
        if isinstance(value, dict):
            return {relocate(key): relocate(item) for key, item in value.items()}
        if isinstance(value, list):
            return [relocate(item) for item in value]
        if isinstance(value, str):
            if value.casefold() in old_ids:
                return target.name
            return pattern.sub(lambda match: target.as_posix() if "/" in match[0] else str(target), value)
        return value

    for filename, values in metadata.items():
        data = relocate(values)
        if filename == "work.mcscfg":
            data.update(UID=target.name, Name=name, UpdateTime=datetime.now().strftime("%m/%d/%Y %H:%M:%S"))
            for key in ("CloudItemsId", "CloudItemVersion", "CloudMd5", "Md5", "GameId"):
                if key in data:
                    data[key] = None
        else:
            path_key = "SaveBackMapPath" if kind == "地图" else "SaveBackAddOnPath"
            data.update(Id=target.name, EditName=name)
            data[path_key] = str(target)
        (staged / filename).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for filename in (".mcs/editorSave.json", ".mcs/settings.json"):
        path = staged / filename
        values = read_json(path)
        data = relocate(values)
        if data != values:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def duplicate_project(project, workspace, existing_names, *, randomize=False):
    workspace = workspace.resolve(strict=True)
    if linked(project.folder):
        raise ValueError("无法复制链接类型的工程目录")
    source = project.folder.resolve(strict=True)
    if source.parent != workspace or not source.is_dir():
        raise ValueError("所选目录不是当前作品库下的工程")
    prefix = f"{project.name}（副本"
    name = prefix + "）"
    number = 2
    while name.casefold() in existing_names:
        name = f"{prefix} {number}）"
        number += 1
    target = workspace / uuid4().hex

    with tempfile.TemporaryDirectory(prefix=".ha-project-copy-", dir=workspace.parent) as staging:
        staged = Path(staging) / "work"
        shutil.copytree(source, staged, ignore=skipped_entries)
        rewrite_copy_metadata(staged, source, target, name, project.kind)
        if randomize:
            from work_library.addon_uuid import regenerate_uuids

            regenerate_uuids(staged)
        os.utime(staged, None)
        result = read_project(staged, project.kind)
        if result is None:
            raise ValueError("副本中没有可读取的工程配置")
        cover = target / result.cover.relative_to(staged) if result.cover is not None else None
        staged.rename(target)
    return Project(target, project.kind, name, result.updated, cover)


def has_git_repository(folder):
    folder = folder.resolve()
    for path in (folder, *folder.parents):
        marker = path / ".git"
        if marker.exists() or linked(marker):
            return True
    for pack, _side in project_pack_roots(folder):
        for directory, children, files in os.walk(pack):
            if any(name.casefold() == ".git" for name in (*children, *files)):
                return True
            children[:] = [name for name in children if not name.startswith(".")
                           and name != "__pycache__" and not linked(Path(directory) / name)]
    return False


def initialize_git(folder):
    folder = folder.resolve(strict=True)
    if has_git_repository(folder):
        return False
    result = subprocess.run(["git", "-C", str(folder), "init"], capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise OSError(detail or "git init 执行失败")
    return True


def startup_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, RUN_NAME)[0])
    except FileNotFoundError:
        return False


def set_startup(enabled):
    if enabled and not getattr(sys, "frozen", False):
        raise ValueError("请在打包后的 EXE 中启用开机自启动")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            command = subprocess.list2cmdline([sys.executable, "--library"])
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


def export_entries(folder, include_editor, *, clean_idea=False, ignore_run=False):
    ignored = {".git", "__pycache__", "AI开发"}
    if ignore_run:
        ignored.add(".run")
    if not include_editor:
        ignored.add(".mcs")
    for base, dirs, files in os.walk(folder):
        path = Path(base)
        dirs[:] = [name for name in dirs if name not in ignored
                   and not (clean_idea and name.casefold() == ".idea")
                   and not (path / name).is_symlink() and not (path / name).is_junction()]
        for name in files:
            entry = path / name
            if entry.is_symlink() or name.endswith(".command-box-file-cleanup.zip"):
                continue
            if not include_editor and path == folder and name in ("studio.json", "work.mcscfg"):
                continue
            yield entry


def standalone_archive_packs(folder):
    names = set()
    for pack in discover_packs(folder):
        if linked(pack.folder) or not pack.folder.resolve().is_relative_to(folder) or linked(pack.folder / "manifest.json"):
            raise ValueError(f"无法打包链接目录或清单：{pack.folder.name}")
        name = pack.folder.name
        suffix = 2
        while name.casefold() in names:
            name = f"{pack.folder.name}_{suffix}"
            suffix += 1
        names.add(name.casefold())
        yield pack, Path(name)


def archive_pack_directories(folder, packs_only):
    if packs_only:
        packs = ((pack.folder, pack.kind, prefix) for pack, prefix in standalone_archive_packs(folder))
    else:
        packs = ((pack, side, pack.relative_to(folder)) for pack, side in project_pack_roots(folder))
    for pack_folder, side, prefix in packs:
        for directory in required_pack_directories(pack_folder, side):
            validate_pack_directory(directory)
            yield prefix / directory.name


def archive_entries(project, folder, include_editor, packs_only, *, clean_idea=None):
    if clean_idea is None:
        clean_idea = packs_only
    if not packs_only:
        for entry in export_entries(folder, include_editor, clean_idea=clean_idea):
            yield entry, entry.relative_to(folder)
        return
    if project.kind != "附加包":
        raise ValueError("仅导出行为包和资源包适用于附加包工程")
    if include_editor:
        raise ValueError("仅导出行为包和资源包不能同时包含工程编辑信息")
    for pack, prefix in standalone_archive_packs(folder):
        for entry in export_entries(pack.folder, False, clean_idea=clean_idea, ignore_run=True):
            yield entry, prefix / entry.relative_to(pack.folder)



def preview_export(project, packs_only=False):
    files = 0
    python_files = 0
    for entry, _ in archive_entries(project, project.folder.resolve(), False, packs_only):
        files += 1
        python_files += entry.suffix.lower() == ".py"
    return {"id": project.folder.name, "files": files, "python_files": python_files}


@contextmanager
def atomic_zip(target, **options):
    partial = target.with_name(target.name + ".partial")
    destination = partial.open("xb")
    try:
        with destination, zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, **options) as archive:
            yield archive
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def export_project(project, target, include_editor, clean_python=False, *, packs_only=False, clean_pyc=False,
                   clean_idea=None, python_cleanup=None):
    folder = project.folder.resolve()
    if target.resolve().is_relative_to(folder):
        raise ValueError("请选择工程目录之外的导出位置")
    cleanup = python_cleanup if python_cleanup is not None else PythonCleanup(comments=clean_python)
    entries = archive_entries(project, folder, include_editor, packs_only, clean_idea=clean_idea)
    sources = {}
    protected = {}
    unparsed = {}
    if cleanup.docstrings:
        # 解析和导出使用同一份源码，跨包调用也包含在扫描范围内。
        entries = tuple(entries)
        sources = {entry.relative_to(folder).as_posix(): entry.read_bytes()
                   for entry, _ in entries if entry.suffix.lower() == ".py"}
        protected, unparsed = analyze_docstring_uses(sources)

    skipped = []
    archive_root = Path('haha') if project.kind == '地图' else None
    with atomic_zip(target) as archive:
        if archive_root is not None:
            archive.mkdir(archive_root.as_posix())
        for directory in archive_pack_directories(folder, packs_only):
            relative = archive_root / directory if archive_root is not None else directory
            archive.mkdir(relative.as_posix())
        for entry, relative in entries:
            if archive_root is not None:
                relative = archive_root / relative
            suffix = entry.suffix.lower()
            if clean_pyc and suffix == ".pyc":
                continue
            if suffix != ".py":
                archive.write(entry, relative)
                continue
            source_path = entry.relative_to(folder).as_posix()
            if source_path in cleanup.excluded or not (cleanup.comments or cleanup.docstrings):
                if source_path in sources:
                    archive.writestr(relative.as_posix(), sources[source_path])
                else:
                    archive.write(entry, relative)
                continue

            data = sources[source_path] if source_path in sources else entry.read_bytes()
            if source_path in unparsed:
                skipped.append((relative.as_posix(), unparsed[source_path]))
                archive.writestr(relative.as_posix(), data)
                continue
            try:
                cleaned = strip_python_source(data, comments=cleanup.comments, docstrings=cleanup.docstrings,
                                              keep_docstrings=protected.get(source_path, ()))
            except (SyntaxError, UnicodeError, LookupError, ParseError, TokenError, zlib.error) as error:
                skipped.append((relative.as_posix(), str(error)))
                cleaned = data
            archive.writestr(relative.as_posix(), cleaned)
    return skipped


def backup_projects(collection, projects, target, report_progress):
    if target.parent.resolve().is_relative_to(collection.resolve()):
        raise ValueError("请选择待备份的地图或附加包目录之外的保存位置")
    folders = [project.folder for project in projects]
    for folder in folders:
        if folder.parent != collection or linked(folder) or not folder.is_dir():
            raise ValueError(f"无法备份工程目录 {folder}")

    def raise_walk_error(error):
        raise error

    with atomic_zip(target, compresslevel=3, strict_timestamps=False) as archive:
        for index, project in enumerate(projects, 1):
            report_progress(f"正在备份 {index} / {len(projects)} · {project.name}")
            for base, dirs, files in os.walk(project.folder, onerror=raise_walk_error):
                directory = Path(base)
                dirs[:] = [name for name in dirs if not linked(directory / name)]
                relative = directory.relative_to(collection.parent)
                archive.write(directory, relative)
                for name in files:
                    entry = directory / name
                    if not linked(entry):
                        compression = zipfile.ZIP_STORED if entry.suffix.lower() in STORED_BACKUP_EXTENSIONS else None
                        archive.write(entry, relative / name, compress_type=compression)


class ProjectCard(widgets.Frame):
    def __init__(self, library):
        super().__init__(library.grid, bg=PAPER, padx=9, pady=7)
        self.backing = texture_frame(self, "background_panel")
        self.library = library
        self.project = None
        self.cover = widgets.Canvas(self, bg=FIELD, highlightthickness=2,
                               highlightbackground="#505050", cursor="hand2")
        self.cover.pack(fill="x")
        self.picture = self.cover.create_image(0, 0, anchor="n")
        self.cover_mask = self.cover.create_rectangle(0, 0, 0, 0, fill=FIELD, outline="", state="hidden")
        self.cover.bind("<Configure>", self.center_cover)
        self.title = widgets.Label(self, bg=PAPER, fg=PAPER_INK, anchor="w",
                              font=("Microsoft YaHei UI", 11, "bold"))
        self.title.pack(fill="x", pady=(3, 0))
        self.detail = widgets.Label(self, bg=PAPER, fg=PAPER_MUTED, anchor="w",
                               font=("Microsoft YaHei UI", 9))
        self.detail.pack(fill="x")
        for widget in (self, self.backing, self.cover, self.title, self.detail):
            widget.bind("<Button-3>", self.open_menu)
            widget.bind("<Double-Button-1>", lambda _: library.open_folder(self.project))
        self.cover.bind("<Button-1>", self.open_menu)

    def open_menu(self, event):
        self.library.menu(event, self.project)

    def center_cover(self, event):
        self.cover.coords(self.picture, event.width // 2, 0)

    def set_cover(self, image):
        self.cover.itemconfigure(self.picture, image=image)
        self.reveal_cover(1.0)

    def reveal_cover(self, progress):
        if progress >= 1.0:
            self.cover.itemconfigure(self.cover_mask, state="hidden")
            return
        width, height = self.cover.winfo_width(), self.cover.winfo_height()
        y = round(height * (1.0 - (1.0 - progress) ** 3))
        self.cover.coords(self.cover_mask, 0, y, width, height)
        self.cover.itemconfigure(self.cover_mask, state="normal")

    def show(self, project, row, column):
        self.project = project
        library = self.library
        width, height = library.cover_size
        self.cover.configure(width=width, height=height)
        if project.cover:
            library.visible_covers.setdefault(project.cover, []).append(self)
        image = library.thumbnails.get(project.cover)
        if image is None:
            if project.kind not in library.placeholders:
                library.placeholders[project.kind] = pil_pixmap(
                    placeholder_cover(library.cover_size, project.kind, skin_for(library.window)), master=library.window)
            image = library.placeholders[project.kind]
        self.set_cover(image)
        name = project.name if len(project.name) <= 16 else project.name[:15] + "…"
        self.title.configure(text=name)
        tag = library.tags.get(str(project.folder))
        self.detail.configure(text=f"{project.updated:%Y-%m-%d %H:%M}  ·  {tag or project.kind}")
        self.grid(row=row, column=column, sticky="nsew", padx=5, pady=5)

class ProjectLibrary:
    def __init__(self, ui, panel, scan=True):
        self.ui = ui
        self.window = ui.window
        self.kind = "全部"
        self.page = 0
        self.page_count = 1
        self.columns = 1
        self.page_size = 1
        self.cover_size = (202, 114)
        self.resize_job = None
        self.card_text_height = sum(font.Font(root=self.window, family="Microsoft YaHei UI",
                                              size=size).metrics("linespace") for size in (11, 9)) + 44
        self.projects = []
        self.location = None
        self.path_display = widgets.StringVar(value="正在查找 MCStudioDownload…")
        self.tags = read_json(STATE)
        self.thumbnails = {}
        self.placeholders = {}
        self.visible_covers = {}
        self.cover_reveals = {}
        self.cover_reveal_job = None
        self.cards = []
        self.scan_results = Queue()
        self.cover_requests = Queue()
        self.cover_results = Queue()
        self.scanning = False
        self.page_version = 0
        self.exporting = False
        self.pending_project = None
        self.project_results = Queue()
        self.import_window = None
        self.active_dialog = None
        self.game_test_dialog = None
        self.export_results = Queue()
        self.query = widgets.StringVar()
        self.tag_filter = widgets.StringVar(value="所有标签")
        self.sort_order = widgets.StringVar(value="修改时间 ↓")
        self.autostart = widgets.BooleanVar(value=startup_enabled())
        self.status = widgets.StringVar()
        self.header = widgets.Frame(panel, bg=BG, padx=22, pady=14)
        self.header.pack(fill="x")
        self.label(self.header, "本地作品库", 22, BG, bold=True).pack(anchor="w")
        widgets.Frame(self.header, bg=RIM, height=2).pack(fill="x", pady=(7, 0))
        bar = widgets.Frame(self.header, bg=BG)
        bar.pack(fill="x", pady=(12, 0))
        categories = widgets.Frame(bar, bg=BG)
        categories.pack(side="left")
        self.kind_buttons = {}
        for column, (kind, icon) in enumerate((("全部", "desktop_library_grid"), ("地图", "world_glyph_color_2x"),
                                               ("附加包", "icon_crafting"))):
            button = menu_button(categories, kind, lambda value=kind: self.select_kind(value), icon=icon,
                                 style="CategorySelected.TButton" if kind == self.kind else "Category.TButton")
            categories.columnconfigure(column, weight=1, uniform="filters")
            button.grid(row=0, column=column, sticky="ew", padx=(0, 6))
            self.kind_buttons[kind] = button
        self.button(bar, "刷新", self.refresh).pack(side="left", padx=(0, 7))
        self.button(bar, "新建作品…", self.open_create_project).pack(side="left", padx=(0, 7))
        self.button(bar, "本地导入…", self.open_import_project).pack(side="left", padx=(0, 7))
        self.external_test_button = self.button(bar, "测试本地地图…", self.open_test_map_menu)
        self.external_test_button.pack(side="left", padx=(0, 7))
        self.button(bar, "备份作品…", self.open_backup).pack(side="left", padx=(0, 7))
        toggle(bar, "开机自启动", self.autostart, command=self.toggle_startup).pack(side="right")
        directory = widgets.Frame(self.header, bg=BG)
        directory.pack(fill="x", pady=(8, 0))
        self.choose_button = self.button(directory, "选择下载目录…", self.choose_download)
        self.choose_button.pack(side="left", padx=(0, 8))
        self.account_picker = dropdown(directory, width=26)
        self.account_picker.bind("<<ComboboxSelected>>", self.choose_account)
        widgets.Label(directory, textvariable=self.path_display, bg=BG, fg=MUTED, anchor="w").pack(side="left", fill="x", expand=True)
        filters = widgets.Frame(self.header, bg=BG)
        filters.pack(fill="x", pady=(12, 0))
        search = SearchField(filters, "搜索作品", textvariable=self.query, search=True)
        search.pack(side="left", fill="x", expand=True)
        icon_tooltip(search.entry, "按作品名称或 ID 搜索")
        self.tag_picker = dropdown(filters, textvariable=self.tag_filter, width=14)
        self.tag_picker.pack(side="right", padx=(10, 0))
        self.tag_picker.bind("<<ComboboxSelected>>", self.reset_page)
        sorter = dropdown(filters, textvariable=self.sort_order, width=14,
                             values=("修改时间 ↓", "修改时间 ↑", "名称 ↑", "名称 ↓"))
        sorter.pack(side="right", padx=(10, 0))
        sorter.bind("<<ComboboxSelected>>", self.reset_page)
        self.query.trace_add("write", self.reset_page)
        footer = widgets.Frame(panel, bg=BG, padx=22, pady=12)
        footer.pack(side="bottom", fill="x")
        self.navigation = PageNavigation(footer, self.step)
        self.navigation.pack(side="right")
        widgets.Label(footer, textvariable=self.status, bg=BG, fg=MUTED).pack(side="left")
        self.loading_bar = progress(footer, mode="indeterminate", length=95,
                                           style="Library.Horizontal.TProgressbar")
        self.library_body = widgets.Frame(panel, bg=BG)
        self.library_body.pack(fill="both", expand=True)
        self.retained_panel = widgets.Frame(self.library_body, bg=CARD, width=218, padx=7, pady=8)
        self.retained_panel.pack_propagate(False)
        self.retained_panel.pack(side="right", fill="y", padx=(0, 12))
        retained_header = widgets.Frame(self.retained_panel, bg=CARD)
        retained_header.pack(fill="x", pady=(0, 6))
        self.retained_title = self.label(retained_header, "测试存档记录", 11, CARD, bold=True)
        arrow = skin_for(retained_header).source("dropdown_chevron")[0]
        chevron = Image.new("RGBA", arrow.size, INK)
        chevron.putalpha(arrow.getchannel("A"))
        self.retained_arrows = {
            True: pil_pixmap(chevron.transpose(Image.Transpose.ROTATE_90)),
            False: pil_pixmap(chevron.transpose(Image.Transpose.ROTATE_270)),
        }
        self.retained_toggle = menu_button(retained_header, "", self.toggle_retained_list,
                                           style="InspectorTool.TButton", width=1,
                                           image=self.retained_arrows[True])
        self.retained_toggle.pack(side="right")
        clear_tool = menu_button(retained_header, "", self.clear_retained_tests, style="InspectorTool.TButton",
                                 width=1, image=pixel_icon(retained_header, "icon_trash", 16))
        clear_tool.pack(side="right", padx=(0, 2))
        for tool, name in ((self.retained_toggle, "收起测试存档"), (clear_tool, "清理全部测试存档")):
            tool.setFixedSize(26, 27)
            tool.setToolTip(name)
            tool.setAccessibleName(name)
        self.retained_title.pack(side="left")
        self.retained_list = ScrollPanel(self.retained_panel, bg=CARD)
        self.retained_list.pack(fill="both", expand=True)
        self.retained_empty = widgets.Label(self.retained_list.body, text="暂无保留的测试存档", bg=CARD, fg=MUTED)
        self.retained_empty.pack(pady=12)
        self.retained_expanded = True
        self.retained_items = ()
        self.retained_results = Queue()
        self.retained_scanning = False
        self.grid = widgets.Frame(self.library_body, bg=BG, padx=16)
        self.grid.pack(side="left", fill="both", expand=True)
        self.grid.bind("<Configure>", self.schedule_resize)
        self.empty_label = self.label(self.grid, "", 13, BG)
        threading.Thread(target=self.load_covers, daemon=True).start()
        self.window.after(80, self.show_covers)
        if scan:
            self.refresh()
            self.window.after(150, self.poll_retained_tests)
        self.draw()

    @staticmethod
    def label(parent, value, size, color, bold=False, **options):
        return widgets.Label(parent, text=value, bg=color, fg=INK,
                        font=("Microsoft YaHei UI", size, "bold" if bold else "normal"), **options)

    @staticmethod
    def button(parent, value, callback):
        return menu_button(parent, value, callback)

    def toggle_startup(self):
        try:
            set_startup(self.autostart.get())
        except (OSError, ValueError) as error:
            self.autostart.set(startup_enabled())
            messagebox.showerror("开机自启动", str(error), parent=self.window)

    def refresh(self, requested=None):
        if self.scanning or self.pending_project is not None:
            return
        self.scanning = True
        self.choose_button.config(state="disabled")
        self.account_picker.configure(state="disabled")
        self.status.set("正在扫描本地作品…")
        self.loading_bar.pack(side="left", padx=(10, 0))
        self.loading_bar.start(18)
        threading.Thread(target=self.scan, args=(requested or self.location,), daemon=True).start()
        self.window.after(25, self.finish_scan)

    def scan(self, location):
        try:
            if location is None:
                location = locate_download()
            else:
                current = resolve_download(location.download)
                if current and location.cpp in current.accounts:
                    current = DownloadLocation(current.download, location.cpp, current.accounts)
                location = current
            projects = scan_projects(location.cpp) if location else []
        except OSError as error:
            self.scan_results.put((location, None, str(error)))
        else:
            self.scan_results.put((location, projects, None))

    def finish_scan(self):
        try:
            location, projects, error = self.scan_results.get_nowait()
        except Empty:
            self.window.after(25, self.finish_scan)
            return
        self.scanning = False
        self.loading_bar.stop()
        self.loading_bar.pack_forget()
        self.choose_button.config(state="normal")
        if error:
            self.show_accounts()
            self.status.set("扫描失败")
            messagebox.showerror("扫描作品", error, parent=self.window)
            return
        self.location = location
        self.show_accounts()
        self.projects = projects
        self.thumbnails.clear()
        self.refresh_tags()
        self.reset_page()

    def show_accounts(self):
        location = self.location
        accounts = location.accounts if location else ()
        if len(accounts) > 1:
            self.account_picker.configure(values=tuple(cpp.parent.name for cpp in accounts), state="readonly")
            self.account_picker.set(location.cpp.parent.name)
            self.account_picker.pack(side="right", padx=(8, 0))
            self.path_display.set(str(location.download))
        else:
            self.account_picker.pack_forget()
            self.path_display.set(f"{location.download}  ·  {location.cpp.parent.name}" if location else
                                  "未找到下载目录，请手动选择")

    def choose_account(self, _event=None):
        if not self.location:
            return
        if self.scanning or self.pending_project is not None or self.exporting or self.ui.busy:
            self.account_picker.set(self.location.cpp.parent.name)
            return
        picked = self.location.select(self.account_picker.get())
        if picked.cpp != self.location.cpp:
            self.refresh(picked)

    def choose_download(self):
        selected = filedialog.askdirectory(parent=self.window, title="选择 MCStudioDownload 下载目录",
                                           initialdir=self.location.download if self.location else DEFAULT_DOWNLOAD.parent)
        if not selected:
            return
        try:
            location = resolve_download(Path(selected))
            if location is None:
                raise ValueError("所选目录下没有找到包含 Cpp 的本地作品账号")
            LOCATION.parent.mkdir(parents=True, exist_ok=True)
            temporary = LOCATION.with_suffix(".tmp")
            temporary.write_text(json.dumps({"download": str(location.download)}, ensure_ascii=False), encoding="utf-8")
            temporary.replace(LOCATION)
        except (OSError, ValueError) as error:
            messagebox.showerror("选择下载目录", str(error), parent=self.window)
            return
        self.refresh(location)

    def load_covers(self):
        while True:
            version, size, paths = self.cover_requests.get()
            for path in paths:
                if version != self.page_version:
                    break
                try:
                    with Image.open(path) as source:
                        source.draft("RGB", size)
                        image = ImageOps.fit(source.convert("RGB"), size, method=Image.Resampling.LANCZOS)
                except (OSError, ValueError, Image.DecompressionBombError):
                    image = None
                self.cover_results.put((version, path, image))

    def show_covers(self):
        for _ in range(8):
            try:
                version, path, image = self.cover_results.get_nowait()
            except Empty:
                break
            if version != self.page_version:
                continue
            thumbnail = pil_pixmap(image, master=self.window) if image is not None else None
            self.thumbnails[path] = thumbnail
            if thumbnail:
                for card in self.visible_covers.get(path, ()):
                    card.set_cover(thumbnail)
                    if card.cover.winfo_ismapped():
                        self.cover_reveals[card] = monotonic()
                        card.reveal_cover(0.0)
        if self.cover_reveals and self.cover_reveal_job is None:
            self.cover_reveal_job = self.window.after(16, self.animate_covers)
        self.window.after(80, self.show_covers)

    def animate_covers(self):
        self.cover_reveal_job = None
        now = monotonic()
        visible = self.grid.winfo_ismapped()
        for card, start in tuple(self.cover_reveals.items()):
            progress = (now - start) / 0.17 if visible else 1.0
            card.reveal_cover(progress)
            if progress >= 1.0:
                self.cover_reveals.pop(card)
        if self.cover_reveals:
            self.cover_reveal_job = self.window.after(16, self.animate_covers)

    def clear_cover_reveals(self):
        if self.cover_reveal_job is not None:
            self.window.after_cancel(self.cover_reveal_job)
            self.cover_reveal_job = None
        for card in self.cover_reveals:
            card.reveal_cover(1.0)
        self.cover_reveals.clear()

    def refresh_tags(self):
        tags = sorted({tag for tag in self.tags.values() if isinstance(tag, str) and tag})
        options = ["所有标签", "未分类", *tags]
        self.tag_picker["values"] = options
        if self.tag_filter.get() not in options:
            self.tag_filter.set("所有标签")

    def select_kind(self, kind):
        if self.kind != kind:
            self.kind_buttons[self.kind].configure(style="Category.TButton")
            self.kind = kind
            self.kind_buttons[kind].configure(style="CategorySelected.TButton")
        self.reset_page()

    def reset_page(self, *_):
        self.page = 0
        self.draw()

    def step(self, delta):
        page = self.page + delta
        if 0 <= page < self.page_count:
            self.page = page
            self.draw()

    def schedule_resize(self, _event):
        if self.resize_job is not None:
            self.window.after_cancel(self.resize_job)
        self.resize_job = self.window.after(120, self.resize_grid)

    def resize_grid(self):
        self.resize_job = None
        width, height = self.grid.winfo_width() - 32, self.grid.winfo_height()
        if width <= 0 or height <= 1:
            return
        columns, rows, size = grid_geometry(width, height, self.card_text_height)
        count = columns * rows
        if (columns, count, size) == (self.columns, self.page_size, self.cover_size):
            return
        if size != self.cover_size:
            self.thumbnails.clear()
            self.placeholders.clear()
        for column in range(columns, self.columns):
            self.grid.columnconfigure(column, weight=0, uniform="")
        self.page = self.page * self.page_size // count
        self.columns, self.page_size, self.cover_size = columns, count, size
        self.draw()

    def draw(self):
        self.page_version += 1
        self.empty_label.grid_remove()
        self.clear_cover_reveals()
        self.visible_covers.clear()
        query = self.query.get().strip().casefold()
        tag = self.tag_filter.get()
        matches = [p for p in self.projects if (self.kind == "全部" or self.kind == p.kind)
                   and (query in p.name.casefold() or query in p.folder.name.casefold())
                   and (tag == "所有标签" or tag == self.tags.get(str(p.folder), "未分类"))]
        order = self.sort_order.get()
        if order.startswith("名称"):
            sort_key = lambda project: (project.name.casefold(), project.folder.name)
        else:
            sort_key = lambda project: (project.updated, project.folder.name)
        matches.sort(key=sort_key, reverse=order.endswith("↓"))
        pages = max(1, (len(matches) + self.page_size - 1) // self.page_size)
        self.page_count = pages
        self.page = max(0, min(self.page, pages - 1))
        self.navigation.set_available(self.page > 0, self.page + 1 < pages)
        if self.pending_project is None and not self.exporting:
            self.status.set("正在扫描本地作品…" if self.scanning else
                            f"{self.kind} · {len(matches)} 个作品 · 第 {self.page + 1} / {pages} 页")
        page = matches[self.page * self.page_size : (self.page + 1) * self.page_size]
        for card in self.cards[len(page):]:
            card.grid_remove()
            card.project = None
        if not page:
            message = "正在加载作品…" if self.scanning else "没有符合条件的本地作品"
            if not self.location and not self.scanning:
                message = "请选择 MCStudioDownload 下载目录"
            self.empty_label.configure(text=message)
            self.empty_label.grid(row=0, column=0, columnspan=self.columns, pady=25)
            return
        for column in range(self.columns):
            self.grid.columnconfigure(column, weight=1, uniform="cards")
        while len(self.cards) < len(page):
            self.cards.append(ProjectCard(self))
        for index, project in enumerate(page):
            self.cards[index].show(project, *divmod(index, self.columns))
        self.cover_requests.put((self.page_version, self.cover_size,
                                 [p for p in self.visible_covers if p not in self.thumbnails]))

    def menu(self, event, project):
        if project is None or project is self.pending_project:
            return
        menu = PixelMenu(self.window)
        menu.add_command(label="编辑模组…", command=lambda: self.open_mod_editor(project))
        menu.add_command(label="启动游戏测试…", command=lambda: self.open_game_test(project))
        try:
            pack_layout = complete_pack_directories(project.folder, preview=True)
        except (OSError, ValueError):
            pack_layout = None
        if pack_layout and (pack_layout["missing"] or pack_layout["errors"]):
            menu.add_command(label="补全模组必需文件夹", command=lambda: self.complete_pack_layout(project))
        try:
            missing = complete_python_packages(project.folder, preview=True)["missing"]
        except (OSError, ValueError):
            missing = ()
        if missing:
            menu.add_command(label="补全 Python 包 __init__.py", command=lambda: self.complete_packages(project))
        menu.add_separator()
        if project.kind == "地图":
            menu.add_command(label="配置…", command=lambda: self.open_map_configuration(project))
            menu.add_command(label="配置地图模组…", command=lambda: self.open_import(project))
            menu.add_separator()
        if project.kind == "附加包":
            menu.add_command(label="配置…", command=lambda: self.open_addon_configuration(project))
            if not has_git_repository(project.folder):
                menu.add_command(label="初始化 Git…", command=lambda: self.init_git(project))
            menu.add_separator()
        for label, operation in (("查看项目信息", self.details), ("打开目录", self.open_folder),
                                 ("复制目录路径", self.copy_path), ("编辑标签", self.edit_tag),
                                 ("导出 ZIP…", self.open_export)):
            menu.add_command(label=label, command=lambda action=operation: action(project))
        menu.add_separator()
        file_state = "normal" if self.pending_project is None else "disabled"
        menu.add_command(label="复制作品", command=lambda: self.copy_project(project), state=file_state)
        menu.add_command(label="删除…", command=lambda: self.delete_project(project), state=file_state)
        menu.popup(event.x_root, event.y_root)

    def focus_active_dialog(self):
        if self.active_dialog is not None and self.active_dialog.winfo_exists():
            self.active_dialog.focus_dialog()
            return True
        return False

    def open_mod_editor(self, project):
        if not self.focus_active_dialog():
            self.ui.open_mod_editor(project)

    def open_create_project(self):
        if self.focus_active_dialog() or not self.can_start_project_task("新建作品"):
            return
        from work_library.creation_dialog import CreationDialog
        self.active_dialog = CreationDialog(self)

    def create_work(self, kind, name, options, edit):
        from work_library.project_creation import create_project

        cpp = self.location.cpp
        self.start_new_work("新建作品", kind, name, lambda: create_project(cpp, kind, name, **options), edit)

    def open_import_project(self):
        if self.focus_active_dialog() or not self.can_start_project_task("本地导入"):
            return
        from work_library.creation_dialog import ImportProjectDialog
        self.active_dialog = ImportProjectDialog(self)

    def import_work(self, kind, source, name):
        from work_library.project_import import import_project

        cpp = self.location.cpp
        self.start_new_work("本地导入", kind, name or source.stem, lambda: import_project(cpp, source, kind, name), False)

    def start_new_work(self, title, kind, name, operation, edit):
        from work_library.project_creation import PROJECT_KINDS

        placeholder = Project(self.location.cpp, PROJECT_KINDS[kind][1], name, datetime.now().astimezone(), None)

        def create():
            result = operation()
            return read_project(Path(result["path"]), result["kind"])

        def complete(_project, created):
            self.projects.append(created)
            self.select_kind(created.kind)
            self.status.set(f"{title}完成 · {created.name}")
            if edit:
                self.open_mod_editor(created)

        self.start_project_task(placeholder, title, f"正在处理「{name}」…", create, complete)

    def mark_project_editing(self, project):
        update_project_timestamp(project)

    def open_test_map_menu(self):
        if self.focus_active_dialog() or not self.can_start_project_task("测试本地地图", require_library=False):
            return
        button = self.external_test_button
        menu = PixelMenu(button)
        menu.add_command("选择 ZIP 地图…", lambda: self.choose_test_map(archive=True))
        menu.add_command("选择地图文件夹…", lambda: self.choose_test_map(archive=False))
        menu.popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

    def choose_test_map(self, *, archive):
        if archive:
            path = filedialog.askopenfilename(parent=self.window, title="选择地图压缩包",
                                              filetypes=(("基岩版地图", "*.zip *.mcworld"), ("所有文件", "*.*")))
        else:
            path = filedialog.askdirectory(parent=self.window, title="选择地图文件夹", mustexist=True)
        if not path or not self.can_start_project_task("测试本地地图", require_library=False):
            return
        source = Path(path)
        selection = Project(source, "地图", source.name, datetime.now().astimezone(), None)
        self.start_project_task(selection, "测试本地地图", f"正在检查「{source.name}」…",
                                preview_test_map, self.finish_external_test_map, source)

    def finish_external_test_map(self, _selection, project):
        self.status.set(f"地图检查通过 · {project.name}")
        if self.focus_active_dialog():
            project.close()
            return
        self.open_game_test(project)

    def open_game_test(self, project):
        if self.focus_active_dialog():
            return
        download = self.location.download if self.location else None
        try:
            versions = find_game_versions(download)
        except OSError:
            versions = ()
        addons = [item for item in self.projects if item.kind == "附加包"]
        self.game_test_dialog = GameTestDialog(self.window, project, next(iter(versions), None), addons,
                                               self.ui.show_game_log, game_versions=versions)
        self.active_dialog = self.game_test_dialog.window

    def poll_retained_tests(self):
        if self.library_body.isVisible():
            self.refresh_retained_tests()
        self.window.after(5000, self.poll_retained_tests)

    def refresh_retained_tests(self):
        if self.retained_scanning:
            return
        self.retained_scanning = True
        threading.Thread(target=self.scan_retained_tests, args=(self.retained_items,), daemon=True).start()
        self.window.after(70, self.finish_retained_scan)

    def scan_retained_tests(self, previous):
        records = retained_tests()
        images = {}
        if records != previous:
            for record in records:
                for name in ("world_icon.jpeg", "world_icon.png", "pack_icon.png"):
                    path = record.folder / name
                    if linked(path) or not path.is_file():
                        continue
                    try:
                        with Image.open(path) as source:
                            source.draft("RGB", (30, 30))
                            images[record.folder] = ImageOps.fit(source.convert("RGB"), (30, 30))
                    except (OSError, ValueError, Image.DecompressionBombError):
                        continue
                    break
        self.retained_results.put((records, images))

    def toggle_retained_list(self):
        self.retained_expanded = not self.retained_expanded
        label = "收起测试存档" if self.retained_expanded else "展开测试存档"
        self.retained_toggle.configure(image=self.retained_arrows[self.retained_expanded])
        self.retained_toggle.setToolTip(label)
        self.retained_toggle.setAccessibleName(label)
        if self.retained_expanded:
            self.retained_panel.configure(width=218)
            self.retained_title.pack(side="left")
            self.retained_list.pack(fill="both", expand=True)
        else:
            self.retained_list.pack_forget()
            self.retained_title.pack_forget()
            self.retained_panel.configure(width=70)

    def finish_retained_scan(self):
        try:
            records, images = self.retained_results.get_nowait()
        except Empty:
            self.window.after(70, self.finish_retained_scan)
            return
        self.retained_scanning = False
        if records == self.retained_items:
            return
        self.retained_items = records
        for child in self.retained_list.body.winfo_children():
            if child is not self.retained_empty:
                child.destroy()
        if not records:
            self.retained_empty.pack(pady=12)
            return
        self.retained_empty.pack_forget()
        for record in records:
            card = widgets.Frame(self.retained_list.body, bg=BG)
            card.pack(fill="x", pady=(0, 6))
            row = QHBoxLayout(card)
            row.setContentsMargins(5, 5, 5, 5)
            row.setSpacing(4)
            thumbnail = images.get(record.folder)
            icon = (pil_pixmap(thumbnail, master=self.window) if thumbnail is not None
                    else pixel_icon(card, "world_glyph_color_2x", 28))
            image = widgets.Label(card, image=icon, bg=BG)
            row.addWidget(image)
            details = widgets.Frame(card, bg=BG)
            details.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            row.addWidget(details, 1)
            title = self.label(details, "", 9, BG, anchor="w", width=1)
            title.configure(text=title.fontMetrics().elidedText(record.name, Qt.TextElideMode.ElideRight, 88))
            title.pack(fill="x")
            when = datetime.fromtimestamp(record.updated).strftime("%m-%d %H:%M")
            seen = widgets.Label(details, text=when, bg=BG, fg=MUTED, anchor="w", width=1)
            seen.pack(fill="x")
            for target in (image, title, seen):
                target.bind("<Button-1>", lambda _, record=record: self.resume_retained_test(record))
            icon_tooltip(title, record.name)
            menu = menu_button(card, "⋯", lambda: None, style="Icon.TButton")
            menu.setFixedSize(27, 28)
            menu.configure(command=lambda record=record, menu=menu: self.retained_menu(record, menu))
            play = menu_button(card, "▶", lambda record=record: self.resume_retained_test(record),
                               style="Icon.TButton")
            play.setFixedSize(27, 28)
            row.addWidget(play)
            row.addWidget(menu)
            for child in (image, details, play, menu):
                child.show()
            icon_tooltip(play, "重新进入测试存档")
            icon_tooltip(menu, "测试存档菜单")
            self.retained_list.bind_wheel(card)

    def retained_menu(self, record, owner):
        menu = PixelMenu(owner)
        menu.add_command("重新进入", lambda: self.resume_retained_test(record))
        menu.add_command("转为地图作品…", lambda: self.convert_retained_test(record))
        menu.add_separator()
        menu.add_command("删除…", lambda: self.delete_retained(record))
        menu.popup(owner.winfo_rootx(), owner.winfo_rooty() + owner.winfo_height())

    def delete_retained(self, record):
        title = "删除测试存档"
        if self.focus_active_dialog() or not self.can_start_project_task(title, require_library=False):
            return
        if messagebox.askyesno(title, f"永久删除测试存档「{record.name}」？", parent=self.window, default="no"):
            self.start_project_task(record, title, f"正在删除「{record.name}」…",
                                    delete_retained_test, self.finish_retained_cleanup, record)

    def clear_retained_tests(self):
        title = "清理全部测试存档"
        if self.focus_active_dialog() or not self.can_start_project_task(title, require_library=False):
            return
        if messagebox.askyesno(title, "永久删除菜单创建的临时测试存档和已保留的测试存档？",
                               parent=self.window, default="no"):
            self.start_project_task(title, title, "正在清理测试存档…",
                                    clear_test_worlds, self.finish_retained_cleanup)

    def finish_retained_cleanup(self, project, result):
        self.refresh_retained_tests()
        if result is None:
            self.status.set(f"已删除测试存档「{project.name}」")
            return
        removed, errors = result
        status = f"已清理 {removed} 个测试存档"
        if errors:
            status += f"，{len(errors)} 处未能清理"
            details = "\n".join(f"{path} · {error}" for path, error in list(errors.items())[:8])
            messagebox.showwarning("清理全部测试存档", f"{status}\n\n{details}", parent=self.window)
        self.status.set(status)

    def resume_retained_test(self, record):
        if self.focus_active_dialog() or not self.can_start_project_task("重新进入测试", require_library=False):
            return
        download = self.location.download if self.location else None
        self.start_project_task(record, "重新进入测试", f"正在打开「{record.name}」…",
                                resume_test, lambda _, session: self.ui.show_game_log(session), record, download)

    def convert_retained_test(self, record):
        if self.focus_active_dialog() or not self.can_start_project_task("转为地图作品"):
            return
        name = ask_text("转为地图作品", "地图作品名称", parent=self.window, initialvalue=record.name)
        if name:
            cpp = self.location.cpp
            self.start_new_work("转为地图作品", "map", name, lambda: convert_test(cpp, record, name), False)

    def open_import(self, project):
        if self.focus_active_dialog():
            return
        def refresh_packs():
            self.draw()

        self.import_window = ImportWindow(self.window, project, [p for p in self.projects if p.kind == "附加包"],
                                          on_changed=refresh_packs)
        self.active_dialog = self.import_window.window

    def delete_project(self, project):
        title = "删除本地工程"
        if not self.can_start_project_task(title):
            return
        if not messagebox.askyesno(title,
                                   f"将「{project.name}」移到 Windows 回收站？\n\n{project.folder}",
                                   parent=self.window, default="no"):
            return
        self.start_project_task(project, title, f"正在将「{project.name}」移到回收站…",
                                recycle_project, self.finish_delete, project.folder, self.collection_for(project))

    def copy_project(self, project):
        title = "复制作品"
        if not self.can_start_project_task(title):
            return
        names = {item.name.casefold() for item in self.projects if item.kind == project.kind}
        self.start_project_task(project, title, f"正在复制「{project.name}」…",
                                duplicate_project, self.finish_copy, project, self.collection_for(project), names)

    def complete_packages(self, project):
        title = "补全 Python 包 __init__.py"
        if self.can_start_project_task(title):
            self.start_project_task(project, title, f"正在检查「{project.name}」的 Python 软件包…",
                                    complete_python_packages, self.finish_complete_packages, project.folder)

    def finish_complete_packages(self, project, result):
        created = len(result["created"])
        errors = result["errors"]
        if errors:
            status = f"已补全 {created} 个 __init__.py，另有 {len(errors)} 处未能处理"
            details = "\n".join(f"{path} · {error}" for path, error in list(errors.items())[:8])
            messagebox.showwarning("补全 Python 包 __init__.py", f"{status}\n\n{details}", parent=self.window)
        elif created:
            status = f"已补全 {created} 个 __init__.py"
        else:
            status = "没有需要补全的 __init__.py"
        self.status.set(f"「{project.name}」 · {status}")

    def complete_pack_layout(self, project):
        title = "补全模组必需文件夹"
        if self.can_start_project_task(title):
            self.start_project_task(project, title, f"正在检查「{project.name}」的模组目录…",
                                    complete_pack_directories, self.finish_pack_layout, project.folder)

    def finish_pack_layout(self, project, result):
        created = result["created"]
        errors = result["errors"]
        status = f"已补全 {len(created)} 个文件夹" if created else "模组必需文件夹已齐全"
        if errors:
            status = f"已补全 {len(created)} 个文件夹，另有 {len(errors)} 处未能处理"
            details = "\n".join(f"{path} · {error}" for path, error in list(errors.items())[:8])
            messagebox.showwarning("补全模组必需文件夹", f"{status}\n\n{details}", parent=self.window)
        self.status.set(f"「{project.name}」 · {status}")

    def collection_for(self, project):
        return self.location.cpp / ("Map" if project.kind == "地图" else "AddOn")

    def can_start_project_task(self, title, *, require_library=True):
        if ((require_library and not self.location) or self.scanning or self.ui.busy
                or self.exporting or self.pending_project is not None):
            messagebox.showinfo(title, "请等待当前文件操作结束", parent=self.window)
            return False
        return True

    def start_project_task(self, project, title, status, operation, complete, *args):
        if not self.ui.mcp_launch_lock.acquire(blocking=False):
            messagebox.showinfo(title, "请等待测试存档准备完成", parent=self.window)
            return
        try:
            self.pending_project = project
        finally:
            self.ui.mcp_launch_lock.release()
        self.status.set(status)
        self.choose_button.configure(state="disabled")
        self.loading_bar.pack(side="left", padx=(10, 0))
        self.loading_bar.start(18)
        threading.Thread(target=self.run_project_task, args=(operation, args)).start()
        self.window.after(100, self.finish_project_task, title, complete)

    def run_project_task(self, operation, args):
        try:
            result = operation(*args)
        except Exception as error:
            self.project_results.put((str(error) or type(error).__name__, None))
        else:
            self.project_results.put((None, result))

    def finish_project_task(self, title, complete):
        try:
            error, result = self.project_results.get_nowait()
        except Empty:
            self.window.after(100, self.finish_project_task, title, complete)
            return
        project, self.pending_project = self.pending_project, None
        self.loading_bar.stop()
        self.loading_bar.pack_forget()
        self.choose_button.configure(state="normal")
        if error:
            self.draw()
            name = getattr(project, "name", "")
            self.status.set(f"{title}失败 · {name}" if name else f"{title}失败")
            messagebox.showerror(title, error, parent=self.window)
            return
        complete(project, result)

    def finish_delete(self, project, _result):
        self.projects = [item for item in self.projects if item.folder != project.folder]
        self.draw()
        self.status.set(f"已将「{project.name}」移到回收站")

    def finish_copy(self, _project, duplicate):
        self.projects.append(duplicate)
        self.draw()
        self.status.set(f"已复制为「{duplicate.name}」")

    def init_git(self, project):
        if not messagebox.askyesno("初始化 Git", f"在「{project.name}」目录初始化本地 Git 仓库？\n\n{project.folder}",
                                   parent=self.window):
            return
        try:
            created = initialize_git(project.folder)
        except FileNotFoundError:
            messagebox.showerror("初始化 Git", "找不到 Git 或工程目录，请检查 Git 是否已安装", parent=self.window)
        except OSError as error:
            messagebox.showerror("初始化 Git", str(error), parent=self.window)
        else:
            messagebox.showinfo("初始化 Git", "已创建本地 Git 仓库" if created else "工程或其中的模组包已有 Git 仓库",
                                parent=self.window)

    def open_map_configuration(self, project):
        title = "地图配置"
        if self.focus_active_dialog() or not self.can_start_project_task(title):
            return
        from game_testing.bedrock_level import GAME_RULES, MAP_FIELDS, seed_number
        from game_testing.options import WORLD_CHOICES

        try:
            original = get_map_settings(project.folder)
        except (OSError, ValueError) as error:
            messagebox.showerror(title, str(error), parent=self.window)
            return
        from bedrock_ui import qt_core

        dialog = CenteredDialog(self.window, title)
        dialog.frame_texture.hide()
        dialog.configure(padx=1, pady=1, highlightthickness=1, highlightbackground=RIM)
        owner_size = self.window.size()
        dialog.geometry(f"{min(600, owner_size.width())}x{min(680, max(360, owner_size.height() - 70))}")
        footer = widgets.Frame(dialog, bg=BG, padx=14, pady=9)
        footer.pack(side="bottom", fill="x")
        panel = ScrollPanel(dialog, bg=BG)
        panel.pack(fill="both", expand=True, padx=14, pady=(12, 0))

        def heading(label):
            self.label(panel.body, label, 11, CARD, bold=True, padx=8, pady=6, anchor="w").pack(fill="x")

        def row(label):
            line = widgets.Frame(panel.body, bg=BG)
            line.pack(fill="x", padx=(8, 10), pady=(4, 5))
            self.label(line, label, 10, BG, anchor="w", width=18).pack(side="left")
            return line

        def field(label, value, options=None):
            line = row(label)
            if options is None:
                control = themed.Entry(line)
                control.insert(0, "" if value is None else str(value))
                read = control.get
            else:
                choices = dict(options)
                if value not in choices.values():
                    choices["沿用当前值" if value is None else str(value)] = value
                control = dropdown(line, values=tuple(choices))
                control.set(next(text for text, code in choices.items() if code == value))
                control.bind("<<ComboboxSelected>>", lambda _: qt_core.click_sound and qt_core.click_sound())
                read = lambda: choices[control.get()]
            control.pack(side="left", fill="x", expand=True)
            return read

        heading("世界设置")
        name = field("作品名称", project.name)
        choices = {key: WORLD_CHOICES[key][1] for key in ("game_type", "difficulty")}
        choices["generator"] = {"旧版有限": 0, **WORLD_CHOICES["world_type"][1]}
        world = {key: field(label, original[key], choices.get(key))
                 for key, (_, _, label) in MAP_FIELDS.items()}
        heading("游戏规则")
        rules = {}
        for key, (_, label, kind) in GAME_RULES.items():
            previous = original["rules"].get(key)
            if kind != 1:
                rules[key] = field(label, previous)
                continue
            line = row(label)
            state = widgets.BooleanVar(value=bool(previous))
            control = toggle(line, "沿用存档默认值" if previous is None else "", state)
            control.pack(side="right")
            touched = set()

            def changed(control=control, touched=touched):
                touched.add(True)
                control.configure(text="")

            control.configure(command=changed)
            rules[key] = lambda state=state, previous=previous, touched=touched: (
                state.get() if touched or previous is not None else None)
        panel.bind_wheel(panel.body)

        def values(inputs, initial):
            edits = {}
            for key, read in inputs.items():
                value = read()
                if isinstance(value, str):
                    value = value.strip()
                    if not value:
                        continue
                    value = seed_number(value) if key == "seed" else int(value)
                if value is not None and value != initial.get(key):
                    edits[key] = value
            return edits

        def accept():
            try:
                settings = values(world, original)
                updated_rules = values(rules, original["rules"])
                edited_name = name().strip()
                if not 1 <= len(edited_name) <= 80 or any(ord(char) < 32 for char in edited_name):
                    raise ValueError("作品名称应为 1 到 80 个字符，且不能包含控制字符")
            except ValueError as error:
                messagebox.showerror(title, str(error), parent=dialog)
                return
            rename = edited_name if edited_name != project.name else None
            if not (settings or updated_rules or rename):
                dialog.dismiss()
                return

            def save():
                return set_map_settings(project.folder, settings=settings, rules=updated_rules, name=rename)

            def complete(updated, result):
                updated.name = rename or updated.name
                self.draw()
                backup = result["backup"]
                detail = f" · 已备份至 {Path(backup).name}" if backup else ""
                self.status.set(f"已保存「{updated.name}」的地图配置{detail}")

            dialog.dismiss(lambda: self.start_project_task(
                project, title, f"正在保存「{project.name}」…", save, complete))

        menu_button(footer, "取消", dialog.dismiss).pack(side="right")
        menu_button(footer, "保存", accept, style="Action.TButton").pack(side="right", padx=(0, 8))
        self.active_dialog = dialog
        dialog.show()

    def open_addon_configuration(self, project):
        if self.focus_active_dialog():
            return
        if self.ui.busy or self.exporting:
            messagebox.showinfo("附加包配置", "请等待当前文件操作结束", parent=self.window)
            return

        def on_saved(name, backup):
            project.name = name
            self.draw()
            if backup is not None:
                relative_backup = backup.relative_to(project.folder.resolve().parent)
                self.status.set(f"配置已保存 · 原配置已备份至 {relative_backup}")

        try:
            dialog = AddonConfigDialog(self.window, project, on_saved)
        except ValueError as error:
            messagebox.showerror("附加包配置", str(error), parent=self.window)
            return
        self.active_dialog = dialog
        dialog.show()

    def details(self, project):
        messagebox.showinfo(project.name, f"{project.kind}  ·  {project.updated:%Y-%m-%d %H:%M}\n\n{project.folder}",
                            parent=self.window)

    def open_folder(self, project):
        try:
            os.startfile(project.folder)
        except OSError as error:
            messagebox.showerror("打开目录", str(error), parent=self.window)

    def copy_path(self, project):
        self.window.clipboard_clear()
        self.window.clipboard_append(str(project.folder))

    def edit_tag(self, project):
        key = str(project.folder)
        value = simpledialog.askstring("编辑标签", "输入标签，留空可移除", initialvalue=self.tags.get(key, ""),
                                       parent=self.window)
        if value is None:
            return
        tags = self.tags.copy()
        if value.strip():
            tags[key] = value.strip()
        else:
            tags.pop(key, None)
        try:
            STATE.parent.mkdir(parents=True, exist_ok=True)
            temp = STATE.with_suffix(".tmp")
            temp.write_text(json.dumps(tags, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(STATE)
        except OSError as error:
            messagebox.showerror("保存标签", str(error), parent=self.window)
            return
        self.tags = tags
        self.refresh_tags()
        self.draw()

    def open_backup(self):
        if self.exporting or self.scanning or self.pending_project is not None or self.focus_active_dialog():
            return
        if not self.projects:
            messagebox.showinfo("备份作品", "当前作品库没有可备份的作品。", parent=self.window)
            return
        projects = {kind: [project for project in self.projects if project.kind == kind]
                    for kind in ("地图", "附加包")}
        initial = self.kind if projects.get(self.kind) else next(kind for kind in projects if projects[kind])
        root = self.location.cpp
        dialog = CenteredDialog(self.window, "备份作品")
        self.active_dialog = dialog
        dialog.geometry("440x230")
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        panel = themed.Frame(dialog, padding=16)
        panel.pack(fill="both", expand=True)
        themed.Label(panel, text="选择要备份的作品分类").pack(anchor="w", pady=(0, 10))
        scope = widgets.StringVar(master=dialog, value=initial)
        for kind, items in projects.items():
            option = themed.Radiobutton(panel, text=f"全部{kind}（{len(items)} 个）", variable=scope, value=kind)
            option.pack(anchor="w", pady=2)
            if not items:
                option.state(["disabled"])
        themed.Label(panel, text="每个工程保留原文件和编辑信息，跳过符号链接与目录联接。",
                  wraplength=395).pack(anchor="w", pady=(10, 0))

        def choose_destination():
            kind = scope.get()
            collection = root / ("Map" if kind == "地图" else "AddOn")
            dialog.dismiss(lambda: self.start_backup(collection, kind, projects[kind]))

        footer = themed.Frame(panel)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        themed.Button(footer, text="选择保存位置…", command=choose_destination).pack(side="right")
        themed.Button(footer, text="取消", command=dialog.dismiss).pack(side="right", padx=(0, 8))
        dialog.show()

    def start_backup(self, collection, kind, projects):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        selected = filedialog.asksaveasfilename(parent=self.window, title=f"保存{kind}备份",
                                                 initialfile=f"{kind}备份-{stamp}.zip", defaultextension=".zip",
                                                 filetypes=[("ZIP 压缩包", "*.zip")])
        if not selected:
            return
        self.exporting = True
        self.status.set(f"正在准备备份 {len(projects)} 个{kind}…")
        progress = Queue()
        threading.Thread(target=self.run_backup, args=(collection, projects, Path(selected), progress)).start()
        self.window.after(100, self.finish_export, progress)

    def run_backup(self, collection, projects, target, progress):
        try:
            backup_projects(collection, projects, target, progress.put)
        except Exception as error:
            self.export_results.put((str(error), None, ()))
        else:
            self.export_results.put((None, str(target), ()))

    def open_export(self, project):
        if self.exporting or self.pending_project is not None or self.focus_active_dialog():
            return
        dialog = CenteredDialog(self.window, "导出 ZIP")
        self.active_dialog = dialog
        dialog.geometry("460x455")
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        panel = themed.Frame(dialog, padding=16)
        panel.pack(fill="both", expand=True)
        themed.Label(panel, text=project.name, wraplength=386).pack(anchor="w", pady=(0, 10))
        scope = widgets.StringVar(master=dialog, value="standard")
        scopes = [("standard", "普通导出"), ("editor", "包含编辑信息")]
        if project.kind == "附加包":
            scopes.append(("packs", "仅行为包和资源包"))
        clean_idea = widgets.BooleanVar(master=dialog)
        idea_overridden = False

        def update_cleanup_default():
            if not idea_overridden:
                clean_idea.set(scope.get() == "packs")

        def remember_cleanup_choice():
            nonlocal idea_overridden
            idea_overridden = True

        for value, label in scopes:
            themed.Radiobutton(panel, text=label, variable=scope, value=value,
                            command=update_cleanup_default).pack(anchor="w", pady=2)
        clean_python = widgets.BooleanVar(master=dialog)
        clean_docstrings = widgets.BooleanVar(master=dialog)
        clean_pyc = widgets.BooleanVar(master=dialog)
        excluded = frozenset()

        def choose_exclusions():
            nonlocal excluded
            folder = project.folder.resolve()
            try:
                paths = sorted({path.relative_to(folder).as_posix()
                                for path, _ in archive_entries(project, folder, scope.get() == "editor",
                                                               scope.get() == "packs", clean_idea=clean_idea.get())
                                if path.suffix.lower() == ".py"}, key=str.casefold)
            except (OSError, ValueError, KeyError) as error:
                messagebox.showerror("选择原样保留的 Python 文件", str(error), parent=dialog)
                return
            chosen = self.select_python_exclusions(dialog, paths, excluded)
            if chosen is not None:
                excluded = chosen
                exclude_button.configure(text=f"原样保留指定 .py 文件…（{len(chosen)}）")

        themed.Checkbutton(panel, text="清理 Python 注释", variable=clean_python).pack(anchor="w", pady=(12, 0))
        themed.Checkbutton(panel, text="清理 Python 文档字符串", variable=clean_docstrings).pack(anchor="w", pady=(2, 0))
        exclude_button = themed.Button(panel, text="原样保留指定 .py 文件…（0）", command=choose_exclusions)
        exclude_button.pack(anchor="w", pady=(4, 4))
        themed.Checkbutton(panel, text="清理 .pyc 文件", variable=clean_pyc).pack(anchor="w", pady=(2, 0))
        themed.Checkbutton(panel, text="清理 .idea", variable=clean_idea,
                        command=remember_cleanup_choice).pack(anchor="w", pady=(2, 0))

        def choose_destination():
            selected, omit_pyc, omit_idea = scope.get(), clean_pyc.get(), clean_idea.get()
            cleanup = PythonCleanup(clean_python.get(), clean_docstrings.get(), excluded)
            dialog.dismiss(lambda: self.export(project, selected == "editor", packs_only=selected == "packs",
                                               clean_pyc=omit_pyc, clean_idea=omit_idea, python_cleanup=cleanup))

        footer = themed.Frame(panel)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        themed.Button(footer, text="选择保存位置…", command=choose_destination).pack(side="right")
        themed.Button(footer, text="取消", command=dialog.dismiss).pack(side="right", padx=(0, 8))
        dialog.show()

    @staticmethod
    def select_python_exclusions(parent, paths, current):
        dialog = CenteredDialog(parent, "选择原样保留的 Python 文件")
        dialog.geometry("720x465")
        panel = themed.Frame(dialog, padding=12)
        panel.pack(fill="both", expand=True)
        query = widgets.StringVar(dialog)
        search = SearchField(panel, "搜索相对路径", textvariable=query, search=True)
        search.pack(fill="x", pady=(0, 6))
        rows = themed.Frame(panel)
        rows.pack(fill="both", expand=True)
        selected = set(current).intersection(paths)
        count = widgets.StringVar(dialog, value=f"已选 {len(selected)} 个文件")

        def toggle(path):
            selected.symmetric_difference_update((path,))
            count.set(f"已选 {len(selected)} 个文件")

        listing = CheckList(rows, "工程内相对路径", selected.__contains__, toggle)
        scrollbar = themed.Scrollbar(rows, orient="vertical", command=listing.yview)
        scrollbar.pack(side="right", fill="y")
        listing.configure(yscrollcommand=scrollbar.set)
        listing.pack(side="left", fill="both", expand=True)

        def filter_paths(*_):
            term = query.get().strip().casefold()
            listing.replace((path, path) for path in paths if term in path.casefold())

        query.trace_add("write", filter_paths)
        filter_paths()
        footer = themed.Frame(panel)
        footer.pack(fill="x", pady=(10, 0))
        themed.Label(footer, textvariable=count).pack(side="left")
        confirmed = False

        def accept():
            nonlocal confirmed
            confirmed = True
            dialog.dismiss()

        themed.Button(footer, text="确定", style="Action.TButton", command=accept).pack(side="right")
        themed.Button(footer, text="取消", command=dialog.dismiss).pack(side="right", padx=(0, 8))
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        dialog.show()
        search.entry.focus_set()
        parent.wait_window(dialog)
        if parent.winfo_exists():
            parent.grab_set()
            parent.focus_dialog()
        return frozenset(selected) if confirmed else None

    def export(self, project, include_editor, clean_python=False, *, packs_only=False, clean_pyc=False,
               clean_idea=None, python_cleanup=None):
        if self.exporting or self.pending_project is not None:
            return
        name = "".join(c if c not in '<>:"/\\|?*' else "_" for c in project.name).rstrip(" .")
        suffix = "-模组包.zip" if packs_only else ".zip"
        selected = filedialog.asksaveasfilename(parent=self.window, initialfile=(name or project.folder.name) + suffix,
                                                 defaultextension=".zip", filetypes=[("ZIP 压缩包", "*.zip")])
        if selected:
            self.exporting = True
            self.status.set("正在导出 " + project.name)
            threading.Thread(target=self.run_export, args=(project, Path(selected), include_editor, clean_python),
                             kwargs={"packs_only": packs_only, "clean_pyc": clean_pyc, "clean_idea": clean_idea,
                                     "python_cleanup": python_cleanup}).start()
            self.window.after(100, self.finish_export)

    def run_export(self, project, target, include_editor, clean_python, **options):
        try:
            skipped = export_project(project, target, include_editor, clean_python, **options)
        except Exception as error:
            self.export_results.put((str(error), None, ()))
        else:
            self.export_results.put((None, str(target), skipped))

    def finish_export(self, progress=None):
        action = "备份" if progress is not None else "导出"
        if progress is not None:
            current = None
            try:
                while True:
                    current = progress.get_nowait()
            except Empty:
                if current is not None:
                    self.status.set(current)
        try:
            error, target, skipped = self.export_results.get_nowait()
        except Empty:
            self.window.after(100, self.finish_export, progress)
            return
        self.exporting = False
        if error:
            self.status.set(f"{action}失败")
            messagebox.showerror(f"{action} ZIP", error, parent=self.window)
            return
        detail = f"已{action} {target}"
        if skipped:
            detail += f" · {len(skipped)} 个 Python 文件按原样保留"
        self.status.set(detail)
        if skipped:
            self.show_export_skips(skipped)

    def show_export_skips(self, skipped):
        if self.focus_active_dialog():
            self.window.wait_window(self.active_dialog)
        viewer = CenteredDialog(self.window, "导出完成 · 跳过的 Python 文件")
        self.active_dialog = viewer
        viewer.geometry("770x460")
        viewer.bind("<Escape>", lambda _: viewer.dismiss())
        panel = themed.Frame(viewer, padding=14)
        panel.pack(fill="both", expand=True)
        themed.Label(panel, text=f"{len(skipped)} 个文件无法清理，已按原字节写入 ZIP。").pack(anchor="w", pady=(0, 8))
        footer = themed.Frame(panel)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        themed.Button(footer, text="关闭", command=viewer.dismiss).pack(side="right")
        scroll = themed.Scrollbar(panel)
        scroll.pack(side="right", fill="y")
        body = widgets.Text(panel, wrap="word", background=CARD, foreground=INK, yscrollcommand=scroll.set)
        body.pack(fill="both", expand=True)
        scroll.configure(command=body.yview)
        body.insert("1.0", "\n\n".join(f"{path}\n{reason}" for path, reason in skipped))
        body.config(state="disabled")
        viewer.show()
