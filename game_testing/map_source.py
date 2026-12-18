"检查本地地图来源，解压 ZIP 时使用独立临时目录。"
from dataclasses import dataclass
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from game_testing.bedrock_level import validate_level
from work_library.map_pack_import import KINDS, linked, read_world_pack_rows, world_lists
from work_library.project_archive import extract_archive, locate_project


@dataclass
class ExternalTestMap:
    source: Path
    folder: Path
    temporary: TemporaryDirectory | None = None

    kind = "地图"

    @property
    def name(self):
        return self.source.stem if self.temporary is not None else self.source.name

    def close(self):
        if self.temporary is not None:
            self.temporary.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def validate_map_folder(folder):
    validate_level(folder / "level.dat")
    db = folder / "db"
    if linked(db):
        raise ValueError("地图的 db 目录不能是链接")
    if db.exists():
        current = db / "CURRENT"
        if linked(current) or not current.is_file():
            raise ValueError("地图数据库缺少 db/CURRENT")
        manifest_name = current.read_text(encoding="ascii").strip()
        manifest = db / manifest_name
        if not re.fullmatch(r"MANIFEST-[0-9]+", manifest_name) or linked(manifest) or not manifest.is_file():
            raise ValueError("地图数据库缺少 db/CURRENT 指定的清单")
    for kind in KINDS:
        for path in world_lists(folder, kind):
            read_world_pack_rows(path)


def open_test_map(path):
    if linked(path):
        raise ValueError("请选择实际的地图压缩包或目录")
    source = path.resolve(strict=True)
    temporary = None
    root = source
    try:
        if not source.is_dir():
            if not source.is_file() or source.suffix.lower() not in (".zip", ".mcworld"):
                raise ValueError("请选择 ZIP、MCWORLD 或地图文件夹")
            temporary = TemporaryDirectory(prefix="ha-test-map-", ignore_cleanup_errors=True)
            root = Path(temporary.name) / "unpacked"
            extract_archive(source, root)
        folder = locate_project(root, is_map=True)
        validate_map_folder(folder)
        return ExternalTestMap(source, folder, temporary)
    except Exception:
        if temporary is not None:
            temporary.cleanup()
        raise
