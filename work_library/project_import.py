"从本机目录或压缩包导入作品。"
from datetime import datetime
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

from work_library.map_pack_import import discover_packs, KINDS, linked, skipped_entries, stage_json
from work_library.project_archive import extract_archive, locate_project
from work_library.project_creation import PROJECT_KINDS, work_name


def import_project(cpp, source, kind, name=None, *, retained_test=False):
    from work_library.library import read_json, rewrite_copy_metadata

    if kind not in PROJECT_KINDS:
        raise ValueError("请选择地图或附加包")
    if linked(cpp) or linked(source):
        raise ValueError("请选择实际的作品库和来源路径")
    cpp = cpp.resolve(strict=True)
    source = source.resolve(strict=True)
    if source.is_dir() and cpp.is_relative_to(source):
        raise ValueError("来源目录不能包含当前作品库")
    folder, label = PROJECT_KINDS[kind]
    collection = cpp / folder
    if linked(collection):
        raise ValueError("作品分类目录不能是链接")
    collection.mkdir(exist_ok=True)
    is_map = kind == "map"
    target = collection / uuid4().hex
    with TemporaryDirectory(prefix=".ha-import-work-", dir=cpp) as temporary:
        work = Path(temporary)
        unpacked = source
        if source.is_file():
            unpacked = work / "unpacked"
            extract_archive(source, unpacked)
            if source.suffix.lower() == ".mcaddon":
                for index, pack in enumerate(sorted(unpacked.glob("*.mcpack"))):
                    extract_archive(pack, unpacked / f"pack_{index}")
        root = locate_project(unpacked, is_map)
        if not is_map and (root / "level.dat").is_file():
            raise ValueError("来源是地图存档，请选择地图类型")
        config = read_json(root / "work.mcscfg")
        studio = read_json(root / "studio.json")
        default_name = source.name if source.is_dir() else source.stem
        name = work_name(name if name is not None else config.get("Name") or studio.get("EditName") or default_name)
        staged = work / "project"

        if not is_map and (root / "manifest.json").is_file():
            staged.mkdir()
            shutil.copytree(root, staged / "imported_pack", ignore=skipped_entries)
        else:
            def ignore(directory, names):
                parent = Path(directory)
                ignored = skipped_entries(directory, names)
                if parent == root:
                    ignored.append("AI开发")
                if retained_test:
                    from game_testing.debug import META_NAME, PACK_NAME
                    from game_testing.log import PYCHARM_ATTACH
                    from game_testing.retained import MARKER

                    if parent == root:
                        ignored.extend((META_NAME, MARKER, PYCHARM_ATTACH, "launch_config.cppconfig"))
                    if parent == root / "behavior_packs":
                        ignored.append(PACK_NAME)
                return ignored

            shutil.copytree(root, staged, ignore=ignore)

        if is_map:
            if retained_test:
                prepare_converted_map(root, staged, name)
            (staged / "levelname.txt").write_text(name, encoding="utf-8")
        else:
            packs = discover_packs(staged)
            for pack_kind in KINDS:
                world_list = f"world_{pack_kind}.json"
                if not (staged / world_list).is_file():
                    stage_json(staged, world_list, [{"pack_id": pack.pack_id, "version": pack.version, "type": "Addon"}
                                                   for pack in packs if pack.kind == pack_kind])
        if config or studio:
            rewrite_copy_metadata(staged, root, target, name, label)
        if not (staged / "work.mcscfg").is_file():
            stage_json(staged, "work.mcscfg", {"UID": target.name, "Name": name, "Type": 1 if is_map else 7,
                       "UpdateTime": datetime.now().strftime("%m/%d/%Y %H:%M:%S")})
        if not (staged / "studio.json").is_file():
            stage_json(staged, "studio.json", {"Id": target.name, "EditName": name, "IsMap": is_map,
                       "SaveBackMapPath" if is_map else "SaveBackAddOnPath": str(target)})
        staged.rename(target)
    return {"id": target.name, "name": name, "kind": label, "path": str(target)}


def prepare_converted_map(source, staged, name):
    """移除测试调试包的启用记录，并更新地图内显示名称。"""
    from game_testing.bedrock_level import configure_level
    from game_testing.debug import PACK_NAME
    from work_library.library import read_json
    from work_library.map_pack_import import read_world_pack_rows, world_lists

    pack = source / "behavior_packs" / PACK_NAME
    manifest = pack / "manifest.json"
    if not linked(pack) and not linked(manifest):
        pack_id = read_json(manifest).get("header", {}).get("uuid")
        if isinstance(pack_id, str):
            for path in world_lists(staged, "behavior_packs"):
                rows = read_world_pack_rows(path)
                filtered = [row for row in rows if str(row.get("pack_id", "")).casefold() != pack_id.casefold()]
                if filtered != rows:
                    stage_json(staged, path.name, filtered)
    configure_level(staged / "level.dat", name=name)
