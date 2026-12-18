"按原始字节备份并恢复作品内的单个文件。"
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from desktop_tools.project_files import root_path
from mod_editor.documents import _check_target
from work_library.library import atomic_zip


BACKUP_KIND = "ha-project-file"
BACKUP_ID = re.compile(r"[0-9a-f]{32}")
SHA256 = re.compile(r"[0-9a-f]{64}")
CHUNK_SIZE = 1024 * 1024


def relative_file(relative):
    if not isinstance(relative, str) or not relative or ":" in relative:
        raise ValueError("请使用作品内的相对文件路径")
    requested = Path(relative)
    if (requested.anchor or not requested.parts
            or any(part in ("..", ".") or part.casefold() == ".git" or os.path.isreserved(part)
                   for part in requested.parts)):
        raise ValueError("备份和还原仅支持作品内的普通文件")
    return requested


def checked_file(root, relative):
    path = root / relative_file(relative)
    _check_target(root, path)
    if path.exists() and not path.is_file():
        raise ValueError("指定路径不是文件")
    return path


def archive_path(root, backup_id):
    if not isinstance(backup_id, str) or BACKUP_ID.fullmatch(backup_id) is None:
        raise ValueError("备份 ID 应为 32 位十六进制字符串")
    archive = root.parent / ".ha-project-file-backups" / root.name / (backup_id + ".zip")
    _check_target(root.parent, archive)
    return archive


def digest_stream(stream, target=None):
    revision = sha256()
    size = 0
    while chunk := stream.read(CHUNK_SIZE):
        revision.update(chunk)
        size += len(chunk)
        if target is not None:
            target.write(chunk)
    return revision.hexdigest(), size


def file_revision(path):
    try:
        with path.open("rb") as stream:
            return digest_stream(stream)[0]
    except FileNotFoundError:
        return None


def check_revision(expected, current):
    if expected is not None and expected != current:
        raise ValueError("文件已变化，请重新查看当前版本")


def create_backup(root, source, revision=None):
    backup_id = uuid4().hex
    target = archive_path(root, backup_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    relative = source.relative_to(root).as_posix()
    with source.open("rb") as stream, atomic_zip(target) as archive:
        before = os.fstat(stream.fileno())
        with archive.open("files/" + relative, "w", force_zip64=True) as copy:
            captured, size = digest_stream(stream, copy)
        after = source.stat()
        if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) or size != after.st_size):
            raise ValueError("文件在备份期间发生变化，请重试")
        check_revision(revision, captured)
        metadata = {"format": BACKUP_KIND, "version": 1, "id": backup_id, "project_id": root.name,
                    "path": relative, "revision": captured, "size": size,
                    "created_at": datetime.now(timezone.utc).isoformat()}
        archive.writestr("manifest.json", json.dumps(metadata, ensure_ascii=False, indent=2))
    return metadata | {"backup_file": str(target)}


def backup_project_file(project, path, revision=None):
    root = root_path(project)
    return create_backup(root, checked_file(root, path), revision)


def read_manifest(archive, root, backup_id):
    info = archive.getinfo("manifest.json")
    if info.file_size > 65536:
        raise ValueError("备份清单过大")
    metadata = json.loads(archive.read(info))
    if (not isinstance(metadata, dict) or metadata.get("format") != BACKUP_KIND
            or metadata.get("version") != 1 or metadata.get("id") != backup_id
            or metadata.get("project_id") != root.name
            or not isinstance(metadata.get("revision"), str) or not SHA256.fullmatch(metadata["revision"])
            or not isinstance(metadata.get("created_at"), str)
            or type(metadata.get("size")) is not int or metadata["size"] < 0):
        raise ValueError("备份清单格式错误或不属于当前作品")
    relative = relative_file(metadata.get("path"))
    member = "files/" + relative.as_posix()
    if sorted(archive.namelist()) != sorted(("manifest.json", member)):
        raise ValueError("备份中的文件与清单不匹配")
    if archive.getinfo(member).file_size != metadata["size"]:
        raise ValueError("备份文件大小与清单不一致")
    return metadata, member


def list_project_file_backups(project, path=None, limit=50, *, suffix=None):
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("limit 应为 1 到 500 的整数")
    root = root_path(project)
    selected = relative_file(path).as_posix() if path is not None else None
    folder = archive_path(root, "0" * 32).parent
    backups, invalid = [], []
    for file in folder.glob("*.zip"):
        if not BACKUP_ID.fullmatch(file.stem):
            continue
        try:
            with ZipFile(archive_path(root, file.stem)) as archive:
                metadata, _ = read_manifest(archive, root, file.stem)
        except (BadZipFile, KeyError, OSError, ValueError, RuntimeError) as error:
            invalid.append({"id": file.stem, "error": str(error)})
            continue
        if suffix is not None and Path(metadata["path"]).suffix.lower() != suffix:
            continue
        if selected is None or os.path.normcase(metadata["path"]) == os.path.normcase(selected):
            backups.append(metadata | {"backup_file": str(file)})
    backups.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    return {"project_id": root.name, "backups": backups[:limit], "total": len(backups), "invalid": invalid[:limit]}


def restore_project_file(project, backup_id, revision=None, *, dry_run=False):
    if type(dry_run) is not bool:
        raise ValueError("dry_run 应为布尔值")
    root = root_path(project)
    target = archive_path(root, backup_id)
    temporary = None
    try:
        with ZipFile(target) as archive:
            metadata, member = read_manifest(archive, root, backup_id)
            path = checked_file(root, metadata["path"])
            current = file_revision(path)
            check_revision(revision, current)
            action = "unchanged" if current == metadata["revision"] else "create" if current is None else "replace"
            result = {"backup_id": backup_id, "path": metadata["path"], "action": action,
                      "current_revision": current, "revision": metadata["revision"], "dry_run": dry_run}
            with archive.open(member) as content:
                if dry_run or action == "unchanged":
                    restored, size = digest_stream(content)
                else:
                    with NamedTemporaryFile(dir=root, prefix=".ha-restore-", delete=False) as stream:
                        temporary = Path(stream.name)
                        restored, size = digest_stream(content, stream)
                        stream.flush()
                        os.fsync(stream.fileno())
            if restored != metadata["revision"] or size != metadata["size"]:
                raise ValueError("备份校验失败，无法还原")
        if temporary is None:
            return result
        if action == "replace":
            result["previous_backup"] = create_backup(root, checked_file(root, metadata["path"]), current)
        path = checked_file(root, metadata["path"])
        path.parent.mkdir(parents=True, exist_ok=True)
        _check_target(root, path)
        if file_revision(path) != current:
            raise ValueError("文件在还原期间发生变化，请重试")
        if action == "replace":
            os.replace(temporary, path)
        elif os.name == "nt":
            os.rename(temporary, path)
        else:
            os.link(temporary, path)
        return result
    except (BadZipFile, KeyError, RuntimeError) as error:
        raise ValueError("备份文件无法读取或缺少内容") from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
