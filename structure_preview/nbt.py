"读取基岩版小端 NBT 结构文件。"
from array import array
from dataclasses import dataclass, field
import gzip
import json
from io import BytesIO, StringIO
from itertools import islice
from math import prod
from struct import unpack_from
import sys

MAX_BYTES = 128 * 1024 * 1024
MAX_BLOCKS = 4_194_304
FORMATS = {1: "b", 2: "h", 3: "i", 4: "q", 5: "f", 6: "d"}
WIDTHS = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}
NUMBER_SUFFIX = {"b": "b", "h": "s", "i": "", "q": "L", "f": "f", "d": "d"}
ARRAY_PREFIX = {7: "B", 11: "I", 12: "L"}


@dataclass(frozen=True)
class NbtTag:
    code: int
    value: object


@dataclass(frozen=True)
class NbtList:
    member: int
    values: object


def format_snbt(value, depth=0, *, wrap_arrays=False):
    "显示方块实体的嵌套数据和数值类型。"
    with StringIO() as stream:
        write_snbt(stream.write, value, depth, wrap_arrays)
        return stream.getvalue()


def write_snbt(write, value, depth, wrap_arrays):
    if isinstance(value, NbtList):
        value = value.values
    prefix = ""
    if isinstance(value, NbtTag):
        if value.code in ARRAY_PREFIX:
            prefix = ARRAY_PREFIX[value.code] + "; "
            value = value.value
        else:
            write(f"{value.value}{NUMBER_SUFFIX[FORMATS[value.code]]}")
            return
    if isinstance(value, array):
        write("[" + prefix)
        suffix = NUMBER_SUFFIX[value.typecode]
        parts = iter(value)
        separator = ""
        while row := list(islice(parts, 96)):
            write(separator + ", ".join(f"{part}{suffix}" for part in row))
            separator = ",\n" + "  " * (depth + 1) if wrap_arrays else ", "
        write("]")
    elif isinstance(value, (dict, list)):
        compound = isinstance(value, dict)
        write("{" if compound else "[")
        indent = "  " * (depth + 1)
        separator = "\n"
        entries = value.items() if compound else enumerate(value)
        for key, part in entries:
            write(separator + indent)
            if compound:
                write(json.dumps(key, ensure_ascii=False) + ": ")
            write_snbt(write, part, depth + 1, wrap_arrays)
            separator = ",\n"
        if value:
            write("\n" + "  " * depth)
        write("}" if compound else "]")
    else:
        write(json.dumps(value, ensure_ascii=False))


class NbtReader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.offset = 0
        self.remaining_tags = MAX_BLOCKS * 2

    def take(self, count):
        start = self.offset
        self.offset += count
        if count < 0 or self.offset > len(self.data):
            raise ValueError("NBT 文件在字段中途结束")
        return self.data[start:self.offset]

    def number(self, fmt, count):
        return unpack_from("<" + fmt, self.take(count))[0]

    def string(self):
        return bytes(self.take(self.number("H", 2))).decode("utf-8", errors="replace")

    def count(self):
        count = self.number("i", 4)
        if not 0 <= count <= MAX_BLOCKS:
            raise ValueError("NBT 数组长度异常")
        return count

    def numbers(self, code, count):
        values = array(FORMATS[code])
        values.frombytes(self.take(count * WIDTHS[code]))
        if sys.byteorder != "little":
            values.byteswap()
        return values

    def value(self, code, depth=0, typed=False):
        self.remaining_tags -= 1
        if depth > 64 or self.remaining_tags < 0:
            raise ValueError("NBT 节点数量或嵌套层级超限")
        if code in FORMATS:
            value = self.number(FORMATS[code], WIDTHS[code])
            return NbtTag(code, value) if typed else value
        if code in (7, 11, 12):
            value = self.numbers({7: 1, 11: 3, 12: 4}[code], self.count())
            return NbtTag(code, value) if typed else value
        if code == 8:
            return self.string()
        if code == 9:
            member, count = self.number("B", 1), self.count()
            if member in FORMATS:
                values = self.numbers(member, count)
            else:
                values = [self.value(member, depth + 1, typed) for _ in range(count)]
            return NbtList(member, values) if typed else values
        if code == 10:
            result = {}
            while tag := self.number("B", 1):
                key = self.string()
                result[key] = self.value(tag, depth + 1, typed or key == "block_entity_data")
            return result
        raise ValueError(f"不支持的 NBT 标签 {code}")


@dataclass(frozen=True)
class Block:
    name: str
    states: dict


@dataclass
class Structure:
    size: tuple
    origin: tuple
    primary: array
    secondary: array
    palette: tuple
    block_entities: dict = field(default_factory=dict)

    def index(self, position):
        x, y, z = position
        sx, sy, sz = self.size
        return (x * sy + y) * sz + z if 0 <= x < sx and 0 <= y < sy and 0 <= z < sz else -1

    def coordinate(self, index):
        sy, sz = self.size[1:]
        column, z = divmod(index, sz)
        x, y = divmod(column, sy)
        return x, y, z

    def block_entity_at(self, position):
        index = self.index(position)
        return self.block_entities.get(str(index)) if index >= 0 else None

    def block_at(self, position):
        index = self.index(position)
        if index < 0:
            return None
        for layer in (self.primary, self.secondary):
            if layer and layer[index] >= 0:
                block = self.palette[layer[index]]
                if block.name not in ("minecraft:air", "minecraft:structure_void"):
                    return block
        return None


def file_bytes(path):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("结构文件超过 128 MiB")
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("结构文件超过 128 MiB")
    return data


def raw_nbt(data):
    if data.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=BytesIO(data)) as stream:
            data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("解压后的结构文件超过 128 MiB")
    return data


def root_tag(data, typed=False):
    reader = NbtReader(data)
    if reader.number("B", 1) != 10:
        raise ValueError("文件缺少基岩版 NBT 根节点")
    name = reader.string()
    root = reader.value(10, typed=typed)
    return name, root, data[reader.offset:]


def read_structure(path):
    _, root, _ = root_tag(raw_nbt(file_bytes(path)))
    return decode_structure(root)


def decode_structure(root):
    try:
        size = tuple(root["size"])
        origin = tuple(root.get("structure_world_origin", (0, 0, 0)))
        definition = root["structure"]
        indices = definition["block_indices"]
        default_palette = definition["palette"]["default"]
        palette = default_palette["block_palette"]
    except (KeyError, TypeError) as error:
        raise ValueError("结构文件缺少尺寸、方块索引或调色板") from error
    if len(size) != 3 or any(type(part) is not int or part <= 0 for part in size) or prod(size) > MAX_BLOCKS:
        raise ValueError("结构尺寸异常或超过预览上限")
    if len(origin) != 3 or any(type(part) is not int for part in origin):
        origin = (0, 0, 0)
    if not palette or any(not isinstance(item, dict) or not isinstance(item.get("name"), str) for item in palette):
        raise ValueError("调色板里的方块 ID 无效")
    blocks = tuple(Block(item["name"] if ":" in item["name"] else f'minecraft:{item["name"]}',
                         item.get("states") if isinstance(item.get("states"), dict) else {}) for item in palette)
    if not isinstance(indices, list) or not 1 <= len(indices) <= 2:
        raise ValueError("结构需要一到两层方块索引")
    for layer in indices:
        if len(layer) != prod(size) or any(type(index) is not int or not -1 <= index < len(blocks) for index in layer):
            raise ValueError("方块索引越界或数量与结构尺寸不符")
    position_data = default_palette.get("block_position_data")
    block_entities = {
        index: entry["block_entity_data"] for index, entry in position_data.items()
        if isinstance(entry, dict) and isinstance(entry.get("block_entity_data"), dict)
    } if isinstance(position_data, dict) else {}
    return Structure(size, origin, indices[0], indices[1] if len(indices) == 2 else array("i"), blocks, block_entities)
