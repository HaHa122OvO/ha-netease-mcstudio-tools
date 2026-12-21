"命令行与本机 MCP 共享的作品文件编辑入口。"
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import os
import re

from json_ui_editor.model import safe_files
from mod_editor.documents import (BODY_KEYS, CHINESE_LANGUAGE, IDENTIFIER, MUSIC, NEW_OPTIONS, RESOURCE, Configuration, Document, PYTHON,
                                  TEXT_KINDS, TYPES, _check_target, _pack_roots, config_role, creation_sides,
                                  is_chinese_language, json_category, linked, new_configuration, parse_jsonc)
from mod_editor.field_metadata import SOUND_CATEGORIES
from structure_preview.snbt import BlockEntitySource, StructureSource
from work_library.recycle_project import recycle_path

FILE_SUFFIXES = {".json", ".jsonc", ".py", ".mcstructure", ".material", *TEXT_KINDS}
CATEGORIES = {
    "structure": "结构", "ui": "界面", "modconfigs": "ModAPI 配置", "sounds": "声音",
    "entities": "实体", "items": "物品", "blocks": "方块", "books": "书本", "commands": "自定义命令",
    "effects": "状态效果", "item_tabs": "物品分页", "python": PYTHON, "functions": "函数", "languages": "语言文件",
    "molang": "Molang 脚本", "shaders": "着色器", "materials": "渲染材质", "manifest": "模组清单", "json": "其他 JSON",
    "music": MUSIC, "chinese_language": CHINESE_LANGUAGE,
}
for key, category in TYPES.items():
    if category not in CATEGORIES.values():
        CATEGORIES[key] = category
CATEGORY_KINDS = {category: key for key, category in CATEGORIES.items()} | {"界面配置": "ui"}


def root_path(project):
    root = Path(project.folder)
    if linked(root):
        raise ValueError("请使用实际作品目录")
    return root.resolve(strict=True)


def file_category(relative, side):
    if any(part.startswith(".") for part in relative.parts):
        return None
    suffix = relative.suffix.lower()
    if suffix == ".mcstructure":
        return "结构" if side == "behavior_packs" and relative.parts[0].lower() == "structures" else None
    if suffix == ".py":
        return PYTHON
    if suffix == ".material":
        return "渲染材质"
    if suffix in TEXT_KINDS:
        return CHINESE_LANGUAGE if side == RESOURCE and is_chinese_language(relative) else TEXT_KINDS[suffix]
    if suffix in (".json", ".jsonc"):
        name = relative.as_posix().lower()
        if name == "manifest.json":
            return "模组清单"
        if name == "blocks.json" and side == "resource_packs":
            return "方块"
        return json_category(relative)
    return None


def list_project_files(project, kind=None):
    root = root_path(project)
    if kind is not None and (not isinstance(kind, str) or kind not in CATEGORIES and kind not in CATEGORY_KINDS
                             and kind != "音效"):
        raise ValueError("未知文件分类，请先调用 list_project_file_categories")
    if kind == "音效":
        kind = "sounds"
    compatible = {"sounds": {MUSIC}, "声音": {MUSIC}, "languages": {CHINESE_LANGUAGE}, "语言文件": {CHINESE_LANGUAGE},
                  "dimensions": {"自定义维度"}, "维度": {"自定义维度"}}
    files = []
    for pack, side in _pack_roots(root):
        for path in safe_files(pack, FILE_SUFFIXES):
            category = file_category(path.relative_to(pack), side)
            if category is None:
                continue
            key = CATEGORY_KINDS[category]
            if kind is None or kind in (key, category) or category in compatible.get(kind, ()):
                files.append({"path": path.relative_to(root).as_posix(), "kind": key, "category": category, "pack": side})
    return files


def list_project_file_categories(project):
    entries = list_project_files(project)
    counts = Counter((entry["kind"], entry["category"]) for entry in entries)
    return [{"kind": kind, "category": category, "count": count}
            for (kind, category), count in sorted(counts.items())]


def creation_options(project):
    root = root_path(project)
    packs = list(_pack_roots(root))
    return {kind: [pack.relative_to(root).as_posix() for pack, side in packs if side in creation_sides(kind)]
            for kind in NEW_OPTIONS if any(side in creation_sides(kind) for _, side in packs)}


def create_config(project, kind, pack_path, name, *, text=None, audio=None, category="neutral"):
    root = root_path(project)
    if not isinstance(kind, str) or kind not in NEW_OPTIONS or not isinstance(name, str):
        raise ValueError("请选择支持新建的配置类型并提供名称")
    candidates = [(path, side) for path, side in _pack_roots(root) if side in creation_sides(kind)]
    if pack_path is not None:
        candidates = [(path, side) for path, side in candidates if path.relative_to(root).as_posix() == pack_path]
    if len(candidates) != 1:
        raise ValueError("请用 list_project_creation_options 选择一个可用的包路径")
    pack, side = candidates[0]
    if kind == "声音":
        if not isinstance(audio, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]+", name) or category not in SOUND_CATEGORIES:
            raise ValueError("音效须提供有效的 ID、分类和包内音频文件路径")
        source = pack / audio
        _check_target(pack, source)
        if (not source.is_relative_to(pack / "sounds") or not source.is_file()
                or source.suffix.lower() not in (".ogg", ".wav", ".fsb", ".mp3")):
            raise ValueError("请选择资源包 sounds 目录中的音频文件")
        target = pack / "sounds" / "sound_definitions.json"
        record = Configuration(target, pack, root, kind, "资源包", target.stem)
        document = Document(record, initial=None if target.exists() else '{"format_version":"1.14.0","sound_definitions":{}}')
        data = document.parse()
        if not isinstance(data, dict):
            raise ValueError("音效定义文件的根节点应为对象")
        wrapped = "sound_definitions" in data or "format_version" in data
        definitions = data.get("sound_definitions", {}) if wrapped else data
        if not isinstance(definitions, dict) or name in definitions:
            raise ValueError("音效定义格式有误或音效 ID 已存在")
        sounds = definitions | {name: {"category": category, "sounds": [source.relative_to(pack).with_suffix("").as_posix()]}}
        document.source = document.replace((), (data | {"sound_definitions": sounds}) if wrapped else sounds)
    else:
        record, source = new_configuration(root, pack, kind, name.strip(), side)
        if text is not None and not isinstance(text, str):
            raise ValueError("初始内容应为文本")
        document = Document(record, initial=source if text is None else text)
    document.save()
    return {"path": record.path.relative_to(root).as_posix(), "category": record.kind, "revision": sha256(document.original).hexdigest()}


def project_path(project, relative):
    if not isinstance(relative, str) or not relative or ":" in relative:
        raise ValueError("请使用作品目录下的相对文件路径")
    requested = Path(relative)
    if requested.is_absolute() or requested.anchor or ".." in requested.parts:
        raise ValueError("请使用作品目录下的相对文件路径")
    root = root_path(project)
    path = root / requested
    _check_target(root, path)
    return root, path


def project_file_record(project, relative):
    root, path = project_path(project, relative)
    if not path.is_file():
        raise ValueError("作品文件不存在")
    for pack, side in _pack_roots(root):
        if path == pack or not path.is_relative_to(pack):
            continue
        relative_to_pack = path.relative_to(pack)
        category = file_category(relative_to_pack, side)
        if category is None:
            continue
        kind = CATEGORY_KINDS[category]
        # blocks.json is the resource-pack registry, rather than one behavior definition.
        document_kind = "其他 JSON" if relative_to_pack.as_posix().lower() == "blocks.json" else category
        record = Configuration(path, pack, root, document_kind, config_role(relative_to_pack, category, side), path.stem)
        return kind, category, record
    raise ValueError("文件须属于当前作品的行为包或资源包，并且是可编辑的游戏文件")


def open_project_file(project, relative, position=None):
    kind, category, record = project_file_record(project, relative)
    if kind == "structure":
        source = StructureSource.open(record.path) if position is None else BlockEntitySource.open(record.path, position)
        return kind, category, source
    if position is not None:
        raise ValueError("只有结构文件可以按坐标编辑方块实体")
    return kind, category, Document(record)


def check_revision(revision, original):
    if revision is not None and revision != sha256(original).hexdigest():
        raise ValueError("文件已变化，请重新读取后再编辑")


def is_block_registry(record, kind):
    return kind == "blocks" and record.kind == "其他 JSON"


def get_config(project, path, kind=None):
    detected, category, record = project_file_record(project, path)
    if kind is not None and kind not in (detected, category):
        raise ValueError(f"配置类型不匹配：此文件属于{category}")
    return detected, category, record


def edit_config_fields(document, changes, entry=None):
    if not isinstance(changes, list) or not changes:
        raise ValueError("changes 必须包含至少一项修改")
    for change in changes:
        if not isinstance(change, dict):
            raise ValueError("每项修改都必须是对象")
        path = change.get("path")
        action = change.get("op", "set")
        if (not isinstance(path, list) or not path or any(type(part) not in (str, int) for part in path)
                or any(type(part) is int and part < 0 for part in path)):
            raise ValueError("path 应为非空字段路径数组，数组下标须为非负整数")
        if action not in ("set", "remove") or (action == "set" and "value" not in change):
            raise ValueError("修改操作应为 set（含 value）或 remove")
        value = change.get("value")
        if not entry and path == ["format_version"] and action == "set" and document.record.kind in BODY_KEYS:
            if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", value):
                raise ValueError("format_version 应为格式版本字符串，例如 1.20.50")
        target = (entry, *path) if entry is not None else tuple(path)
        parent, key = target[:-1], target[-1]
        try:
            container = document.node(parent)
            if isinstance(container, list) and type(key) is int and key < len(container):
                if action == "set":
                    document.source = document.replace(target, value)
                else:
                    del container[key]
                    document.source = document.replace(parent, container)
            elif isinstance(container, dict) and isinstance(key, str):
                if action == "set" and key in container:
                    document.source = document.replace(target, value)
                else:
                    if action == "remove":
                        del container[key]
                    else:
                        container[key] = value
                    document.source = document.replace(parent, container)
            else:
                raise ValueError("目标必须是对象字段或现有数组项")
        except (KeyError, IndexError, TypeError) as error:
            raise ValueError(f"配置中找不到字段路径 {path}") from error
    document.validated_bytes()


def block_entry(record, kind, entry):
    if not is_block_registry(record, kind) or not isinstance(entry, str) or not IDENTIFIER.fullmatch(entry):
        raise ValueError("entry 仅接受资源包 blocks.json 中的方块标识")
    return replace(record, kind="方块", entry=(entry,))


def update_config(project, path, kind, changes, revision=None, entry=None):
    detected, category, record = get_config(project, path, kind)
    if record.path.suffix.lower() not in (".json", ".jsonc"):
        raise ValueError("按字段修改适用于 JSON 配置")
    document = Document(block_entry(record, detected, entry) if entry is not None else record)
    check_revision(revision, document.original)
    edit_config_fields(document, changes, entry)
    changed = document.modified
    document.save()
    return {"path": path, "kind": detected, "category": category, "changed": changed,
            "revision": sha256(document.original).hexdigest()}


def delete_config(project, path, kind=None, revision=None, entry=None):
    detected, category, record = get_config(project, path, kind)
    if detected == "manifest":
        raise ValueError("模组包清单属于包本身，请在作品管理中处理整个模组包")
    result = {"path": path, "kind": detected, "category": category, "recycled": entry is None}
    if entry is None:
        if revision is not None:
            check_revision(revision, record.path.read_bytes())
        _check_target(record.root, record.path)
        recycle_path(record.path)
    else:
        block_entry(record, detected, entry)
        document = Document(record)
        check_revision(revision, document.original)
        edit_config_fields(document, [{"path": [entry], "op": "remove"}])
        document.save()
        result.update(entry=entry, revision=sha256(document.original).hexdigest())
    return result


def copy_config(project, path, filename=None, kind=None, identifier=None, revision=None, entry=None):
    detected, category, record = get_config(project, path, kind)
    if record.path.suffix.lower() not in (".json", ".jsonc", ".lang", ".py") or detected == "manifest":
        raise ValueError("请在作品管理中复制完整模组包，或选择可复制的配置文件")
    document = Document(record)
    check_revision(revision, document.original)
    if entry is not None:
        block_entry(record, detected, entry)
        block_entry(record, detected, identifier)
        root = document.parse()
        if entry not in root or identifier in root:
            raise ValueError("找不到源方块配置，或新标识已存在")
        edit_config_fields(document, [{"path": [identifier], "value": root[entry]}])
        document.save()
        return {"path": path, "entry": identifier, "kind": detected}

    if not isinstance(filename, str) or not filename or filename != Path(filename).name or os.path.isreserved(filename):
        raise ValueError("请输入无目录部分的新文件名")
    target = record.path.with_name(filename)
    if target.suffix.lower() != record.path.suffix.lower() or target.name.startswith("."):
        raise ValueError("复制的配置应使用相同后缀的文件名")
    if is_block_registry(record, detected):
        raise ValueError("请指定 blocks.json 中要复制的方块标识")
    if record.kind in BODY_KEYS or category == "界面":
        if category == "界面":
            if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_]+", identifier):
                raise ValueError("复制界面需设置新的命名空间")
            fields = ["namespace"]
        else:
            if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
                raise ValueError(f"复制{category}需设置新的标识符")
            data = document.parse()
            parent = next((key for key in BODY_KEYS[record.kind] if isinstance(data.get(key), dict)), None)
            if parent is None:
                raise ValueError("找不到对应类型的配置对象")
            fields = [parent, "description", "identifier"]
        edit_config_fields(document, [{"path": fields, "value": identifier}])
    copied = Document(replace(record, path=target), initial=document.source)
    copied.encoding = document.encoding
    copied.save()
    return {"path": target.relative_to(record.root).as_posix(), "kind": detected,
            "revision": sha256(copied.original).hexdigest()}


def project_text(project, path, offset=0, limit=None, position=None):
    if type(offset) is not int or offset < 0 or (limit is not None and (type(limit) is not int or limit < 1)):
        raise ValueError("文本范围无效")
    kind, category, document = open_project_file(project, path, position)
    if kind == "structure":
        text, format_ = document.text, "snbt"
    else:
        text = document.source
        format_ = "python" if category == PYTHON else ("text" if document.record.path.suffix.lower() in TEXT_KINDS else "json")
    if limit is None:
        limit = len(text)
    result = {"path": path, "kind": kind, "category": category, "format": format_, "revision": sha256(document.original).hexdigest(),
              "offset": offset, "length": len(text), "text": text[offset:offset + limit]}
    if position is not None:
        result.update(position=document.position, block=document.block_name)
    return result


def write_project_text(project, path, new, revision=None, find=None, position=None):
    if not isinstance(new, str):
        raise ValueError("text 应为文本")
    kind, category, document = open_project_file(project, path, position)
    previous = document.text if kind == "structure" else document.source
    check_revision(revision, document.original)
    if find is not None:
        if not isinstance(find, str) or not find or previous.count(find) != 1:
            raise ValueError("要替换的原文必须在文件中唯一出现")
        new = previous.replace(find, new, 1)
    if kind == "structure":
        changed = document.save(new)
    else:
        if kind in ("ui", "sounds", "manifest", "materials") or (kind == "blocks" and document.record.kind == "其他 JSON"):
            data, _ = parse_jsonc(new)
            if not isinstance(data, dict):
                raise ValueError(f"{category} 配置的根节点应为对象")
        document.source = new
        changed = new != previous
        document.save()
    result = {"path": path, "kind": kind, "category": category, "changed": changed}
    if position is not None:
        result["position"] = document.position
    return result
