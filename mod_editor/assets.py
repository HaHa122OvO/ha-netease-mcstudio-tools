"从当前作品的包目录索引可用于属性下拉框的文件和贴图键。"
from collections import defaultdict
from pathlib import Path
import os
import re

from .documents import linked, parse_jsonc, read_source
from .field_metadata import ITEM_CATEGORIES

VANILLA_SOUNDS = Path("C:/MCStudioDownload/game/MinecraftPE_Netease/3.10.0.467018/data/resource_packs/vanilla/sounds.json")
BLOCK_SOUNDS = {"stone": "石头", "wood": "木头", "metal": "金属", "glass": "玻璃", "grass": "草",
                "gravel": "沙砾", "sand": "沙子", "snow": "雪", "cloth": "羊毛"}
NAME_KEYS = {"实体": ("entity.{}.name",), "物品": ("item.{}.name",),
             "方块": ("tile.{}.name",), "附着物": ("item.{}.name",),
             "状态效果": ("effect.{}.name", "effect.{}", "{}")}
CHINESE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]")
IMAGE_SUFFIXES = {".png", ".tga", ".jpg", ".jpeg"}


def walk_files(folder):
    if linked(folder) or not folder.is_dir():
        return
    for directory, folders, names in os.walk(folder):
        root = Path(directory)
        folders[:] = sorted(name for name in folders if not name.startswith(".") and not linked(root / name))
        for name in sorted(names):
            path = root / name
            if not linked(path):
                yield path


def atlas_texture(value):
    if isinstance(value, dict):
        value = value.get("textures", value.get("path"))
    if isinstance(value, list):
        return next((texture for item in value if (texture := atlas_texture(item))), "")
    return value if isinstance(value, str) else ""


class ProjectAssets:
    def __init__(self, packs=(), files=()):
        self.values = defaultdict(dict)
        self.texture_files = defaultdict(dict)
        self.chinese_names = {}
        for pack, side in packs:
            if side == "resource_packs":
                self.collect_resource_pack(pack)
            else:
                for path in walk_files(pack / "loot_tables"):
                    if path.suffix.lower() == ".json":
                        name = path.relative_to(pack).as_posix()
                        self.values["掉落表"].setdefault(name, name)
        self.values["物品分类"].update(ITEM_CATEGORIES)
        self.values["方块声音"].update(BLOCK_SOUNDS)
        if packs:
            try:
                sounds, _ = parse_jsonc(read_source(VANILLA_SOUNDS))
                sounds = sounds.get("block_sounds", {}) if isinstance(sounds, dict) else {}
                if isinstance(sounds, dict):
                    for name in sounds:
                        self.values["方块声音"].setdefault(name, name)
            except (OSError, ValueError, RecursionError):
                pass
        for name in ("boots", "chestplate", "helmet", "leggings"):
            identifier = f"geometry.humanoid.armor.{name}"
            self.values["geometry"][identifier] = identifier
        for record in files:
            if record.kind not in ("物品分页", "模型", "动画", "动画控制器", "渲染控制器", "声音") or record.error:
                continue
            try:
                data, _ = parse_jsonc(read_source(record.path))
            except (OSError, ValueError, RecursionError):
                continue
            if record.kind != "物品分页":
                self.collect_definition_names(record, data)
                continue
            entries = data.get("category") if isinstance(data, dict) else None
            if isinstance(entries, list):
                for item in entries:
                    if isinstance(item, dict) and isinstance(item.get("name"), str):
                        self.values["物品分类"][item["name"]] = str(item.get("labelText") or item["name"])


    def localized_name(self, records):
        record = records[0]
        formats = NAME_KEYS.get(record.kind)
        if not formats:
            return ""
        explicit = tuple(item.display_name for item in records if item.display_name)
        for name in explicit:
            if CHINESE.search(name):
                return name
        keys = (*explicit, *(pattern.format(record.identifier) for pattern in formats))
        resource_packs = dict.fromkeys(item.pack for item in records if item.pack in self.chinese_names)
        for pack in (*resource_packs, *(pack for pack in self.chinese_names if pack not in resource_packs)):
            names = self.chinese_names[pack]
            for key in keys:
                if key in names:
                    return names[key]
        return ""

    def collect_resource_pack(self, pack):
        lang = pack / "texts" / "zh_CN.lang"
        if not linked(lang.parent) and not linked(lang):
            try:
                names = {}
                for line in read_source(lang).splitlines():
                    if line.lstrip().startswith("#"):
                        continue
                    key, separator, value = line.partition("=")
                    value = value.partition("\t#")[0].strip()
                    if separator and CHINESE.search(value):
                        names[key.strip()] = value
                self.chinese_names[pack] = names
            except (OSError, ValueError):
                pass
        for path in walk_files(pack / "sounds"):
            if path.suffix.lower() in (".ogg", ".wav", ".fsb", ".mp3"):
                relative = path.relative_to(pack)
                self.values["音效文件"].setdefault(relative.with_suffix("").as_posix(), relative.as_posix())
        for path in walk_files(pack / "textures"):
            if path.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            relative = path.relative_to(pack)
            name = relative.as_posix()
            stem = relative.with_suffix("").as_posix()
            self.texture_files[pack].update({name: path, stem: path})
            self.values["贴图路径"].setdefault(stem, name)
            if relative.parts[:-1] == ("textures", "ui") and relative.stem.endswith("_effect"):
                name = relative.stem.removesuffix("_effect")
                self.values["状态图标"].setdefault(name, relative.as_posix())
        for file, group in (("item_texture.json", "物品贴图键"), ("terrain_texture.json", "方块贴图键")):
            atlas = pack / "textures" / file
            if linked(atlas) or linked(atlas.parent):
                continue
            try:
                raw, _ = parse_jsonc(read_source(atlas))
            except (OSError, ValueError, RecursionError):
                continue
            entries = raw.get("texture_data") if isinstance(raw, dict) else None
            if isinstance(entries, dict):
                for name, value in entries.items():
                    texture = atlas_texture(value).replace("\\", "/")
                    self.values[group].setdefault(name, texture or name)
                    image = self.texture_files[pack].get(texture)
                    if image is not None:
                        self.texture_files[pack][(group, name)] = image

    def collect_definition_names(self, record, data):
        if not isinstance(data, dict):
            return
        if record.kind == "模型":
            for key in data:
                if key.startswith("geometry."):
                    self.values["geometry"][key] = record.relative
            definitions = data.get("minecraft:geometry")
            if isinstance(definitions, list):
                for item in definitions:
                    description = item.get("description") if isinstance(item, dict) else None
                    identifier = description.get("identifier") if isinstance(description, dict) else None
                    if isinstance(identifier, str):
                        self.values["geometry"][identifier] = record.relative
            return
        group = {"动画": "animations", "动画控制器": "animation_controllers",
                 "渲染控制器": "render_controllers", "声音": "sound_definitions"}[record.kind]
        entries = data.get(group)
        if isinstance(entries, dict):
            for key in entries:
                self.values[group][key] = record.relative

    def preview(self, record, path, value):
        "将贴图字段的别名解析到实际图片。"
        if not path:
            return None
        kind, key = record.kind, path[-1]
        group = None
        if kind == "状态效果" and key == "minecraft:icon":
            group = "状态图标"
        elif kind == "物品" and ("minecraft:icon" in path or
                              "netease:frame_animation" in path and key == "texture_name"):
            group = "物品贴图键"
        elif kind == "方块" and ((record.entry and path[0] == "textures") or
                                ("minecraft:material_instances" in path and key == "texture")):
            group = "方块贴图键"
        if group is None and not (isinstance(value, str) and value.replace("\\", "/").startswith("textures/")):
            return None
        if isinstance(value, dict) and kind == "方块" and record.entry and path == ("textures",):
            for face, texture in value.items():
                image = self.preview(record, (*path, face), texture)
                if image is not None:
                    return image
            return None
        if not isinstance(value, str):
            return None
        value = value.replace("\\", "/")
        packs = (record.pack, *self.texture_files) if record.pack in self.texture_files else self.texture_files
        for pack in dict.fromkeys(packs):
            files = self.texture_files[pack]
            image = files.get((group, value)) or files.get(value)
            if group == "状态图标" and image is None:
                image = files.get(f"textures/ui/{value}_effect") or files.get(f"textures/ui/{value}")
            if group and image is None:
                image = files.get(self.values[group].get(value))
            if image is not None:
                return image
        return None

    def choices(self, kind, path, current, *, scoped=False):
        if not path:
            return {}
        key = path[-1]
        if kind == "声音":
            if "sounds" in path and (key == "name" or type(key) is int):
                return self.values["音效文件"]
            if key == "event_name":
                return self.values["sound_definitions"]
        if kind in ("实体", "附着物"):
            for group in ("geometry", "render_controllers", "animations", "animation_controllers"):
                if group in path[:-1]:
                    if group == "animations":
                        return self.values[group] | self.values["animation_controllers"]
                    return self.values[group]
        if kind == "状态效果" and key == "minecraft:icon":
            return self.values["状态图标"]
        if kind == "物品":
            if "minecraft:icon" in path or "netease:frame_animation" in path and key == "texture_name":
                return self.values["物品贴图键"]
            if path[-2:] == ("description", "category"):
                return self.values["物品分类"]
        if kind == "方块":
            if scoped and path == ("sound",):
                return self.values["方块声音"]
            if (scoped and path[0] == "textures") or ("minecraft:material_instances" in path and key == "texture"):
                return self.values["方块贴图键"]
        if kind == "书本" and key in ("image", "icon", "lockIcon"):
            return {key: name for key, name in self.values["贴图路径"].items()
                    if key.startswith("textures/ui/") or name.startswith("textures/items/")}
        if "minecraft:loot" in path or current.startswith("loot_tables/"):
            return self.values["掉落表"]
        if (current.startswith("textures/") or key in ("texture_path", "flipbook_texture", "texture")
                or "textures" in path and kind in ("实体", "附着物", "贴图配置")):
            values = self.values["贴图路径"]
            if current.lower().endswith((".png", ".tga", ".jpg", ".jpeg")):
                return {name: name for name in values.values()}
            return values
        return {}
