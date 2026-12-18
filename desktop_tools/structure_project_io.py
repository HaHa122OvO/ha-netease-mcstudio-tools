"""Path, revision checks and typed JSON I/O for Bedrock structures."""
from hashlib import sha256
import json
import os
from pathlib import Path

from desktop_tools.project_files import file_category, root_path
from mod_editor.documents import _check_target, _pack_roots, linked
from structure_preview.json_nbt import json_to_nbt, nbt_to_json
from structure_preview.nbt import decode_structure, file_bytes, root_tag
from structure_preview.snbt import BlockEntitySource, StructureSource, encode_document, write_structure


def project_path(project, relative):
    if not isinstance(relative,str) or not relative or ":" in relative:
        raise ValueError("请使用作品目录下的相对文件路径")
    requested = Path(relative)
    if requested.is_absolute() or requested.anchor or ".." in requested.parts:
        raise ValueError("请使用作品目录下的相对文件路径")
    root = root_path(project)
    target = root/requested
    _check_target(root,target)
    return root,target


def structure_path(project, relative):
    root,target = project_path(project,relative)
    if not any(target.is_relative_to(pack) and file_category(target.relative_to(pack),side)=="结构"
               for pack,side in _pack_roots(root)):
        raise ValueError("请选择行为包 structures 目录下的 .mcstructure 文件")
    return root,target


def check_revision(revision, original):
    if revision is not None and revision != sha256(original).hexdigest():
        raise ValueError("文件已变化，请重新读取后再编辑")


def open_structure_json(project, path, position):
    _, target = structure_path(project, path)
    if not target.is_file():
        raise ValueError("结构文件不存在")
    if position is None:
        return StructureSource.open(target, render=False)
    return BlockEntitySource.open(target, position, render=False)



def read_structure_json(project, path, position=None, offset=None, limit=None):
    document = open_structure_json(project, path, position)
    result = {"path": path, "format": "json", "revision": sha256(document.original).hexdigest()}
    if position is None:
        data = nbt_to_json(document.root)
        result["root_name"] = document.name
    else:
        data = nbt_to_json(document.data)
        result.update(position=document.position, block=document.block_name)
    if offset is None and limit is None:
        result["data"] = data
    else:
        offset = 0 if offset is None else offset
        limit = 32768 if limit is None else limit
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 262144:
            raise ValueError("offset 应为非负整数，limit 应为 1 到 262144")
        text = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)
        result.update(offset=offset, length=len(text), text=text[offset:offset + limit])
    return result


def preview_structure_json(project, path, data, revision=None, position=None):
    document = open_structure_json(project,path,position)
    check_revision(revision,document.original)
    value = json_to_nbt(data)
    from structure_preview.operations import revision as digest
    if position is None:
        decode_structure(root_tag(encode_document(document.name,value,None,document.tail))[1])
    else:
        encode_document("",value,None,b"")
    return {"path":path,"format":"json","changed":False,"dry_run":True,"revision":digest(document)}


def write_structure_json(project, path, data, revision=None, position=None):
    document = open_structure_json(project, path, position)
    check_revision(revision, document.original)
    changed = document.save_root(json_to_nbt(data))
    revision = sha256(file_bytes(document.path) if changed else document.original).hexdigest()
    result = {"path": path, "format": "json", "changed": changed, "revision": revision}
    if position is not None:
        result["position"] = document.position
    return result


def create_structure_json(project, path, data, root_name=""):
    root, target = structure_path(project, path)
    if any(os.path.isreserved(part) for part in target.relative_to(root).parts):
        raise ValueError("结构路径包含 Windows 保留名称")
    if not isinstance(root_name, str):
        raise ValueError("root_name 应为字符串")
    plain = encode_document(root_name, json_to_nbt(data), None, b"")
    decode_structure(root_tag(plain)[1])
    target.parent.mkdir(parents=True, exist_ok=True)
    write_structure(target, None, plain, check_target=lambda: _check_target(root, target))
    return {"path": path, "format": "json", "created": True, "revision": sha256(plain).hexdigest()}
