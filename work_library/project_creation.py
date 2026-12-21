"创建本地地图和附加包，供菜单、MCP 和命令行共用。"
from datetime import datetime
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from uuid import uuid4

from game_testing.bedrock_level import configure_level, seed_number
from game_testing.launcher import ASSETS
from work_library.map_pack_import import KINDS, linked, stage_json

PROJECT_KINDS = {"map": ("Map", "地图"), "addon": ("AddOn", "附加包")}
CREATE_OPTIONS = {
    "namespace": {"type": "string"},
    "game_type": {"type": "integer", "enum": [0, 1, 2]},
    "world_type": {"type": "integer", "enum": [1, 2]},
    "seed": {"type": "string", "maxLength": 128},
    "spawn": {"type": "array", "items": {"type": "integer"}, "minItems": 3, "maxItems": 3},
    "block_counts": {"type": "array", "items": {"type": "integer", "minimum": 20}, "minItems": 2, "maxItems": 2},
}


def work_name(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or any(ord(c) < 32 for c in name):
        raise ValueError("作品名称应为 1 到 80 个字符，且不能包含换行等控制字符")
    return name.strip()


def int_values(values, length, minimum, label):
    if (not isinstance(values, (list, tuple)) or len(values) != length
            or any(type(value) is not int or not minimum <= value <= 2147483647 for value in values)):
        raise ValueError(f"{label}应包含 {length} 个有效整数（最小值 {minimum}）")
    return list(values)


def create_project(cpp, kind, name, *, namespace="", game_type=1, world_type=1, seed="", spawn=None,
                   block_counts=(20, 20)):
    if kind not in PROJECT_KINDS:
        raise ValueError("作品类型应为 map 或 addon")
    name = work_name(name)
    if not isinstance(namespace, str) or (namespace and not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", namespace)):
        raise ValueError("命名空间须以小写字母开头，只能使用小写字母、数字和下划线，最多 32 字符")
    if type(game_type) is not int or game_type not in (0, 1, 2):
        raise ValueError("游戏模式应为生存（0）、创造（1）或冒险（2）")
    if type(world_type) is not int or world_type not in (1, 2):
        raise ValueError("世界类型应为无限（1）或超平坦（2）")
    if not isinstance(seed, str) or len(seed) > 128:
        raise ValueError("种子须为不超过 128 字符的文本")
    if spawn is not None:
        spawn = int_values(spawn, 3, -2147483648, "出生点坐标")
    block_counts = int_values(block_counts, 2, 20, "东西和南北区块数")

    if linked(cpp):
        raise ValueError("作品库不能是链接目录")
    cpp = cpp.resolve(strict=True)
    folder_name, label = PROJECT_KINDS[kind]
    collection = cpp / folder_name
    if linked(collection):
        raise ValueError("作品分类目录不能是链接")
    collection.mkdir(exist_ok=True)
    project_id = uuid4().hex
    namespace = namespace or f"ha_{project_id[:8]}"
    target = collection / project_id
    is_map = kind == "map"
    seed = str(seed_number(seed))
    version = [1, 0, 0]
    manifests = {}
    for pack_kind, suffix in (("behavior_packs", "behavior"), ("resource_packs", "resource")):
        header = {"name": f"{name} · {KINDS[pack_kind]}", "description": "", "uuid": str(uuid4()),
                  "version": version, "min_engine_version": [1, 20, 10]}
        module = {"type": "data" if suffix == "behavior" else "resources", "uuid": str(uuid4()), "version": version}
        manifests[pack_kind] = (f"{namespace}_{suffix}", {"format_version": 2, "header": header, "modules": [module]})
    resource_header = manifests["resource_packs"][1]["header"]
    manifests["behavior_packs"][1]["dependencies"] = [{"uuid": resource_header["uuid"], "version": version}]

    with TemporaryDirectory(prefix=".ha-create-", dir=cpp) as temporary:
        staged = Path(temporary) / "project"
        staged.mkdir()
        for pack_kind, (folder, manifest) in manifests.items():
            pack = staged / pack_kind / folder if is_map else staged / folder
            pack.mkdir(parents=True)
            stage_json(pack, "manifest.json", manifest)
            stage_json(staged, f"world_{pack_kind}.json", [{"pack_id": manifest["header"]["uuid"],
                                                             "type": "Addon", "version": version}])
        if is_map:
            (staged / "db").mkdir()
            level = staged / "level.dat"
            shutil.copyfile(ASSETS / "level.dat", level)
            configure_level(level, generator=world_type, seed=int(seed), game_type=game_type, spawn=spawn, name=name)
            (staged / "levelname.txt").write_text(name, encoding="utf-8")

        stage_json(staged, "work.mcscfg", {"UID": project_id, "Name": name, "Type": 1 if is_map else 7,
                   "Language": 0, "TemplateType": 0, "UpdateTime": datetime.now().strftime("%m/%d/%Y %H:%M:%S"),
                   "TestSeed": seed, "TestCppMapType": world_type, "TestCppGameMode": game_type})
        stage_json(staged, "studio.json", {"Id": project_id, "EditName": name, "IsMap": is_map, "CreateNew": False,
                   "SaveBackMapPath": str(target) if is_map else None,
                   "SaveBackAddOnPath": None if is_map else str(target), "CodeEnable": False,
                   "GameType": game_type, "WorldType": world_type, "Seed": seed, "NameSpace": namespace,
                   "BlockNums": block_counts, "BornPoint": spawn or [], "EditAddOnPaths": [], "EditMaterialPaths": []})
        staged.rename(target)
    return {"id": project_id, "name": name, "kind": label, "path": str(target), "namespace": namespace}
