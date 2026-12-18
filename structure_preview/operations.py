"""Read and edit Bedrock structures while preserving the original typed NBT."""
from array import array
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from itertools import product
from math import prod
import re

from .json_nbt import json_to_nbt, nbt_to_json
from .nbt import MAX_BLOCKS, NbtList, NbtTag, Structure, decode_structure

BLOCK_ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
AIR = {"minecraft:air", "minecraft:cave_air", "minecraft:void_air", "minecraft:structure_void"}
AXES = ("x", "y", "z")
DEFAULT_VERSION = 18168865
MIN_INT = -(1 << 31)
MAX_INT = (1 << 31) - 1


def vector(value, label="坐标"):
    if not isinstance(value, (list, tuple)) or len(value) != 3 or any(
        type(item) is not int or not MIN_INT <= item <= MAX_INT for item in value
    ):
        raise ValueError(f"{label}应为三个 32 位整数")
    return tuple(value)


def dimensions(value):
    size = vector(value, "尺寸")
    if min(size) < 1 or prod(size) > MAX_BLOCKS:
        raise ValueError(f"结构尺寸必须为正，体积不得超过 {MAX_BLOCKS} 方块")
    return size


def block_id(value):
    if not isinstance(value, str):
        raise ValueError("方块标识应为字符串")
    name = value if ":" in value else f"minecraft:{value}"
    if not BLOCK_ID.fullmatch(name):
        raise ValueError(f"无效的方块标识：{value}")
    return name


def tag_value(tag):
    return tag.value if isinstance(tag, NbtTag) else tag


def point_index(size, point):
    x, y, z = point
    return (x * size[1] + y) * size[2] + z


def elements(value):
    if isinstance(value, NbtList):
        return value.values
    if isinstance(value, NbtTag) and value.code == 11:
        return value.value
    raise ValueError("结构的方块层应为整数列表或数组")


def compound_list(value, name):
    if not isinstance(value, NbtList) or value.member not in (0, 10) or any(
        not isinstance(item, dict) for item in value.values
    ):
        raise ValueError(f"{name}应为复合标签列表")
    return value.values


def optional_world_coordinates(data, point, origin):
    if not isinstance(data, dict):
        return
    for axis, coord, start in zip(AXES, point, origin):
        if axis in data:
            data[axis] = NbtTag(3, coord + start)


def state_compound(states):
    if not isinstance(states, dict):
        raise ValueError("方块状态应为对象")
    typed = json_to_nbt(states)
    if any(not isinstance(value, str) and not (isinstance(value, NbtTag) and value.code in (1, 3))
           for value in typed.values()):
        raise ValueError("方块状态只接受布尔值、32 位整数和字符串")
    return typed


def palette_entry(name, states=None, version=DEFAULT_VERSION):
    return {"name": block_id(name), "states": state_compound(states if states is not None else {}),
            "version": NbtTag(3, version)}


def palette_key(entry):
    states = entry.get("states", {})
    return (block_id(entry["name"]), tuple(sorted(
        (key, value.code, value.value) if isinstance(value, NbtTag) else (key, 8, value)
        for key, value in states.items()
    )))


def blank_root(size, fill="minecraft:air", origin=(0, 0, 0), states=None):
    size = dimensions(size)
    origin = vector(origin, "原点")
    volume = prod(size)
    return {
        "format_version": NbtTag(3, 1),
        "size": NbtList(3, array("i", size)),
        "structure_world_origin": NbtList(3, array("i", origin)),
        "structure": {
            "block_indices": NbtList(9, [NbtList(3, array("i", [0]) * volume),
                                        NbtList(3, array("i", [-1]) * volume)]),
            "entities": NbtList(10, []),
            "palette": {"default": {"block_palette": NbtList(10, [palette_entry(fill, states)]),
                                    "block_position_data": {}}},
        },
    }


class StructureEdit:
    def __init__(self, root):
        self.root = root
        self.size = dimensions(tuple(elements(root["size"])))
        self.origin = vector(tuple(elements(root["structure_world_origin"])) if "structure_world_origin" in root
                             else (0, 0, 0), "原点")
        definition = root["structure"]
        palettes = definition["palette"]
        self.default = palettes["default"]
        # Bedrock stores voxel layers once, shared by each named palette.
        self.palettes = tuple(palettes.values())
        self.palette = compound_list(self.default["block_palette"], "调色板")
        if not self.palette:
            raise ValueError("调色板不能为空")
        for palette in self.palettes:
            if len(compound_list(palette["block_palette"], "调色板")) != len(self.palette):
                raise ValueError("备用调色板与默认调色板的条目数量不一致")
            if not isinstance(palette.setdefault("block_position_data", {}), dict):
                raise ValueError("方块位置数据应为复合标签")
        self.positions = self.default["block_position_data"]
        self.entities = compound_list(definition.get("entities", NbtList(10, [])), "实体")
        self.layers = [elements(layer) for layer in elements(definition["block_indices"])]
        if not 1 <= len(self.layers) <= 2 or any(len(layer) != prod(self.size) for layer in self.layers):
            raise ValueError("方块层数量或长度与结构尺寸不符")
        self.lookup = {palette_key(entry): index for index, entry in reversed(tuple(enumerate(self.palette)))}

    @property
    def volume(self):
        return prod(self.size)

    def index(self, position):
        point = vector(position)
        if not all(0 <= coord < limit for coord, limit in zip(point, self.size)):
            raise ValueError(f"坐标 {point} 超出结构尺寸 {self.size}")
        return point_index(self.size, point)

    def coordinate(self, index):
        column, z = divmod(index, self.size[2])
        x, y = divmod(column, self.size[1])
        return x, y, z

    def region(self, first=None, last=None):
        start = vector(first) if first is not None else (0, 0, 0)
        end = vector(last) if last is not None else tuple(side - 1 for side in self.size)
        self.index(start)
        self.index(end)
        return tuple(map(min, zip(start, end))), tuple(map(max, zip(start, end)))

    def points(self, first=None, last=None):
        low, high = self.region(first, last)
        return product(*(range(a, b + 1) for a, b in zip(low, high)))

    def entry(self, index, layer=0):
        palette_index = self.layers[layer][index] if layer < len(self.layers) else -1
        if palette_index == -1:
            return None
        if not 0 <= palette_index < len(self.palette):
            raise ValueError(f"坐标 {self.coordinate(index)} 的调色板索引越界：{palette_index}")
        return self.palette[palette_index]

    def intern(self, entry):
        key = palette_key(entry)
        if key in self.lookup:
            return self.lookup[key]
        index = len(self.palette)
        for palette in self.palettes:
            palette["block_palette"].values.append(deepcopy(entry))
        self.lookup[key] = index
        return index

    def layer(self, index):
        if type(index) is not int or index not in (0, 1):
            raise ValueError("layer 应为 0（主层）或 1（第二层）")
        if index == 1 and len(self.layers) == 1:
            values = array("i", [-1]) * self.volume
            elements(self.root["structure"]["block_indices"]).append(NbtList(3, values))
            self.layers.append(values)
        return self.layers[index]

    def set_block(self, index, value, layer=0, data=None):
        indices = self.layer(layer)
        old = indices[index]
        if old != value:
            indices[index] = value
            if layer == 0:
                for palette in self.palettes:
                    palette["block_position_data"].pop(str(index), None)
        if data is not None:
            if layer != 0:
                raise ValueError("方块实体只能写入主方块层")
            self.set_block_entity(index, data)

    def set_block_entity(self, index, data):
        if data is None:
            if row := self.positions.get(str(index)):
                row.pop("block_entity_data", None)
                if not row:
                    del self.positions[str(index)]
            return
        entry = self.entry(index)
        if entry is None or block_id(entry["name"]) in AIR:
            raise ValueError(f"坐标 {self.coordinate(index)} 没有可关联方块实体的方块")
        data = deepcopy(data)
        optional_world_coordinates(data, self.coordinate(index), self.origin)
        self.positions.setdefault(str(index), {})["block_entity_data"] = data

    def preview(self):
        from .nbt import Block
        blocks = tuple(Block(block_id(entry["name"]), {key: tag_value(value)
                             for key, value in entry.get("states", {}).items()}) for entry in self.palette)
        return Structure(self.size, self.origin, self.layers[0], self.layers[1] if len(self.layers) > 1 else array("i"),
                         blocks, {key: value["block_entity_data"] for key, value in self.positions.items()
                                  if isinstance(value, dict) and "block_entity_data" in value})

    def palette_stats(self):
        counters = [Counter(layer) for layer in self.layers]
        return [{"index": index, "block": block_id(entry["name"]), "states": nbt_to_json(entry.get("states", {})),
                 "counts": [counter[index] for counter in counters]} for index, entry in enumerate(self.palette)]

    def info(self, size=None):
        usage = self.palette_stats()
        air = {-1, *(item["index"] for item in usage if item["block"] in AIR)}
        occupied = sum(any(layer[index] not in air for layer in self.layers) for index in range(self.volume))
        return {"size": self.size, "origin": self.origin, "bytes": size, "blocks": occupied,
                "air": self.volume - occupied, "layers": len(self.layers), "palette": usage,
                "block_entities": sum("block_entity_data" in row for row in self.positions.values()
                                      if isinstance(row, dict)), "entities": len(self.entities)}


def revision(document):
    return sha256(document.original).hexdigest()


def validate_document(edit, *, custom_blocks=None, floating=False, checks=None, limit=100):
    errors, warnings = [], []
    checks = checks or {}

    def report(target, kind, reason, **fields):
        if len(target) < limit:
            target.append({"type": kind, "reason": reason, **fields})

    for palette_index, entry in enumerate(edit.palette):
        try:
            name = block_id(entry["name"])
            if checks.get("check_block_states", True):
                state_compound(nbt_to_json(entry.get("states", {})))
        except (KeyError, ValueError) as error:
            report(errors, "palette", str(error), palette_index=palette_index)
            continue
        if custom_blocks is not None and not name.startswith("minecraft:") and name not in custom_blocks:
            report(warnings, "unregistered_block", "找不到自定义方块定义", block=name, palette_index=palette_index)

    if checks.get("check_palette", True):
        for number, layer in enumerate(edit.layers):
            for index, item in enumerate(layer):
                if not -1 <= item < len(edit.palette):
                    report(errors, "palette_index", "调色板索引越界",
                           position=edit.coordinate(index), index=item, layer=number)
    if checks.get("check_block_entities", True):
        for key, row in edit.positions.items():
            if not key.isascii() or not key.isdigit() or len(key) > 8 or not 0 <= int(key) < edit.volume:
                report(errors, "position_data", "方块位置索引无效", index=key)
                continue
            if not isinstance(row, dict) or ("block_entity_data" in row and not isinstance(row["block_entity_data"], dict)):
                report(errors, "block_entity", "方块实体需要复合标签", position=edit.coordinate(int(key)))
    if floating and not errors:
        air = {-1, *(index for index, entry in enumerate(edit.palette) if block_id(entry["name"]) in AIR)}
        for i, item in enumerate(edit.layers[0]):
            x, y, z = edit.coordinate(i)
            if y and item not in air and all(edit.layers[0][j] in air for j in (
                point_index(edit.size, (x, y-1, z)),
                *(point_index(edit.size, (a, y, b)) for a, b in ((x-1,z),(x+1,z),(x,z-1),(x,z+1))
                  if 0 <= a < edit.size[0] and 0 <= b < edit.size[2])
            )):
                report(warnings, "floating_block", "方块下方和同层四周均为空", position=(x, y, z))
    return {"valid": not errors, "errors": errors, "warnings": warnings}
