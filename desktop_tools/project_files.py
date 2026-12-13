"命令行与本机 MCP 共享的作品文件编辑入口。"
from collections import Counter
from hashlib import sha256
from pathlib import Path

from json_ui_editor.model import safe_files
from mod_editor.documents import (Configuration, Document, PYTHON, TEXT_KINDS, TYPES, _check_target, _pack_roots,
                                  config_role, json_category, linked, parse_jsonc)
from structure_preview.snbt import BlockEntitySource, StructureSource

FILE_SUFFIXES = {".json", ".jsonc", ".py", ".mcstructure", ".material", *TEXT_KINDS}
CATEGORIES = {
    "structure": "结构", "ui": "界面", "modconfigs": "ModAPI 配置", "sounds": "声音",
    "entities": "实体", "items": "物品", "blocks": "方块", "books": "书本", "commands": "自定义命令",
    "effects": "状态效果", "item_tabs": "物品分页", "python": PYTHON, "functions": "函数", "languages": "语言文件",
    "molang": "Molang 脚本", "shaders": "着色器", "materials": "渲染材质", "manifest": "模组清单", "json": "其他 JSON",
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
        return TEXT_KINDS[suffix]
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
    if kind is not None and (not isinstance(kind, str) or kind not in CATEGORIES and kind not in CATEGORY_KINDS):
        raise ValueError("未知文件分类，请先调用 list_project_file_categories")
    files = []
    for pack, side in _pack_roots(root):
        for path in safe_files(pack, FILE_SUFFIXES):
            category = file_category(path.relative_to(pack), side)
            if category is None:
                continue
            key = CATEGORY_KINDS[category]
            if kind is None or kind in (key, category):
                files.append({"path": path.relative_to(root).as_posix(), "kind": key, "category": category, "pack": side})
    return files


def list_project_file_categories(project):
    entries = list_project_files(project)
    counts = Counter((entry["kind"], entry["category"]) for entry in entries)
    return [{"kind": kind, "category": category, "count": count}
            for (kind, category), count in sorted(counts.items())]


def open_project_file(project, relative, position=None):
    if not isinstance(relative, str) or not relative or ":" in relative:
        raise ValueError("请使用作品目录下的相对文件路径")
    requested = Path(relative)
    if requested.is_absolute() or requested.anchor or ".." in requested.parts:
        raise ValueError("请使用作品目录下的相对文件路径")
    root = root_path(project)
    path = root / requested
    _check_target(root, path)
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
        if kind == "structure":
            source = StructureSource.open(path) if position is None else BlockEntitySource.open(path, position)
            return kind, category, source
        if position is not None:
            raise ValueError("只有结构文件可以按坐标编辑方块实体")
        # blocks.json is the resource-pack registry, rather than one behavior definition.
        document_kind = "其他 JSON" if relative_to_pack.as_posix().lower() == "blocks.json" else category
        record = Configuration(path, pack, root, document_kind, config_role(relative_to_pack, category, side), path.stem)
        return kind, category, Document(record)
    raise ValueError("文件须属于当前作品的行为包或资源包，并且是可编辑的游戏文件")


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
    if revision is not None and (not isinstance(revision, str) or revision != sha256(document.original).hexdigest()):
        raise ValueError("文件已变化，请重新读取后再编辑")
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
