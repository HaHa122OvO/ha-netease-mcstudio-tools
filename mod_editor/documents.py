"按模组包识别配置文件，保留 JSONC 源码并安全写回。"
from dataclasses import dataclass
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from tokenize import detect_encoding

from work_library.map_pack_import import linked, project_pack_roots as _pack_roots
from .field_metadata import COMMAND_ARGS

TYPES = {
    "entities": "实体", "entity": "实体", "items": "物品", "netease_items_beh": "物品", "netease_items_res": "物品",
    "blocks": "方块", "netease_blocks": "方块", "custombooks": "书本", "netease_commands": "自定义命令",
    "netease_effects": "状态效果", "netease_tab": "物品分页", "recipes": "配方", "netease_recipes": "配方",
    "trading": "交易表", "loot_tables": "掉落表", "spawn_rules": "生成规则", "dimensions": "维度",
    "netease_dimension": "自定义维度", "biomes": "生物群系", "netease_biomes": "生物群系",
    "netease_group": "物品分组", "netease_large_feature_pools": "结构池",
    "netease_large_feature_rules": "大型特征生成",
    "features": "地物特征", "netease_features": "地物特征", "feature_rules": "地物生成规则", "netease_feature_rules": "地物生成规则",
    "attachables": "附着物", "animations": "动画", "animation_controllers": "动画控制器",
    "render_controllers": "渲染控制器", "models": "模型", "textures": "贴图配置", "ui": "界面", "modconfigs": "ModAPI 配置",
    "sounds": "声音", "sounds.json": "声音", "particles": "粒子", "customachievements": "成就", "netease_enchants": "附魔",
}
PYTHON = "Python 脚本"
CHINESE_LANGUAGE = "中文语言文件"
MUSIC = "音乐"
VANILLA_DIMENSIONS = ("overworld", "nether", "the end")
UI_DEFINITION_STEMS = {"_ui_defs", "ui_defs"}
UI_CONFIG_STEMS = UI_DEFINITION_STEMS | {"_global_variables"}
TEXT_KINDS = {".mcfunction": "函数", ".lang": "语言文件", ".molang": "Molang 脚本",
              ".vsh": "着色器", ".fsh": "着色器", ".glsl": "着色器", ".hlsl": "着色器"}
CATEGORIES = (*dict.fromkeys(TYPES.values()), MUSIC, CHINESE_LANGUAGE, "界面配置", PYTHON, "其他 JSON")
CONFIG_LABELS = {"生成规则": "实体生成规则", "地物特征": "特征", "地物生成规则": "特征生成", "声音": "音效"}
MAX_SIZE = 4 * 1024 * 1024
JSON_LEX = re.compile(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*.*?\*/|[{}\[\],:]|[^\s"{}\[\],:/]+', re.S)
IDENTIFIER = re.compile(r"[a-zA-Z0-9_.-]+:[a-zA-Z0-9_./-]+\Z")
BODY_KEYS = {"实体": ("minecraft:entity", "minecraft:client_entity"), "物品": ("minecraft:item",),
             "方块": ("minecraft:block",), "状态效果": ("minecraft:effect",)}


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"字段重复：{key}")
        result[key] = value
    return result


def _constant(name):
    raise ValueError(f"JSON 不支持 {name}")


DECODER = json.JSONDecoder(object_pairs_hook=_pairs, parse_constant=_constant)


def parse_jsonc(source):
    "解析基岩配置允许的注释及尾逗号，并保留原始位置用于报错。"
    edits = []
    previous = prior = None
    for match in JSON_LEX.finditer(source):
        token = match.group()
        if token.startswith(("//", "/*")):
            edits.append((match.start(), match.end(), re.sub(r"[^\r\n]", " ", token)))
            continue
        if (token in ("]", "}") and previous is not None and previous.group() == ","
                and prior is not None and prior.group() not in ("[", "{")):
            edits.append((previous.start(), previous.end(), " "))
        prior, previous = previous, match
    parts = []
    offset = 0
    for start, end, value in sorted(edits):
        parts.extend((source[offset:start], value))
        offset = end
    parts.append(source[offset:])
    clean = "".join(parts)
    return DECODER.decode(clean), clean


@dataclass(frozen=True)
class Configuration:
    path: Path
    pack: Path
    root: Path
    kind: str
    role: str
    identifier: str
    error: str = ""
    entry: tuple = ()
    display_name: str = ""

    @property
    def relative(self):
        return self.path.relative_to(self.pack).as_posix()


NEW_TYPES = {
    "实体": ("entities", "minecraft:entity", "1.16.0"),
    "物品": ("netease_items_beh", "minecraft:item", "1.10"),
    "方块": ("netease_blocks", "minecraft:block", "1.10.0"),
    "状态效果": ("netease_effects", "minecraft:effect", "1.10"),
    "书本": ("customBooks", "", ""),
    "自定义命令": ("netease_commands", "", ""),
    "物品分页": ("netease_tab", "", ""),
    PYTHON: ("", "", ""),
}


BEHAVIOR = "behavior_packs"
RESOURCE = "resource_packs"
EXTRA_FOLDERS = {
    "配方": ("netease_recipes", BEHAVIOR), "交易表": ("trading", BEHAVIOR), "掉落表": ("loot_tables", BEHAVIOR),
    "生成规则": ("spawn_rules", BEHAVIOR), "维度": ("netease_dimension", BEHAVIOR),
    "自定义维度": ("netease_dimension", BEHAVIOR), "物品分组": ("netease_group", BEHAVIOR),
    "结构池": ("netease_large_feature_pools", BEHAVIOR),
    "大型特征生成": ("netease_large_feature_rules", BEHAVIOR), MUSIC: ("sounds", RESOURCE),
    "生物群系": ("netease_biomes", BEHAVIOR), "地物特征": ("netease_features", BEHAVIOR),
    "地物生成规则": ("netease_feature_rules", BEHAVIOR), "附着物": ("attachables", RESOURCE),
    "动画": ("animations", RESOURCE), "动画控制器": ("animation_controllers", RESOURCE),
    "渲染控制器": ("render_controllers", RESOURCE), "模型": ("models/entity", RESOURCE),
    "贴图配置": ("textures", RESOURCE), "方块贴图表": ("textures", RESOURCE),
    "界面": ("ui", RESOURCE), "界面配置": ("ui", RESOURCE), "界面全局变量": ("ui", RESOURCE),
    "ModAPI 配置": ("modconfigs", RESOURCE), "粒子": ("particles", RESOURCE),
    "成就": ("customAchievements", BEHAVIOR), "附魔": ("netease_enchants", BEHAVIOR),
    "其他 JSON": ("", RESOURCE),
}
BOTH_PACKS = {"动画", "动画控制器", "ModAPI 配置", "附魔", "其他 JSON", PYTHON}
NEW_OPTIONS = tuple(dict.fromkeys((
    "实体", "物品", "方块", "配方", "交易表", "掉落表", "生成规则", "维度", "生物群系", "地物特征", "地物生成规则",
    "附魔", "状态效果", "物品分页", "物品分组", "声音", MUSIC, "自定义维度", "成就", "书本", "结构池", "大型特征生成",
    "自定义命令", CHINESE_LANGUAGE, *NEW_TYPES, *EXTRA_FOLDERS,
)))
FIXED_NAMES = {"贴图配置": "item_texture", "方块贴图表": "terrain_texture", "界面配置": "_ui_defs",
               "界面全局变量": "_global_variables", MUSIC: "music_definitions", CHINESE_LANGUAGE: "zh_CN"}


def creation_sides(kind):
    if kind in ("声音", CHINESE_LANGUAGE):
        return (RESOURCE,)
    if kind in BOTH_PACKS:
        return (BEHAVIOR, RESOURCE)
    return (EXTRA_FOLDERS.get(kind, ("", BEHAVIOR))[1],)


def extra_configuration(project, pack, kind, name, side):
    folder, _ = EXTRA_FOLDERS[kind]
    if kind == "维度" and name in (*VANILLA_DIMENSIONS, "the_end"):
        name = name.replace("_", " ")
        path = pack / folder / (name + ".json")
        return path, kind, name, {"format_version": "1.14.0", "netease:dimension_info": {"components": {}}}
    if kind == "生物群系":
        match = re.fullmatch(r"(dm[0-9]{1,10})/([a-z0-9_]+)", name)
        if not match:
            raise ValueError("请输入维度和群系名，例如 dm22/plains")
        dimension, leaf = match.groups()
        if not 3 <= int(dimension[2:]) <= 2147483647:
            raise ValueError("群系的自定义维度 ID 应在 3 到 2147483647 之间")
        folder = f"{folder}/{dimension}"
        name = leaf
    if not re.fullmatch(r"(?:[a-z0-9_]+:)?[a-z0-9_]+", name):
        raise ValueError("名称可使用小写字母、数字、下划线和命名空间")
    namespace, _, leaf = name.rpartition(":")
    filename = f"{namespace}_{leaf}" if namespace else leaf
    if os.path.isreserved(filename):
        raise ValueError("文件名是 Windows 保留名称")
    needs_identifier = {"配方", "生成规则", "地物特征", "地物生成规则", "附着物", "粒子", "附魔", "结构池", "大型特征生成"}
    if kind in needs_identifier and not namespace:
        raise ValueError("请输入完整标识符，例如 ha:example")
    if kind == "维度":
        if name in ("minecraft:overworld", "minecraft:nether", "minecraft:the_end"):
            path = pack / "dimensions" / (leaf + ".json")
            data = {"format_version": "1.18.0", "minecraft:dimension": {"description": {"identifier": name},
                                                                        "components": {}}}
            return path, kind, name, data
        raise ValueError("请输入 overworld、nether 或 the_end")
    if kind == "自定义维度" and (not re.fullmatch(r"dm[0-9]{1,10}", name) or
                             int(name[2:]) not in range(3, 21) and not 22 <= int(name[2:]) <= 2147483647):
        raise ValueError("请输入 dm3 至 dm20，或 dm22 至 dm2147483647")
    stem = f"{namespace}.{leaf}" if namespace else leaf
    description = {"identifier": name}
    templates = {
        "配方": {"format_version": "1.12", "minecraft:recipe_shapeless": {
            "description": description, "tags": ["crafting_table"],
            "ingredients": [{"item": "minecraft:stick"}, {"item": "minecraft:paper"}],
            "result": {"item": "minecraft:sign", "count": 1}}},
        "交易表": {"tiers": [{"trades": []}]},
        "掉落表": {"pools": []},
        "生成规则": {"format_version": "1.8.0", "minecraft:spawn_rules": {
            "description": description | {"population_control": "animal"},
            "conditions": [{"minecraft:spawns_on_surface": {}}]}},
        "自定义维度": {"format_version": "1.14.0", "netease:dimension_info": {"components": {}}},
        "物品分组": {"groups": [{"group_name": leaf, "icon": "", "list": []}]},
        "结构池": {"format_version": "1.18.0", "netease:large_feature_pool": {
            "description": description, "pool": [], "end_pool": "minecraft:empty"}},
        "大型特征生成": {"format_version": "1.14.0", "netease:large_feature_rules": {
            "description": description | {"place_pool": name}, "allowed_biomes": ["plains"],
            "town_spacing": 32, "min_town_separation": 8, "max_depth": 3, "height": "variable.height",
            "ignore_fit_in_context": False, "center_pool_rotation": [0, 90, 180, 270]}},
        MUSIC: {"creative": {"event_name": "music.game.creative", "min_delay": 60, "max_delay": 180}},
        "生物群系": {"format_version": "1.14.0", "minecraft:biome": {
            "description": {"identifier": f"{Path(folder).name}_{leaf}", "inherits": leaf}, "components": {}}},
        "地物特征": {"format_version": "1.14.0", "minecraft:single_block_feature": {
            "description": description, "places_block": "minecraft:stone", "enforce_placement_rules": False,
            "enforce_survivability_rules": False, "may_replace": ["minecraft:air"]}},
        "地物生成规则": {"format_version": "1.14.0", "minecraft:feature_rules": {
            "description": description | {"places_feature": name + "_feature"},
            "conditions": {"placement_pass": "surface_pass"}, "distribution": {
                "iterations": 1, "x": 0, "y": 64, "z": 0}}},
        "附着物": {"format_version": "1.10.0", "minecraft:attachable": {"description": description | {
            "materials": {"default": "armor"}, "textures": {"default": "textures/models/armor/iron_1"},
            "geometry": {"default": "geometry.humanoid.armor.helmet"}, "render_controllers": ["controller.render.armor"]}}},
        "动画": {"format_version": "1.8.0" if side == RESOURCE else "1.10.0",
                "animations": {f"animation.{stem}": {"loop": False, **({"bones": {}} if side == RESOURCE else {"animation_length": 1.0})}}},
        "动画控制器": {"format_version": "1.10.0", "animation_controllers": {
            f"controller.animation.{stem}": {"initial_state": "default", "states": {"default": {}}}}},
        "渲染控制器": {"format_version": "1.8.0", "render_controllers": {
            f"controller.render.{stem}": {"geometry": "Geometry.default", "materials": [{"*": "Material.default"}],
                                           "textures": ["Texture.default"]}}},
        "模型": {"format_version": "1.12.0", "minecraft:geometry": [{
            "description": {"identifier": f"geometry.{stem}", "texture_width": 16, "texture_height": 16},
            "bones": [{"name": "root", "pivot": [0, 0, 0]}]}]},
        "贴图配置": {"resource_pack_name": pack.name, "texture_name": "atlas.items", "texture_data": {}},
        "方块贴图表": {"resource_pack_name": pack.name, "texture_name": "atlas.terrain", "texture_data": {}},
        "界面": {"namespace": filename, "main_panel": {"type": "panel", "size": ["100%", "100%"], "controls": []}},
        "界面配置": {"ui_defs": []},
        "界面全局变量": {},
        "ModAPI 配置": {},
        "粒子": {"format_version": "1.10.0", "particle_effect": {
            "description": description | {"basic_render_parameters": {"material": "particles_alpha", "texture": "textures/particle/particles"}},
            "components": {"minecraft:emitter_rate_instant": {"num_particles": 1},
                           "minecraft:emitter_lifetime_once": {"active_time": 0},
                           "minecraft:particle_lifetime_expression": {"max_lifetime": 1},
                           "minecraft:particle_appearance_billboard": {"size": [0.1, 0.1], "facing_camera_mode": "lookat_xyz"}}}},
        "成就": {"node_ID": filename, "title": leaf, "goal_number": 1, "goal_details": {
            "goal_type": "default_get", "item_dict": {"newItemName": "minecraft:apple"}},
            "unfinished_icon": "textures/items/apple", "finished_icon": "textures/items/apple", "reward": []},
        "附魔": {"netease:enchant": {"identifier": name, "description": f"enchantment.{stem}",
                                   "primary_slots": ["elytra"], "max_level": 1, "cost": [3]}},
        "其他 JSON": {},
    }
    filename = FIXED_NAMES.get(kind, filename)
    suffix = ".geo.json" if kind == "模型" else ".json"
    path = pack / folder / (filename + suffix)
    category = json_category(path.relative_to(pack))
    title = identifier(templates[kind], name)
    return path, category, title, templates[kind]


def new_configuration(project, pack, kind, name, side=BEHAVIOR):
    "为所选模组包生成待保存的配置。"
    if side not in creation_sides(kind):
        raise ValueError("这个配置类型与模组包类型不匹配")
    if kind == "维度" and re.fullmatch(r"dm[0-9]+", name):
        kind = "自定义维度"
    if kind == CHINESE_LANGUAGE:
        path = pack / "texts" / "zh_CN.lang"
        _check_target(project, path)
        if path.exists():
            raise ValueError("zh_CN.lang 已存在，请打开现有文件进行编辑")
        return Configuration(path, pack, project, kind, "资源包", path.name), "# 中文语言文件\n"
    if kind in EXTRA_FOLDERS:
        path, category, title, data = extra_configuration(project, pack, kind, name, side)
        _check_target(project, path)
        if path.exists():
            raise ValueError(f"{path.name} 已存在，请打开现有文件进行编辑")
        role = config_role(path.relative_to(pack), category, side)
        return Configuration(path, pack, project, category, role, title), json.dumps(data, ensure_ascii=False, indent=4) + "\n"
    folder, key, version = NEW_TYPES[kind]
    if not re.fullmatch(r"(?:[a-z0-9_]+:)?[a-z0-9_]+", name):
        raise ValueError("标识仅可使用小写字母、数字、下划线和一个命名空间分隔符")
    namespace, _, leaf = name.rpartition(":")
    filename = f"{namespace}_{leaf}" if namespace else leaf
    if os.path.isreserved(filename):
        raise ValueError("文件名是 Windows 保留名称")
    if key:
        if not namespace:
            raise ValueError("请输入完整标识符，例如 ha:example")
        description = {"identifier": name}
        if kind == "实体":
            description.update(is_spawnable=True, is_summonable=True)
        data = {"format_version": version, key: {"description": description, "components": {}}}
    elif kind == "自定义命令":
        if namespace:
            raise ValueError("自定义命令名称不含命名空间")
        data = {"format_version": "0.0.1", "name": leaf, "description": "", "permission_level": "game_directors",
                "requires_cheats": True, "args": []}
    elif kind == "物品分页":
        data = {"category": [{"name": filename, "labelText": leaf, "icon": "textures/items/apple"}]}
    elif kind == "书本":
        data = {"editor_identifier": filename, "item": name if namespace else "", "title1": leaf, "content": ""}
    else:
        if namespace:
            raise ValueError("Python 脚本文件名不含命名空间")
        data = None
    path = pack / folder / (filename + ".json")
    if kind == "书本":
        path = pack / folder / filename / "book.json"
    elif kind == PYTHON:
        path = pack / (filename + ".py")
    _check_target(project, path)
    if path.exists():
        raise ValueError("配置文件已存在")
    source = "# -*- coding: utf-8 -*-\n" if data is None else json.dumps(data, ensure_ascii=False, indent=4) + "\n"
    role = "脚本" if kind == PYTHON else config_role(path.relative_to(pack), kind, side)
    return Configuration(path, pack, project, kind, role, name), source


def config_role(relative, kind, side):
    folder = relative.parts[0].lower()
    if kind == "书本":
        return {"book.json": "书本封面"}.get(relative.name.lower(), {
            "category": "目录", "entry": "章节"
        }.get(relative.parent.name.lower(), "书本配置"))
    if kind in ("实体", "物品", "方块"):
        return "行为" if side == "behavior_packs" else "资源"
    return "行为包" if side == "behavior_packs" else "资源包"


def json_category(relative):
    folder, stem = relative.parts[0].casefold(), relative.stem.casefold()
    if folder == "sounds" and stem == "music_definitions":
        return MUSIC
    if folder == "netease_dimension" and stem.replace("_", " ") in VANILLA_DIMENSIONS:
        return "维度"
    kind = TYPES.get(folder, "其他 JSON")
    if kind == "界面" and relative.stem.casefold() in UI_CONFIG_STEMS:
        return "界面配置"
    return kind


def identifier(data, fallback):
    if isinstance(data, dict):
        for key, value in data.items():
            if key.startswith(("minecraft:", "netease:")) and isinstance(value, dict):
                description = value.get("description")
                if isinstance(description, dict) and isinstance(description.get("identifier"), str):
                    return description["identifier"]
        for key in ("name", "title", "title1", "identifier"):
            if isinstance(data.get(key), str) and data[key]:
                return data[key]
        for key in ("category", "groups", "tabs"):
            entries = data.get(key)
            if isinstance(entries, list) and entries and isinstance(entries[0], dict):
                entry = entries[0]
                return str(entry.get("labelText") or entry.get("group_name") or entry.get("name") or fallback)
    return fallback


def config_display_name(data, kind):
    if not isinstance(data, dict):
        return ""
    if kind == "自定义命令":
        description = data.get("description")
        return " ".join(description.split()) if isinstance(description, str) else ""
    for key in BODY_KEYS.get(kind, ()):
        body = data.get(key)
        components = body.get("components") if isinstance(body, dict) else None
        if isinstance(components, dict):
            name = components.get("minecraft:display_name")
            if isinstance(name, dict):
                name = name.get("value")
            if isinstance(name, str) and name.strip():
                return name.strip()
    return ""


def is_chinese_language(relative):
    return relative.as_posix().casefold() in ("texts/zh_cn.lang", "texts/zh_tw.lang")


LANGUAGE_ENTRY = re.compile(
    r"^(?![ \t]*#)(?P<key>[^=\r\n]+)=(?P<value>[^\r\n]*?)(?:\t#[^\r\n]*)?(?:\r?\n|$)", re.M)


def language_entries(source):
    return {match["key"].strip(): match["value"] for match in LANGUAGE_ENTRY.finditer(source) if match["key"].strip()}


def replace_language_entries(source, values):
    if not isinstance(values, dict) or any(
            not isinstance(key, str) or not key or key.strip() != key or key.startswith("#") or
            any(char in key for char in "=\r\n\x00") or not isinstance(value, str) or
            any(char in value for char in "\r\n\x00") or "\t#" in value for key, value in values.items()):
        raise ValueError("语言项应为有效的语言键和单行译文")
    pending = values.copy()
    for match in reversed(tuple(LANGUAGE_ENTRY.finditer(source))):
        key = match["key"].strip()
        if not key:
            continue
        if key not in values:
            source = source[:match.start()] + source[match.end():]
        elif key in pending:
            value = pending.pop(key)
            if value != match["value"]:
                start, end = match.span("value")
                source = source[:start] + value + source[end:]
    if pending:
        newline = "\r\n" if "\r\n" in source else "\n"
        if source and not source.endswith("\n"):
            source += newline
        source += "".join(f"{key}={value}{newline}" for key, value in pending.items())
    return source


def read_bytes(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_SIZE + 1)
    if len(raw) > MAX_SIZE:
        raise ValueError("此配置超过 4 MiB")
    return raw


def read_source(path):
    return read_bytes(path).decode("utf-8-sig")


def scan_project(project, collect):
    "检查当前作品的模组包。collect 接收能解析的文档，用于收录真实组件字段。"
    if linked(project):
        raise ValueError("请从作品的实际目录打开模组编辑器")
    project = project.resolve(strict=True)
    packs = tuple(_pack_roots(project))
    files = []
    for pack, side in packs:
        for directory, folders, names in os.walk(pack):
            base = Path(directory)
            folders[:] = sorted(name for name in folders if not name.startswith(".")
                                and name not in ("__pycache__", "node_modules") and not linked(base / name))
            for name in sorted(names):
                path = base / name
                suffix = path.suffix.lower()
                if suffix not in (".json", ".jsonc", ".py", ".lang") or linked(path):
                    continue
                if suffix == ".lang":
                    if side == RESOURCE and is_chinese_language(path.relative_to(pack)):
                        files.append(Configuration(path, pack, project, CHINESE_LANGUAGE, "资源包", path.name))
                    continue
                if suffix == ".py":
                    files.append(Configuration(path, pack, project, PYTHON, "脚本", path.stem))
                    continue
                relative = path.relative_to(pack)
                kind = json_category(relative)
                role = config_role(relative, kind, side)
                title, error, display_name = path.stem, "", ""
                try:
                    data, _ = parse_jsonc(read_source(path))
                    title = identifier(data, title)
                    display_name = config_display_name(data, kind)
                    if role == "书本封面" and len(relative.parts) >= 3:
                        name = data.get("editor_identifier") if isinstance(data, dict) else None
                        title = name if isinstance(name, str) and name else relative.parts[1]
                    collect(data, kind)
                    if side == "resource_packs" and relative.as_posix().lower() == "blocks.json" and isinstance(data, dict):
                        files.extend(Configuration(path, pack, project, "方块", "资源", key, entry=(key,))
                                     for key, value in data.items()
                                     if IDENTIFIER.fullmatch(key) and isinstance(value, dict))
                except (OSError, ValueError, RecursionError) as failure:
                    error = str(failure)
                files.append(Configuration(path, pack, project, kind, role, title, error, display_name=display_name))
    return packs, tuple(sorted(files, key=lambda item: (item.identifier.casefold(), item.relative.casefold())))


def _check_target(root, path):
    relative = path.relative_to(root)
    current = path
    while current != root:
        if linked(current):
            raise ValueError(f"无法保存到链接：{relative}")
        current = current.parent
    if linked(root) or not path.parent.resolve().is_relative_to(root):
        raise ValueError("保存路径超出当前作品目录")


def validate_configuration(record, data):
    if record.entry:
        if not isinstance(data, dict) or not isinstance(data.get(record.entry[0]), dict):
            raise ValueError(f"方块资源配置缺少 {record.entry[0]} 对象")
        return
    if record.kind not in (*BODY_KEYS, "自定义命令", "书本", "物品分页"):
        return
    if not isinstance(data, dict):
        raise ValueError("此配置的根节点应为对象")
    keys = BODY_KEYS.get(record.kind)
    if keys:
        body = next((data[key] for key in keys if isinstance(data.get(key), dict)), None)
        if body is None:
            raise ValueError(f"缺少配置对象 {keys[0]}")
        description = body.get("description")
        value = description.get("identifier") if isinstance(description, dict) else None
        if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
            raise ValueError("description.identifier 应为 命名空间:标识符")
        for section in ("components", "component_groups", "events"):
            if section in body and not isinstance(body[section], dict):
                raise ValueError(f"{section} 应为对象")
        if any(not isinstance(group, dict) for group in body.get("component_groups", {}).values()):
            raise ValueError("component_groups 中每个组件组都应为对象")
    elif record.kind == "自定义命令":
        if not isinstance(data.get("name"), str) or not data["name"].strip():
            raise ValueError("自定义命令缺少名称 name")
        for key in COMMAND_ARGS:
            if key in data and not isinstance(data[key], list):
                raise ValueError(f"命令参数 {key} 应为数组")
    elif record.kind == "书本" and "pages" in data and not isinstance(data["pages"], list):
        raise ValueError("章节页面 pages 应为数组")
    elif record.kind == "物品分页" and "category" in data and not isinstance(data["category"], list):
        raise ValueError("物品分页 category 应为数组")


def _skip(source, offset):
    while offset < len(source) and source[offset].isspace():
        offset += 1
    return offset


def value_span(clean, path):
    offset = _skip(clean, 0)
    for key in path:
        is_array = clean[offset] == "["
        cursor = _skip(clean, offset + 1)
        index = 0
        while clean[cursor] not in "]}":
            if is_array:
                current = index
            else:
                current, end = DECODER.raw_decode(clean, cursor)
                cursor = _skip(clean, _skip(clean, end) + 1)
            if current == key:
                offset = cursor
                break
            _, end = DECODER.raw_decode(clean, cursor)
            cursor = _skip(clean, end)
            if clean[cursor] != ",":
                break
            cursor = _skip(clean, cursor + 1)
            index += 1
        else:
            raise KeyError(key)
        if current != key:
            raise KeyError(key)
    return offset, DECODER.raw_decode(clean, offset)[1]


class Document:
    "按 JSON 路径修改值，仅重排被替换的节点。"

    def __init__(self, record, initial=None):
        self.record = record
        _check_target(record.root, record.path)
        self.original = read_bytes(record.path) if initial is None else None
        self.encoding = "utf-8"
        if self.original is None:
            self.source = initial
        else:
            if record.kind == PYTHON:
                self.encoding, _ = detect_encoding(BytesIO(self.original).readline)
            elif self.original.startswith(b"\xef\xbb\xbf"):
                self.encoding = "utf-8-sig"
            self.source = self.original.decode(self.encoding)
        self.undo = []
        self.redo = []

    def parse(self, source=None):
        source = self.source if source is None else source
        return language_entries(source) if self.record.kind == CHINESE_LANGUAGE else parse_jsonc(source)[0]

    def node(self, path):
        data = self.parse()
        for part in path:
            data = data[part]
        return data

    def replace(self, path, new_value):
        if self.record.kind == CHINESE_LANGUAGE:
            if len(path) > 1:
                raise ValueError("语言文件只包含语言键和译文")
            values = self.parse() | {path[0]: new_value} if path else new_value
            return replace_language_entries(self.source, values)
        _, clean = parse_jsonc(self.source)
        start, end = value_span(clean, path)
        line = self.source[self.source.rfind("\n", 0, start) + 1:start]
        indent = re.match(r"[ \t]*", line).group()
        newline = "\r\n" if "\r\n" in self.source else "\n"
        value = json.dumps(new_value, ensure_ascii=False, allow_nan=False, indent=4)
        value = value.replace("\n", newline + indent)
        return self.source[:start] + value + self.source[end:]

    @property
    def modified(self):
        return self.original is None or self.source != self.original.decode(self.encoding)

    def validated_bytes(self):
        raw = self.source.encode(self.encoding)
        if len(raw) > MAX_SIZE:
            raise ValueError("文件超过 4 MiB")
        if self.record.kind == PYTHON:
            encoding, _ = detect_encoding(BytesIO(raw).readline)
            if raw.decode(encoding) != self.source:
                raise ValueError("源码编码声明与文件编码不一致")
        elif self.record.path.suffix.lower() not in TEXT_KINDS:
            data, _ = parse_jsonc(self.source)
            validate_configuration(self.record, data)
        return raw

    def save(self):
        record = self.record
        _check_target(record.root, record.path)
        raw = self.validated_bytes()
        if self.original is not None and read_bytes(record.path) != self.original:
            raise ValueError("磁盘文件已被其他程序修改，请重新载入后编辑")
        if raw == self.original:
            return
        if self.original is None:
            record.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=record.path.parent, prefix=".ha-editor-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            _check_target(record.root, record.path)
            if self.original is None:
                if os.name == "nt":
                    os.rename(temporary, record.path)
                else:
                    os.link(temporary, record.path)
            else:
                if read_bytes(record.path) != self.original:
                    raise ValueError("磁盘文件已被其他程序修改，请重新载入后编辑")
                os.replace(temporary, record.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self.original = raw
