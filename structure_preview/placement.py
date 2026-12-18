"""Voxel placement and affine transforms for .mcstructure files."""
from collections import Counter
from copy import deepcopy
from itertools import product
from math import prod
from random import Random

from .json_nbt import json_to_nbt
from .nbt import NbtList, NbtTag
from .operations import (AIR, StructureEdit, blank_root, block_id, dimensions, elements, optional_world_coordinates,
                         palette_entry, point_index, state_compound, tag_value, vector)


def matches(entry, block=None, states=None):
    if block is not None and (entry is None or block_id(entry["name"]) != block):
        return False
    return not states or (entry is not None and all(
        key in entry.get("states", {}) and tag_value(entry["states"][key]) == tag_value(value)
        for key, value in states.items()
    ))


def empty(entry):
    return entry is None or block_id(entry["name"]) in AIR


def line(start, end):
    length = max(abs(b - a) for a, b in zip(start, end))
    if not length:
        yield start
        return
    for step in range(length + 1):
        yield tuple(a + round((b-a)*step/length) for a, b in zip(start, end))


def shape_points(edit, mode, args):
    if mode == "set":
        yield vector(args.get("position"))
        return
    if mode == "set_many":
        points = args.get("positions")
        if not isinstance(points, list) or not points or len(points) > edit.volume:
            raise ValueError("positions 应为非空坐标数组，且数量不得超过结构体积")
        yield from map(vector, points)
        return
    if args.get("from") is None or args.get("to") is None:
        raise ValueError(f"{mode} 需要 from 和 to 坐标")
    low, high = edit.region(args["from"], args["to"])
    if mode == "line":
        yield from line(vector(args["from"]), vector(args["to"]))
        return
    if mode not in {"fill", "clear", "replace", "hollow", "outline", "wall", "circle", "ellipse", "sphere",
                    "cylinder", "arch", "roof", "stairs", "scatter", "gradient"}:
        raise ValueError(f"未知方块操作 {mode}")
    center = tuple((a + b) / 2 for a, b in zip(low, high))
    radius = tuple((b - a + 1) / 2 for a, b in zip(low, high))
    axis = args.get("axis", "x")
    if axis not in ("x", "z"):
        raise ValueError("axis 应为 x 或 z")
    horiz = 0 if axis == "x" else 2
    for point in edit.points(low, high):
        x, y, z = point
        edge = tuple(coord in (a, b) for coord, a, b in zip(point, low, high))
        distances = tuple(((pos - mid) / r) ** 2 for pos, mid, r in zip(point, center, radius))
        if mode == "hollow":
            yield point  # The caller fills the shell and clears the interior.
            continue
        if mode == "outline" and sum(edge) < 2 or mode == "wall" and not (edge[0] or edge[2]):
            continue
        if mode in ("circle", "ellipse", "cylinder"):
            if mode == "circle":
                r = min(radius[0], radius[2])
                distance = ((x-center[0])/r)**2 + ((z-center[2])/r)**2
            else:
                distance = distances[0] + distances[2]
            if distance > 1 or (mode != "cylinder" and y != low[1]):
                continue
        if mode == "sphere":
            r = min(radius)
            if sum(((pos-mid)/r)**2 for pos, mid in zip(point, center)) > 1:
                continue
        if mode == "arch":
            if point[2-horiz] != low[2-horiz]:
                continue
            normal = distances[horiz] + ((y-low[1])/max(1, high[1]-low[1]))**2
            if normal > 1.05 or (normal < 0.56 and not edge[horiz]):
                continue
        if mode in ("stairs", "roof"):
            frac = (point[horiz]-low[horiz]) / max(1, high[horiz]-low[horiz])
            height = frac if mode == "stairs" else 1 - abs(2*frac-1)
            if y != low[1] + round(height*(high[1]-low[1])):
                continue
        yield point


def apply_blocks(edit, operations):
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations 应为非空操作数组")
    tally = Counter()
    for number, args in enumerate(operations):
        point = None
        try:
            if not isinstance(args, dict) or not isinstance(mode := args.get("type"), str):
                raise ValueError("操作需要 type 字段")
            if mode in ("copy", "move", "rotate", "mirror"):
                tally[mode] += transform_region(edit, edit, args, moving=mode in ("move", "rotate", "mirror"))
                continue
            chosen_layer = args.get("layer", 0)
            layer = edit.layer(chosen_layer)
            state = args.get("states", {})
            if "variant" in args:
                state = {**state, "variant": args["variant"]}
            data = json_to_nbt(args["block_entity_data"]) if "block_entity_data" in args else None
            mask = parse_mask(args.get("mask"))
            source = parse_mask(args.get("source")) if mode == "replace" else (None, None)
            target = args.get("target", args.get("block"))
            air_index = edit.intern(palette_entry("minecraft:air")) if chosen_layer == 0 and mode in ("clear", "hollow") else -1
            palette_ids = [air_index] if mode == "clear" else [
                edit.intern(palette_entry(name, state)) for name in
                (args.get("blocks", [target]) if mode == "gradient" else [target])
            ]
            if not palette_ids:
                raise ValueError("blocks 至少应包含一个方块标识")
            rng = Random(args.get("seed", 0))
            chance = args.get("chance", 0.5)
            if mode == "scatter" and (type(chance) not in (int, float) or not 0 <= chance <= 1):
                raise ValueError("chance 应在 0 到 1 之间")
            if mode in ("hollow", "gradient"):
                low, high = edit.region(args.get("from"), args.get("to"))
            for point in shape_points(edit, mode, args):
                index = edit.index(point)
                entry = edit.entry(index, chosen_layer)
                if not matches(entry, *mask) or not matches(entry, *source):
                    continue
                if (args.get("replace_air_only") and not empty(entry)) or (args.get("ignore_air") and empty(entry)):
                    continue
                if mode == "scatter" and rng.random() >= chance:
                    continue
                target_id = palette_ids[0]
                if mode == "hollow" and all(a < value < b for value, a, b in zip(point, low, high)):
                    target_id = air_index
                if mode == "gradient":
                    fraction = (point[1] - low[1]) / max(1, high[1] - low[1])
                    target_id = palette_ids[round(fraction * (len(palette_ids)-1))]
                changed = layer[index] != target_id or (data is not None and target_id >= 0)
                clearing = mode == "clear" or (mode == "hollow" and target_id == air_index)
                edit.set_block(index, target_id, chosen_layer, data if not clearing else None)
                if chosen_layer == 0 and clearing and len(edit.layers) > 1:
                    changed = changed or edit.layers[1][index] >= 0
                    edit.set_block(index, -1, 1)
                tally[mode] += int(changed)
        except (ValueError, TypeError, KeyError, OverflowError) as error:
            suffix = f"，坐标 {point}" if point is not None else ""
            raise ValueError(f"operations[{number}]{suffix}：{error}") from error
    return dict(tally)


def parse_mask(mask):
    if mask is None:
        return None, None
    if isinstance(mask, str):
        return block_id(mask), None
    if not isinstance(mask, dict):
        raise ValueError("方块筛选条件应为标识或包含 block 和 states 的对象")
    return (block_id(mask["block"]) if "block" in mask else None,
            state_compound(mask["states"]) if "states" in mask else None)


COMPASS = {"north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}
BY_VECTOR = {value: key for key, value in COMPASS.items()}
DIRECTION_STATES = {
    "facing_direction": ("down", "up", "north", "south", "west", "east"),
    "direction": ("south", "west", "north", "east"),
    "weirdo_direction": ("east", "west", "south", "north"),
}
RAILS = (("north", "south"), ("east", "west"), ("west", "east"), ("east", "west"),
         ("south", "north"), ("north", "south"), ("south", "east"), ("south", "west"),
         ("north", "west"), ("north", "east"))


class Orientation:
    def __init__(self, rotation=0, mirror=None):
        if type(rotation) is not int or rotation % 90:
            raise ValueError("rotation 只接受 90° 的整数倍")
        if mirror not in (None, "x", "z", "xz"):
            raise ValueError("mirror 应为 x、z 或 xz")
        self.turns = rotation // 90 % 4
        self.mirror = mirror or ""

    def vector(self, x, z):
        if "x" in self.mirror:
            x = -x
        if "z" in self.mirror:
            z = -z
        for _ in range(self.turns):
            x, z = -z, x
        return x, z

    def position(self, point, size, *, continuous=False):
        x, y, z = point
        vx, vz = self.vector(x, z)
        sx, _, sz = size
        extent = 0 if continuous else 1
        corners = (self.vector(i, k) for i, k in product((0, sx-extent), (0, sz-extent)))
        corners_x, corners_z = zip(*corners)
        return vx-min(corners_x), y, vz-min(corners_z)

    def direction(self, value):
        return BY_VECTOR[self.vector(*COMPASS[value])] if value in COMPASS else value

    def entry(self, entry):
        if not self.turns and not self.mirror:
            return entry
        result = deepcopy(entry)
        for key, state in result.get("states", {}).items():
            local = key.split(":")[-1]
            value = tag_value(state)
            new = value
            if isinstance(value, str):
                new = self.direction(value)
                if local in ("axis", "pillar_axis") and self.turns % 2 and value in ("x", "z"):
                    new = "x" if value == "z" else "z"
            elif local in DIRECTION_STATES and 0 <= value < len(DIRECTION_STATES[local]):
                options = DIRECTION_STATES[local]
                new = options.index(self.direction(options[value]))
            elif local == "rail_direction" and 0 <= value < len(RAILS):
                mapped = tuple(map(self.direction, RAILS[value]))
                candidates = range(2, 6) if 2 <= value <= 5 else (*range(2), *range(6, 10))
                new = next(i for i in candidates if (RAILS[i] == mapped if 2 <= value <= 5
                                                     else set(RAILS[i]) == set(mapped)))
            elif local == "ground_sign_direction" and 0 <= value <= 15:
                new = ((-value if "x" in self.mirror else value) + 4*self.turns) % 16
                if "z" in self.mirror:
                    new = (8-new+8*self.turns) % 16
            elif local in ("door_hinge_bit", "hinge_bit") and len(self.mirror) == 1 and value in (0, 1):
                new = 1-value
            if new != value:
                result["states"][key] = NbtTag(state.code, new) if isinstance(state, NbtTag) else new
        return result


def transform_region(source, target, args, *, moving=False):
    low, high = source.region(args.get("from"), args.get("to"))
    size = tuple(b-a+1 for a, b in zip(low, high))
    opts = Orientation(args.get("rotation", 90 if args.get("type") == "rotate" else 0),
                       args.get("mirror", "x" if args.get("type") == "mirror" else None))
    destination = vector(args.get("destination", low))
    target.index(destination)
    extent = (size[2], size[1], size[0]) if opts.turns % 2 else size
    target.index(tuple(a+b-1 for a, b in zip(destination, extent)))
    # Snapshot before clearing to support overlapping moves and copies.
    same = source is target
    layers = [array_copy(layer, source, low, high) for layer in source.layers] if same else source.layers
    if moving and not same:
        raise ValueError("移动必须在同一个结构内")
    existing = {key: dict(palette["block_position_data"]) if same else palette["block_position_data"]
                for key, palette in source.root["structure"]["palette"].items()}
    table = {}
    if moving:
        for p in source.points(low, high):
            src = source.index(p)
            if args.get("ignore_air", False) and all(empty(source.entry(src, layer)) for layer in range(len(layers))):
                continue
            air_index = source.intern(palette_entry("minecraft:air"))
            source.set_block(src, air_index, 0)
            if len(source.layers) > 1:
                source.set_block(src, -1, 1)
    updated = 0
    for local in product(*(range(n) for n in size)):
        src = source.index(tuple(a+b for a,b in zip(low, local)))
        layer_index = point_index(size, local) if same else src
        ids = tuple(layer[layer_index] for layer in layers)
        if args.get("ignore_air", False) and all(index < 0 or block_id(source.palette[index]["name"]) in AIR for index in ids):
            continue
        out = tuple(a+b for a,b in zip(destination, opts.position(local, size)))
        dst = target.index(out)
        for layer in range(max(len(ids), len(target.layers))):
            item = ids[layer] if layer < len(ids) else -1
            if item >= 0 and item not in table:
                original = opts.entry(source.palette[item])
                table[item] = intern_from(source, target, item, original, opts)
            target.set_block(dst, table[item] if item >= 0 else -1, layer)
        for name, palette in target.root["structure"]["palette"].items():
            position_data = palette["block_position_data"]
            old = existing.get(name, existing["default"]).get(str(src))
            if old is None:
                position_data.pop(str(dst), None)
            else:
                row = deepcopy(old)
                optional_world_coordinates(row.get("block_entity_data"), out, target.origin)
                position_data[str(dst)] = row
        updated += 1
    return updated


def array_copy(layer, source, low, high):
    from array import array
    return array("i", (layer[source.index(p)] for p in source.points(low, high)))


def intern_from(source, target, index, entry, orientation):
    # Preserve alternate versions when copying a structure that defines them.
    names = target.root["structure"]["palette"]
    originals = source.root["structure"]["palette"]
    if len(names) == 1:
        return target.intern(entry)
    for name, palette in names.items():
        other = originals.get(name, originals["default"])
        alternative = orientation.entry(elements(other["block_palette"])[index])
        if name == "default":
            position = len(target.palette)
        elements(palette["block_palette"]).append(deepcopy(alternative))
    from .operations import palette_key
    target.lookup.setdefault(palette_key(entry), position)
    return position


def blank_like(source, size, origin, fill="minecraft:air"):
    root = blank_root(size, fill=fill, origin=origin)
    root["format_version"] = deepcopy(source.root["format_version"])
    for key, value in source.root.items():
        root.setdefault(key, deepcopy(value) if key not in root else root[key])
    original = source.root["structure"]
    output = root["structure"]
    for key in original.keys() - output.keys():
        output[key] = deepcopy(original[key])
    for name in original["palette"]:
        if name != "default":
            output["palette"][name] = deepcopy(output["palette"]["default"])
    return StructureEdit(root)


def add_entity_positions(source, target, low, high, destination, orientation, *, remove=False):
    size = tuple(b-a+1 for a,b in zip(low, high))
    entities = target.root["structure"]["entities"]
    if entities.member != 10:
        entities = target.root["structure"]["entities"] = NbtList(10, list(entities.values))
    active = []
    remaining = []
    for item in tuple(source.entities):
        pos = item.get("Pos")
        if not isinstance(pos, NbtList) or len(pos.values) != 3:
            remaining.append(item)
            continue
        local = tuple(tag_value(coord)-start for coord,start in zip(pos.values, source.origin))
        if not all(a <= coord < b+1 for a, b, coord in zip(low, high, local)):
            remaining.append(item)
            continue
        moved = deepcopy(item)
        relative = tuple(coord-a for coord,a in zip(local, low))
        changed = tuple(a+b+c for a,b,c in zip(
            orientation.position(relative, size, continuous=True), destination, target.origin
        ))
        from array import array
        moved["Pos"] = NbtList(pos.member, array(pos.values.typecode, changed))
        rotation = moved.get("Rotation")
        if isinstance(rotation, NbtList) and len(rotation.values) == 2:
            yaw = rotation.values[0]
            if "x" in orientation.mirror:
                yaw = -yaw
            if "z" in orientation.mirror:
                yaw = 180-yaw
            rotation.values[0] = (yaw + 90*orientation.turns + 180) % 360 - 180
        active.append(moved)
    if remove:
        source.entities[:] = remaining
    entities.values.extend(active)
    if len(active) and entities.values is not target.entities:
        target.entities = entities.values
    return len(active)


def reshape(source, size, source_low, source_high, destination, orientation=None, origin=None, fill="minecraft:air"):
    orientation = orientation or Orientation()
    low, high = source.region(source_low, source_high)
    output = blank_like(source, dimensions(size), source.origin if origin is None else vector(origin), fill)
    transform_region(source, output, {"from": low, "to": high, "destination": destination,
                                      "rotation": orientation.turns*90, "mirror": orientation.mirror or None})
    add_entity_positions(source, output, low, high, destination, orientation)
    return output
