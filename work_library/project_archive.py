"校验和展开本机作品压缩包，并查找作品根目录。"
import os
from pathlib import PurePosixPath
import shutil
import stat
from zipfile import BadZipFile, ZipFile

from work_library.map_pack_import import linked


def archive_entries(archive):
    """列出允许展开的条目，统一检查 ZIP 路径和链接。"""
    for member in archive.infolist():
        relative = PurePosixPath(member.filename.replace("\\", "/"))
        if (relative.is_absolute() or not relative.parts or any(part == ".." or os.path.isreserved(part)
            or ":" in part for part in relative.parts) or stat.S_ISLNK(member.external_attr >> 16)):
            raise ValueError(f"压缩包包含不安全的路径：{member.filename}")
        if not any(part in (".git", "__pycache__", "__MACOSX") for part in relative.parts):
            yield relative, member


def extract_archive(source, root):
    root.mkdir(exist_ok=True)
    try:
        with ZipFile(source) as archive:
            for relative, member in archive_entries(archive):
                path = root.joinpath(*relative.parts)
                if member.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as content, path.open("xb") as output:
                    shutil.copyfileobj(content, output)
    except BadZipFile as error:
        raise ValueError("无法读取 ZIP 或基岩版作品压缩包") from error


def locate_project(root, is_map):
    while True:
        if is_map:
            if (root / "level.dat").is_file() and not linked(root / "level.dat"):
                return root
        elif (root / "manifest.json").is_file() or any(
                path.name in ("behavior_packs", "resource_packs") or (path / "manifest.json").is_file()
                for path in root.iterdir() if path.is_dir() and not linked(path)):
            return root
        entries = [path for path in root.iterdir() if path.is_dir() and not path.name.startswith(".") and not linked(path)]
        if len(entries) != 1:
            raise ValueError("找不到唯一导入目录，请选择包含 level.dat 的地图或包含 manifest.json 的附加包")
        root = entries[0]
