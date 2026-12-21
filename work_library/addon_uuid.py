"重建附加包工程内部的 UUID 和引用"
import json
import os
from pathlib import Path
import tempfile
from uuid import UUID, uuid4

from work_library.map_pack_import import KINDS, discover_packs, linked, world_lists


def read_document(path):
    if linked(path):
        raise ValueError(f"配置文件是链接：{path}")
    original = path.read_bytes()
    return original, json.loads(original.decode("utf-8-sig"))


def uuid_edits(project, *, packs=None):
    manifests = []
    replacements = {}
    for pack in discover_packs(project) if packs is None else packs:
        if not pack.folder.resolve().is_relative_to(project) or any(
            linked(parent) for parent in (pack.folder, *pack.folder.parents) if parent.is_relative_to(project)
        ):
            raise ValueError(f"模组包目录是链接：{pack.folder}")
        path = pack.folder / "manifest.json"
        original, data = read_document(path)
        for part in [data["header"], *data["modules"]]:
            previous = UUID(part["uuid"])
            if previous in replacements:
                raise ValueError(f"工程中有重复 UUID：{previous}")
            part["uuid"] = str(uuid4())
            replacements[previous] = part["uuid"]
        manifests.append((path, original, data))

    def update_ref(row, key):
        value = row.get(key)
        if not isinstance(value, str):
            return False
        try:
            replacement = replacements.get(UUID(value))
        except ValueError:
            return False
        if replacement is None:
            return False
        row[key] = replacement
        return True

    for _, _, manifest in manifests:
        for dependency in manifest.get("dependencies", ()):
            update_ref(dependency, "uuid")

    edits = manifests.copy()
    for kind in KINDS:
        for path in world_lists(project, kind):
            if not path.exists() and not path.is_symlink():
                continue
            original, rows = read_document(path)
            if rows is None:
                continue
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ValueError(f"启用列表格式异常：{path.name}")
            changed = False
            for row in rows:
                changed = update_ref(row, "pack_id") or changed
            if changed:
                edits.append((path, original, rows))
    return edits, len(replacements)


def commit_configuration(project, edits, backup_parent=None, *, create_backup=True):
    if not edits:
        return None
    backup = None
    if create_backup and any(original is not None for _, original, _ in edits):
        backup_parent = backup_parent if backup_parent is not None else project.parent
        if linked(backup_parent):
            raise ValueError(f"配置备份目录是链接：{backup_parent}")
        backup_parent.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix=f".{project.name}-配置备份-", dir=backup_parent))
    with tempfile.TemporaryDirectory(prefix=".ha-config-", dir=project.parent) as staging:
        directory = Path(staging)
        prepared = []
        for index, (path, original, data) in enumerate(edits):
            if backup is not None and original is not None:
                saved = backup / path.relative_to(project)
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_bytes(original)
            if isinstance(data, bytes):
                rendered = data
            else:
                before = original or b""
                bom = before.startswith(b"\xef\xbb\xbf")
                newline = "\r\n" if b"\r\n" in before else "\n"
                text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
                rendered = text.replace("\n", newline).encode("utf-8-sig" if bom else "utf-8")
            prepared.append(rendered)
            (directory / str(index)).write_bytes(rendered)
        written = []
        try:
            for index, (path, original, _) in enumerate(edits):
                staged = directory / str(index)
                if linked(path):
                    raise OSError(f"配置文件已变为链接：{path.name}")
                if original is None:
                    if os.name == "nt":
                        staged.rename(path)
                    else:
                        os.link(staged, path)
                else:
                    if path.read_bytes() != original:
                        raise OSError(f"配置文件已被其他程序修改：{path.name}")
                    staged.replace(path)
                written.append((index, path, original))
        except OSError as error:
            backup_detail = f"\n原配置备份在 {backup}" if backup is not None else ""
            restore_error = None
            for index, path, original in reversed(written):
                try:
                    if linked(path) or path.read_bytes() != prepared[index]:
                        raise OSError(f"配置文件已被其他程序修改：{path.name}")
                    if original is None:
                        path.unlink()
                    else:
                        staged = directory / str(index)
                        staged.write_bytes(original)
                        staged.replace(path)
                except OSError as failure:
                    restore_error = restore_error or failure
            if restore_error is not None:
                raise OSError(f"已写入的配置未能全部自动恢复：{restore_error}{backup_detail}") from restore_error
            if backup_detail:
                raise OSError(f"{error}{backup_detail}") from error
            raise
    return backup


def regenerate_uuids(project, *, packs=None):
    project = project.resolve()
    edits, count = uuid_edits(project, packs=packs)
    return count, commit_configuration(project, edits, create_backup=False)
