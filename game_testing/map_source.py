"在压缩包内检查地图，并在启动测试时按需展开。"
from dataclasses import dataclass
import os
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from game_testing.bedrock_level import validate_level_data
from work_library.map_pack_import import KINDS, linked, parse_world_pack_rows, read_world_pack_rows, world_lists
from work_library.project_archive import archive_entries, extract_archive, locate_project


@dataclass
class ExternalTestMap:
    source: Path
    folder: Path | None
    temporary: TemporaryDirectory | None = None
    has_database: bool = False

    kind = "地图"

    @property
    def name(self):
        return self.source.stem if self.is_archive else self.source.name

    @property
    def is_archive(self):
        return self.folder is None or self.temporary is not None

    def close(self):
        if self.temporary is not None:
            self.temporary.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def database_manifest(text, is_file):
    """检查 LevelDB 指针只指向地图自己的有效清单文件。"""
    name = text.strip()
    if not re.fullmatch(r"MANIFEST-[0-9]+", name) or not is_file(name):
        raise ValueError("地图数据库缺少 db/CURRENT 指定的清单")


def validate_map_folder(folder):
    validate_level_data((folder / "level.dat").read_bytes())
    db = folder / "db"
    if linked(db):
        raise ValueError("地图的 db 目录不能是链接")
    if db.exists():
        current = db / "CURRENT"
        if linked(current) or not current.is_file():
            raise ValueError("地图数据库缺少 db/CURRENT")
        database_manifest(current.read_text(encoding="ascii"),
                          lambda name: not linked(db / name) and (db / name).is_file())
    for kind in KINDS:
        for path in world_lists(folder, kind):
            read_world_pack_rows(path)
    return db.is_dir()


def map_source_path(path):
    if linked(path):
        raise ValueError("请选择实际的地图压缩包或目录")
    source = path.resolve(strict=True)
    if not source.is_dir() and (not source.is_file() or source.suffix.lower() not in (".zip", ".mcworld")):
        raise ValueError("请选择 ZIP、MCWORLD 或地图文件夹")
    return source


def check_map_archive(source):
    """索引地图目录并流式校验每个文件，避免落地全部内容。"""
    try:
        with ZipFile(source) as archive:
            files = {}
            directories = set()
            for relative, member in archive_entries(archive):
                # ZIP 会展开到 Windows 文件系统，同路径的大小写变体应按同一条目处理。
                path = PurePosixPath(*(os.path.normcase(part) for part in relative.parts))
                if path in files or any(parent in files for parent in path.parents):
                    raise ValueError(f"压缩包内的路径重复或冲突：{member.filename}")
                if member.is_dir():
                    directories.add(path)
                elif path in directories:
                    raise ValueError(f"压缩包内的路径重复或冲突：{member.filename}")
                else:
                    files[path] = member
                directories.update(path.parents)

            folder = PurePosixPath()
            while folder / "level.dat" not in files:
                children = [path for path in directories
                            if path != folder and path.parent == folder and not path.name.startswith(".")]
                if len(children) != 1:
                    raise ValueError("找不到唯一导入目录，请选择包含 level.dat 的地图或包含 manifest.json 的附加包")
                folder = children[0]

            checked = set()

            def read(path):
                data = archive.read(files[path])
                checked.add(path)
                return data

            validate_level_data(read(folder / "level.dat"))
            db = folder / "db"
            if db in files or db in directories:
                current = db / "current"
                if current not in files:
                    raise ValueError("地图数据库缺少 db/CURRENT")
                database_manifest(read(current).decode("ascii"),
                                  lambda name: db / os.path.normcase(name) in files)
            for kind in KINDS:
                for prefix in ("", "netease_"):
                    path = folder / f"{prefix}world_{kind}.json"
                    if path in directories:
                        raise ValueError(f"启用列表应为文件：{path.name}")
                    if path in files:
                        parse_world_pack_rows(read(path).decode("utf-8-sig"), path.name)
            for path, member in files.items():
                if path not in checked:
                    with archive.open(member) as stream:
                        while stream.read(1024 * 1024):
                            pass
            return db in directories
    except (BadZipFile, EOFError, RuntimeError, CompressionError) as error:
        raise ValueError("无法读取 ZIP 或基岩版作品压缩包") from error


def preview_test_map(path):
    source = map_source_path(path)
    if source.is_dir():
        folder = locate_project(source, is_map=True)
        return ExternalTestMap(source, folder, has_database=validate_map_folder(folder))
    return ExternalTestMap(source, None, has_database=check_map_archive(source))


def open_test_map(path):
    source = map_source_path(path)
    temporary = None
    root = source
    try:
        if not source.is_dir():
            temporary = TemporaryDirectory(prefix="ha-test-map-", ignore_cleanup_errors=True)
            root = Path(temporary.name) / "unpacked"
            try:
                extract_archive(source, root)
            except (EOFError, RuntimeError, CompressionError) as error:
                raise ValueError("无法读取 ZIP 或基岩版作品压缩包") from error
        folder = locate_project(root, is_map=True)
        return ExternalTestMap(source, folder, temporary, validate_map_folder(folder))
    except Exception:
        if temporary is not None:
            temporary.cleanup()
        raise


def check_local_map(path):
    """检查地图，返回来源信息和数据库状态。"""
    try:
        project = preview_test_map(path)
    except OSError as error:
        raise ValueError(str(error)) from error
    return {
        "valid": True,
        "source": str(project.source),
        "name": project.name,
        "format": project.source.suffix[1:].lower() if project.is_archive else "directory",
        "has_database": project.has_database,
    }
