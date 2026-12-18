"""Shared project operations for the structure MCP and command line."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from itertools import islice, product
from math import prod
from pathlib import Path
from threading import RLock
import json
import re

from .structure_project_io import (check_revision, create_structure_json, open_structure_json, project_path,
                            read_structure_json, write_structure_json)
from .project_file_backup import backup_project_file, restore_project_file
from structure_preview.json_nbt import json_to_nbt, nbt_to_json
from structure_preview.nbt import NbtList, root_tag, decode_structure
from structure_preview.operations import (AIR, AXES, StructureEdit, blank_root, block_id, dimensions,
                                          revision, validate_document, vector)
from structure_preview.placement import (Orientation, add_entity_positions, apply_blocks, blank_like, empty,
                                         matches, parse_mask, reshape, transform_region)
from structure_preview.snbt import encode_document, write_structure


WRITE_LOCK = RLock()
PAGE_SIZE = 512
MAX_PAGE = 4096


def number(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} 应为 {low} 到 {high} 的整数")
    return value


def boolean(args, key, default=False):
    value = args.get(key, default)
    if type(value) is not bool:
        raise ValueError(f"{key} 应为布尔值")
    return value


def open_edit(project, path):
    document = open_structure_json(project, path, None)
    return document, StructureEdit(document.root)


def create(project, args):
    data = args.get("data")
    if data is None:
        data = nbt_to_json(blank_root(dimensions(args.get("size")), args.get("fill", "minecraft:air"),
                                      args.get("origin", (0, 0, 0)), args.get("states")))
    elif "size" in args:
        raise ValueError("data 与 size 只能选择其中一种")
    return create_structure_json(project, args.get("path"), data, args.get("root_name", ""))


def save(document, edit, args):
    check_revision(args.get("revision"), document.original)
    validation = validate_document(edit) if boolean(args, "validate", True) else {"valid": True}
    if not validation["valid"]:
        raise ValueError(json.dumps(validation, ensure_ascii=False))
    if boolean(args, "dry_run"):
        return {"changed": False, "dry_run": True, "validation": validation, "revision": revision(document)}
    changed = document.save_root(edit.root)
    return {"changed": changed, "revision": sha256(document.path.read_bytes()).hexdigest() if changed else revision(document)}


def info(project, args):
    document, edit = open_edit(project, args.get("path"))
    return {"path": args["path"], "revision": revision(document), **edit.info(len(document.original))}


def palette(project, args):
    document, edit = open_edit(project, args.get("path"))
    return {"path": args["path"], "revision": revision(document), "palette": edit.palette_stats()}


def validate(project, args):
    try:
        document, edit = open_edit(project, args.get("path"))
    except (OSError, ValueError, KeyError, EOFError, TypeError) as error:
        return {"valid": False, "errors": [{"type": "nbt", "reason": str(error)}], "warnings": []}
    checks = args.get("checks", {})
    if not isinstance(checks, dict) or any(type(value) is not bool for value in checks.values()):
        raise ValueError("checks 应为选项名到布尔值的对象")
    catalog = None
    if any(checks.get(key, key == "check_custom_blocks") for key in (
        "check_custom_blocks", "check_model_bounds", "check_collisions"
    )):
        from structure_preview.models import project_models
        catalog = project_models(Path(project.folder))
    registered = (set(catalog.blocks) | set(catalog.registry)) if catalog and checks.get("check_custom_blocks", True) else None
    result = validate_document(edit, checks=checks, custom_blocks=registered,
                               floating=checks.get("check_floating_blocks", False),
                               limit=number(args.get("limit", 100), "limit", 1, 1000))
    result.update(path=args["path"], revision=revision(document))
    if result["valid"]:
        result["statistics"] = edit.info(len(document.original))
        if any(checks.get(key, False) for key in ("check_accessibility","check_collisions","check_model_bounds")):
            from structure_preview.inspection import Occupancy
            routes = args.get("routes", [])
            if not isinstance(routes,list) or len(routes)>32:
                raise ValueError("routes 应为包含至多 32 对起点和终点的数组")
            errors, warnings = Occupancy(edit,catalog).inspect(checks,args.get("limit",100),routes)
            result["errors"].extend(errors)
            result["warnings"].extend(warnings)
            result["valid"] = not errors
    return result


def region(project, args, *, only_matches=False):
    document, edit = open_edit(project, args.get("path"))
    low, high = edit.region(args.get("from"), args.get("to"))
    size = tuple(b-a+1 for a, b in zip(low, high))
    offsets = args.get("offset", 0)
    offset = number(offsets, "offset", 0, prod(size))
    limit = number(args.get("limit", PAGE_SIZE), "limit", 1, MAX_PAGE)
    layer = number(args.get("layer", 0), "layer", 0, 1)
    wanted = parse_mask(args.get("filter"))
    skip_air = boolean(args, "ignore_air", only_matches)
    compact = boolean(args, "compact")
    with_nbt = boolean(args, "block_entities")
    points = islice(edit.points(low, high), offset, None)
    found, used, scanned = [], set(), offset
    # Offset counts visited coordinates, keeping filtered pagination stable.
    for point in points:
        scanned += 1
        index = edit.index(point)
        entry = edit.entry(index, layer)
        if (skip_air and empty(entry)) or not matches(entry, *wanted):
            continue
        if compact:
            palette_index = edit.layers[layer][index] if layer < len(edit.layers) else -1
            used.add(palette_index)
            found.append([*point, palette_index])
        else:
            value = {"position": point, "block": block_id(entry["name"]) if entry else None}
            if entry and not only_matches:
                value["states"] = nbt_to_json(entry.get("states", {}))
            if with_nbt and layer == 0 and (row := edit.positions.get(str(index))) and "block_entity_data" in row:
                value["block_entity_data"] = nbt_to_json(row["block_entity_data"])
            found.append(value)
        if len(found) == limit:
            break
    result = {"path": args["path"], "revision": revision(document), "from": low, "to": high, "layer": layer,
              "offset": offset, "next_offset": scanned if scanned < prod(size) else None,
              "coordinates" if only_matches and not compact else "blocks": found}
    if compact:
        result["columns"] = ["x", "y", "z", "palette_index"]
        result["palette"] = {index: nbt_to_json(edit.palette[index]) for index in sorted(used) if index >= 0}
    return result


def slice_read(project, args):
    document, edit = open_edit(project, args.get("path"))
    axis = args.get("axis", "y")
    if axis not in AXES:
        raise ValueError("axis 应为 x、y 或 z")
    fixed = AXES.index(axis)
    coordinate = number(args.get("coordinate"), "coordinate", 0, edit.size[fixed]-1)
    low, high = map(list, edit.region(args.get("from"), args.get("to")))
    if not low[fixed] <= coordinate <= high[fixed]:
        raise ValueError("切片坐标超出所选区域")
    low[fixed] = high[fixed] = coordinate
    mode = args.get("format", "array")
    if mode == "png":
        from .structure_images import render_file
        return render_file(project, {**args, "from": low, "to": high,
                                     "view": {"x": "left", "y": "top", "z": "front"}[axis]}, document, edit)
    if mode not in ("array", "text"):
        raise ValueError("format 应为 array、text 或 png")
    horizontal, vertical = [i for i in range(3) if i != fixed]
    if fixed != 1:
        horizontal, vertical = vertical, horizontal
    width = high[horizontal]-low[horizontal]+1
    depth = high[vertical]-low[vertical]+1
    rows = []
    start = number(args.get("offset", 0), "offset", 0, depth)
    limit = number(args.get("limit", min(depth, max(1, MAX_PAGE // width))), "limit", 1, MAX_PAGE)
    if min(depth-start, limit)*width > 65536:
        raise ValueError("切片数据过大，请缩小区域或降低行数 limit")
    layer = number(args.get("layer", 0), "layer", 0, 1)
    symbols = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    legend = {}
    for row in range(start, min(depth, start+limit)):
        values = []
        for col in range(width):
            p = low.copy()
            p[horizontal] += col
            p[vertical] = low[vertical]+row if fixed == 1 else high[vertical]-row
            entry = edit.entry(edit.index(p), layer)
            name = block_id(entry["name"]) if entry else None
            if mode == "text":
                if empty(entry):
                    name = "."
                elif name in legend:
                    name = legend[name]
                elif len(legend) < len(symbols):
                    legend[name] = name = symbols[len(legend)]
                else:
                    raise ValueError("字符切片方块种类过多，请使用 array 或 png")
            values.append(name)
        rows.append("".join(values) if mode == "text" else values)
    result = {"path": args["path"], "revision": revision(document), "axis": axis, "coordinate": coordinate,
              "columns": AXES[horizontal], "rows_axis": AXES[vertical], "from": low, "to": high,
              "offset": start, "next_offset": start+len(rows) if start+len(rows) < depth else None, "rows": rows}
    if mode == "text":
        result["legend"] = {".": "air", **{symbol: name for name, symbol in legend.items()}}
    return result


def edit_blocks(project, args):
    document, edit = open_edit(project, args.get("path"))
    check_revision(args.get("revision"), document.original)
    if not boolean(args, "atomic", True):
        raise ValueError("批量编辑使用原子保存，atomic 应为 true")
    tally = apply_blocks(edit, args.get("operations"))
    return {"path": args["path"], "operations": tally, **save(document, edit, args)}


def write(project, args):
    if "operations" in args:
        if "data" in args or "position" in args:
            raise ValueError("operations 不能与 data 或 position 同时使用")
        return edit_blocks(project, args)
    if boolean(args, "dry_run"):
        from .structure_project_io import preview_structure_json
        return preview_structure_json(project,args.get("path"),args.get("data"),args.get("revision"),args.get("position"))
    return write_structure_json(project, args.get("path"), args.get("data"), args.get("revision"), args.get("position"))


def edit_block_entities(project, args):
    document, edit = open_edit(project, args.get("path"))
    ops = args.get("operations")
    if not isinstance(ops, list) or not ops:
        raise ValueError("operations 应为非空操作数组")
    for i, op in enumerate(ops):
        try:
            index = edit.index(op["position"])
            mode = op.get("type", "set")
            if mode == "remove":
                edit.set_block_entity(index, None)
            elif mode in ("set", "merge"):
                value = json_to_nbt(op["data"])
                if mode == "merge":
                    value = {**edit.positions.get(str(index), {}).get("block_entity_data", {}), **value}
                edit.set_block_entity(index, value)
            else:
                raise ValueError("type 应为 set、merge 或 remove")
        except (TypeError, ValueError, KeyError) as error:
            raise ValueError(f"operations[{i}]：{error}") from error
    return {"path": args["path"], "edited": len(ops), **save(document, edit, args)}


def edit_entities(project, args):
    document, edit = open_edit(project, args.get("path"))
    ops = args.get("operations")
    if not isinstance(ops, list) or not ops:
        raise ValueError("operations 应为非空操作数组")
    for i, op in enumerate(ops):
        try:
            mode = op["type"]
            if mode == "add":
                entity = json_to_nbt(op["data"])
                if not isinstance(entity.get("identifier", entity.get("id")), str):
                    raise ValueError("实体 NBT 需要 identifier")
                if "entities" not in edit.root["structure"] or edit.root["structure"]["entities"].member != 10:
                    edit.root["structure"]["entities"] = NbtList(10, edit.entities)
                edit.entities.append(entity)
            elif mode in ("modify", "remove"):
                index = number(op["index"], "index", 0, len(edit.entities)-1)
                if mode == "remove":
                    edit.entities.pop(index)
                else:
                    edit.entities[index].update(json_to_nbt(op["data"]))
            else:
                raise ValueError("type 应为 add、modify 或 remove")
        except (TypeError, ValueError, KeyError) as error:
            raise ValueError(f"operations[{i}]：{error}") from error
    return {"path": args["path"], "entities": len(edit.entities), **save(document, edit, args)}


def replace_palette(project, args):
    document, edit = open_edit(project, args.get("path"))
    replacements = args.get("replacements")
    if not isinstance(replacements, list) or not replacements:
        raise ValueError("replacements 应为非空数组")
    updated = 0
    for palette in edit.palettes:
        entries = palette["block_palette"].values
        for index, entry in enumerate(entries):
            for rule in replacements:
                source = parse_mask(rule["source"])
                if not matches(entry, *source):
                    continue
                new = deepcopy(entry)
                new["name"] = block_id(rule["target"])
                if "states" in rule:
                    new["states"] = palette_entry(new["name"], rule["states"])["states"]
                elif not boolean(rule, "keep_states", True):
                    new["states"] = {}
                entries[index] = new
                updated += 1
                break
    return {"path": args["path"], "palette_entries": updated, **save(document, edit, args)}


def deliver(project, args, document, output):
    destination = args.get("output")
    if destination is None:
        return {"path": args["path"], "size": output.size, **save(document, output, args)}
    check_revision(args.get("revision"), document.original)
    if boolean(args, "dry_run"):
        return {"path": destination, "size": output.size, "dry_run": True}
    return {"size": output.size, **create_structure_json(project, destination, nbt_to_json(output.root), document.name)}


def transform(project, args):
    document, source = open_edit(project, args.get("path"))
    direction = Orientation(args.get("rotation", 0), args.get("mirror"))
    extent = (source.size[2], source.size[1], source.size[0]) if direction.turns % 2 else source.size
    offset = vector(args.get("offset", (0,0,0)), "平移量")
    origin = vector(tuple(a+b for a,b in zip(source.origin, offset)), "变换后的原点")
    result = reshape(source, extent, None, None, (0,0,0), direction, origin)
    return deliver(project, args, document, result)


def resize(project, args):
    document, source = open_edit(project, args.get("path"))
    size = dimensions(args.get("size"))
    anchor = args.get("anchor", "min")
    if anchor not in ("min", "center", "max"):
        raise ValueError("anchor 应为 min、center 或 max")
    offset = tuple(0 if anchor == "min" else (b-a)//2 if anchor == "center" else b-a
                   for a,b in zip(source.size, size))
    offset = vector(args.get("offset", offset))
    low = tuple(max(0, -v) for v in offset)
    high = tuple(min(a-1,b-1-d) for a,b,d in zip(source.size,size,offset))
    origin = tuple(a-b for a,b in zip(source.origin,offset))
    fill = args.get("fill", "minecraft:air")
    if any(a>b for a,b in zip(low, high)):
        output = blank_like(source, size, origin, fill)
    else:
        output = reshape(source, size, low, high, tuple(a+b for a,b in zip(low, offset)), origin=origin, fill=fill)
    return deliver(project, args, document, output)


def transfer(project, args, *, moving=False):
    document, source = open_edit(project, args.get("path"))
    other = args.get("target_path", args["path"])
    _, spath = project_path(project, args["path"])
    _, tpath = project_path(project, other)
    target_document, target = (document, source) if spath.resolve() == tpath.resolve() else open_edit(project, other)
    if moving and target is not source:
        raise ValueError("跨文件移动请先复制并核对目标，再清除原区域。move_structure_region 支持同文件移动")
    check_revision(args.get("revision"), source_bytes := document.original)
    target_args = {**args, "revision": args.get("target_revision") if target is not source else args.get("revision")}
    check_revision(target_args["revision"], target_document.original)
    count = transform_region(source, target, args, moving=moving)
    if boolean(args, "include_entities", True):
        direction = Orientation(args.get("rotation", 0), args.get("mirror"))
        low, high = source.region(args.get("from"), args.get("to"))
        add_entity_positions(source, target, low, high, vector(args.get("destination", low)), direction, remove=moving)
    if document.path.read_bytes() != source_bytes:
        raise ValueError("源文件在复制期间已改变")
    return {"path": other, "copied": count, **save(target_document, target, target_args)}


def combine(project, args, *, overlap=False):
    sources = args.get("structures")
    if not isinstance(sources, list) or not 1 <= len(sources) <= 64:
        raise ValueError("structures 应包含 1 到 64 个结构")
    placements = [(open_edit(project, item["path"])[1], vector(item.get("offset", (0,0,0)), "摆放偏移"))
                  for item in sources]
    low = tuple(min(offset[i] for _, offset in placements) for i in range(3))
    high = tuple(max(offset[i]+edit.size[i] for edit, offset in placements) for i in range(3))
    output = blank_like(placements[0][0], tuple(b-a for a,b in zip(low,high)), low)
    collisions = 0
    for edit, offset in placements:
        target = tuple(o-l for o,l in zip(offset,low))
        if overlap:
            for point in edit.points():
                if any(not empty(edit.entry(edit.index(point), l)) for l in range(len(edit.layers))):
                    dest = output.index(tuple(a+b for a,b in zip(point,target)))
                    collisions += int(any(not empty(output.entry(dest,l)) for l in range(len(output.layers))))
        transform_region(edit, output, {"destination": target, "ignore_air": True})
        add_entity_positions(edit, output, (0,0,0), tuple(n-1 for n in edit.size), target, Orientation())
    return output, collisions


def merge(project, args):
    output, collisions = combine(project, args, overlap=boolean(args, "check_overlap"))
    metadata = {"size": output.size, "overlaps": collisions}
    if boolean(args, "dry_run"):
        return {**metadata, "dry_run": True}
    return {**metadata, **create_structure_json(project, args.get("output"), nbt_to_json(output.root))}


def split(project, args):
    document, edit = open_edit(project, args.get("path"))
    check_revision(args.get("revision"), document.original)
    size = dimensions(args.get("size"))
    starts = list(islice(product(*(range(0,n,s) for n,s in zip(edit.size,size))), 129))
    if len(starts) > 128:
        raise ValueError("单次拆分最多生成 128 个结构")
    prefix = args.get("output_prefix")
    if not isinstance(prefix, str) or not prefix:
        raise ValueError("需要 output_prefix，例：行为包/structures/ha/tile")
    names = [f"{prefix}_{x}_{y}_{z}.mcstructure" for x,y,z in starts]
    for name in names:
        if project_path(project, name)[1].exists():
            raise ValueError(f"拆分目标已存在：{name}")
    if boolean(args, "dry_run"):
        return {"paths": names, "dry_run": True}
    created = []
    try:
        for start, name in zip(starts,names):
            extent = tuple(min(s,n-a) for a,s,n in zip(start,size,edit.size))
            far = tuple(a+s-1 for a,s in zip(start,extent))
            origin = tuple(a+b for a,b in zip(start,edit.origin))
            tile = reshape(edit, extent, start, far, (0,0,0), origin=origin)
            created.append(create_structure_json(project, name, nbt_to_json(tile.root), document.name))
    except Exception:
        for result in reversed(created):
            target = project_path(project, result["path"])[1]
            if sha256(target.read_bytes()).hexdigest() == result["revision"]:
                target.unlink()
        raise
    return {"paths": names, "created": len(created)}


def compare(project, args):
    a_doc, a = open_edit(project, args.get("path"))
    b_doc, b = open_edit(project, args.get("other_path"))
    limit = number(args.get("limit", 100), "limit", 1, 10000)
    changes, counts = [], Counter()
    from structure_preview.operations import palette_key
    palettes = [[palette_key(entry) for entry in edit.palette] for edit in (a,b)]
    for position in product(*(range(min(x,y)) for x,y in zip(a.size,b.size))):
        i, j = a.index(position), b.index(position)
        diffs = []
        for layer in (0,1):
            x, y = (edit.layers[layer][index] if layer < len(edit.layers) else -1
                    for edit,index in ((a,i),(b,j)))
            left = palettes[0][x] if x >= 0 else None
            right = palettes[1][y] if y >= 0 else None
            if left != right:
                diffs.append(f"layer_{layer}")
        if a.positions.get(str(i)) != b.positions.get(str(j)):
            diffs.append("block_entity")
        if diffs:
            counts.update(diffs)
            if len(changes) < limit:
                changes.append({"position": position, "changes": diffs})
    intersection = prod(min(x,y) for x,y in zip(a.size,b.size))
    return {"path": args["path"], "other_path": args["other_path"], "revisions": [revision(a_doc), revision(b_doc)],
            "sizes": [a.size,b.size], "origins": [a.origin,b.origin], "outside_overlap": [a.volume-intersection,b.volume-intersection],
            "change_counts": dict(counts), "changes": changes, "entities_changed": a.entities != b.entities,
            "entity_counts": [len(a.entities),len(b.entities)]}


def backup(project, args):
    open_structure_json(project, args.get("path"), None)
    result = backup_project_file(project, args["path"], args.get("revision"))
    return {**result, "backup_id": result["id"]}


def restore(project, args):
    backup_id = args.get("backup_id")
    preview = restore_project_file(project, backup_id, args.get("revision"), dry_run=True)
    if not preview["path"].lower().endswith(".mcstructure"):
        raise ValueError("备份不是结构文件，请使用通用还原工具")
    return preview if boolean(args, "dry_run") else restore_project_file(project, backup_id, args.get("revision"))
