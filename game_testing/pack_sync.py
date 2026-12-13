"重载存档前将源包更新同步到当前测试副本"
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from work_library.map_pack_import import KINDS, linked, read_pack, read_world_pack_rows, world_lists


def _pack_files(root):
    "复用 scandir 已读取的 Windows 文件属性，避免逐个文件重复查链接信息。"
    if not root.is_dir():
        raise ValueError(f"模组包目录不存在：{root}")
    files = set()
    pending = [(root, Path())]
    while pending:
        directory, relative = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name
                if name.startswith(".") or name == "__pycache__" or entry.is_symlink() or entry.is_junction():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    pending.append((entry.path, relative / name))
                elif not name.lower().endswith((".pyc", ".pyo")):
                    files.add(relative / name)
    return files


UI_JSON_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/')


def _ui_json_files(root):
    ui = _checked_path(root / "ui")
    if not ui.exists():
        return set()
    return {Path("ui") / name for name in _pack_files(ui) if name.suffix.casefold() == ".json"}


def _validate_ui_json(path, label):
    "保留引擎支持的 JSON 注释，并在报错时保留原始行号。"
    def replace_comment(match):
        token = match[0]
        if token.startswith('"'):
            return token
        return "".join(char if char in "\r\n" else " " for char in token)

    def reject_constant(value):
        raise ValueError(f"无效常量 {value}")

    try:
        source = UI_JSON_TOKEN.sub(replace_comment, path.read_text(encoding="utf-8-sig"))
        json.loads(source, parse_constant=reject_constant)
    except ValueError as error:
        raise ValueError(f"界面 JSON {label} 格式错误：{error}") from error


def _checked_path(path):
    if path.resolve() != path or linked(path):
        raise ValueError(f"模组同步路径包含链接：{path}")
    return path


def _identity(path):
    _checked_path(path / "manifest.json")
    try:
        return read_pack(path)
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError(f"模组包清单格式有误：{path}") from error


def _stamp(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


class TestPackSync:
    def __init__(self, world, sources):
        self.world = world.resolve()
        self.sources = {}
        self.copied = {}
        for original, relative in sources:
            source = Path(original)
            relative = Path(relative)
            if (len(relative.parts) != 2 or relative.parts[0] not in KINDS
                    or relative.name.casefold() in ("..", "ha_local_test_debug") or not source.is_absolute()):
                raise ValueError(f"无效的测试包映射：{relative}")
            target = _checked_path(self.world / relative)
            if target in self.sources or source.is_relative_to(self.world) or self.world.is_relative_to(source):
                raise ValueError(f"模组同步的源目录和目标目录无效：{source}")
            self.sources[target] = _checked_path(source)
            self.copied[target] = _pack_files(target)

    def _version_changes(self, versions):
        for kind, pack_versions in versions.items():
            for target in world_lists(self.world, kind):
                rows = read_world_pack_rows(_checked_path(target))
                changed = False
                for row in rows:
                    version = pack_versions.get(str(row.get("pack_id", "")).lower())
                    if version is not None and row.get("version") != version:
                        row["version"] = version
                        changed = True
                if changed:
                    yield target, json.dumps(rows, ensure_ascii=False, indent=2) + "\n"

    def sync(self, cancelled, *, kind=None, ui_only=False):
        if ui_only:
            kind = "resource_packs"
        updated = {}
        copies = {}
        removals = []
        versions = {}
        for target, source in self.sources.items():
            if kind is not None and target.parent.name != kind:
                continue
            _checked_path(target)
            _checked_path(source)
            previous, current = _identity(target), _identity(source)
            if (previous.pack_id, previous.kind) != (current.pack_id, current.kind):
                raise ValueError(f"{source.name} 的包 UUID 或类型已变化，请重新启动一次测试")
            if not ui_only and previous.version != current.version:
                versions.setdefault(current.kind, {})[current.pack_id] = current.version

            previous_files = self.copied[target]
            if ui_only:
                files = _ui_json_files(source)
                previous_ui = {name for name in previous_files if name.parts[0].casefold() == "ui"
                               and name.suffix.casefold() == ".json"}
                updated[target] = (previous_files - previous_ui) | files
                previous_files = previous_ui
            else:
                files = updated[target] = _pack_files(source)
            for relative in sorted(files):
                original = _checked_path(source / relative)
                destination = _checked_path(target / relative)
                if destination.exists() and not destination.is_file():
                    raise ValueError(f"模组同步目标已有同名目录：{destination}")
                if not destination.is_file() or _stamp(original) != _stamp(destination):
                    copies[destination] = original
            for relative in sorted(previous_files - files):
                destination = _checked_path(target / relative)
                if destination.is_file():
                    removals.append(destination)

        lists = tuple(self._version_changes(versions))
        if not copies and not removals and not lists:
            self.copied.update(updated)
            return 0, 0, 0
        stage = Path(tempfile.mkdtemp(prefix=".ha-pack-sync-", dir=self.world))
        keep_stage = False
        try:
            staged_files = {}
            for destination, original in copies.items():
                staged = stage / "new" / destination.relative_to(self.world)
                staged.parent.mkdir(parents=True, exist_ok=True)
                stamp = _stamp(original)
                shutil.copy2(original, staged)
                if stamp != _stamp(original):
                    raise ValueError(f"同步时文件仍在保存，请重试：{original}")
                if ui_only:
                    _validate_ui_json(staged, original)
                staged_files[destination] = staged
            for destination, contents in lists:
                staged = stage / "new" / destination.name
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_text(contents, encoding="utf-8")
                staged_files[destination] = staged
            if cancelled():
                raise ValueError("本地测试通道已关闭")

            backups = []
            written = []
            try:
                for destination in (*removals, *staged_files):
                    _checked_path(destination)
                    if destination.is_file():
                        saved = stage / "old" / destination.relative_to(self.world)
                        saved.parent.mkdir(parents=True, exist_ok=True)
                        destination.replace(saved)
                        backups.append((destination, saved))
                    if destination in staged_files:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        staged_files[destination].replace(destination)
                        written.append(destination)
            except (OSError, ValueError) as error:
                try:
                    for destination in reversed(written):
                        _checked_path(destination).unlink()
                    for destination, saved in reversed(backups):
                        saved.replace(_checked_path(destination))
                except (OSError, ValueError) as rollback_error:
                    keep_stage = True
                    raise OSError(f"模组同步失败，回滚文件留在 {stage}：{rollback_error}") from error
                raise
            self.copied.update(updated)
        finally:
            if not keep_stage:
                shutil.rmtree(stage, ignore_errors=True)
        return len(copies), len(removals), len(lists)
