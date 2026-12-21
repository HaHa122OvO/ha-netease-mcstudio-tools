"更新基岩版测试存档中的世界类型和种子"
import re
from secrets import randbits
import struct


_INT = 3
_LONG = 4
_COMPOUND = 10
_SCALAR_SIZES = {1: 1, 2: 2, _INT: 4, _LONG: 8, 5: 4, 6: 8}
_ARRAY_SIZES = {7: 1, 11: 4, 12: 8}
_HEADER = struct.Struct("<II")


def seed_number(text):
    "按基岩版规则将种子转换成有符号整数"
    if not text:
        return randbits(64) - (1 << 63)
    if re.fullmatch(r"[+-]?[0-9]+", text):
        number = int(text)
        if -(1 << 63) <= number < (1 << 63):
            return number

    # 文字种子使用 Java String.hashCode，按 UTF-16 码元计算。
    value = 0
    for (unit,) in struct.iter_unpack("<H", text.encode("utf-16-le", errors="surrogatepass")):
        value = (value * 31 + unit) & 0xFFFFFFFF
    return value if value < (1 << 31) else value - (1 << 32)


class _NbtReader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.offset = 0

    def read(self, size):
        end = self.offset + size
        if size < 0 or end > len(self.data):
            raise ValueError("level.dat 中的 NBT 数据长度不合法")
        result = self.data[self.offset:end]
        self.offset = end
        return result

    def number(self, fmt):
        return struct.unpack(fmt, self.read(struct.calcsize(fmt)))[0]

    def string(self):
        return bytes(self.read(self.number("<H")))

    def tags(self):
        while kind := self.number("<B"):
            yield kind, self.string(), self.offset

    def skip(self, kind, depth=0):
        if depth > 64:
            raise ValueError("level.dat 中的 NBT 嵌套过深")
        if kind in _SCALAR_SIZES:
            self.read(_SCALAR_SIZES[kind])
        elif kind == 8:
            self.read(self.number("<H"))
        elif kind in _ARRAY_SIZES:
            self.read(self.number("<i") * _ARRAY_SIZES[kind])
        elif kind == 9:
            item = self.number("<B")
            count = self.number("<i")
            if not 0 <= count <= len(self.data) - self.offset:
                raise ValueError("level.dat 中的 NBT 列表长度不合法")
            if item in _SCALAR_SIZES:
                self.read(count * _SCALAR_SIZES[item])
            else:
                for _ in range(count):
                    self.skip(item, depth + 1)
        elif kind == _COMPOUND:
            for child, _, _ in self.tags():
                self.skip(child, depth + 1)
        else:
            raise ValueError(f"level.dat 中的 NBT 类型无效：{kind}")


def _read_level(data):
    """校验 level.dat 字节，返回世界根标签在数据体中的位置。"""
    if len(data) <= _HEADER.size:
        raise ValueError("level.dat 缺少基岩版存档头")
    version, length = _HEADER.unpack_from(data)
    body = bytearray(data[_HEADER.size:])
    reader = _NbtReader(body)
    if length != len(body) or reader.number("<B") != _COMPOUND:
        raise ValueError("level.dat 不是有效的基岩版存档")
    reader.string()
    tags = []
    for kind, name, start in reader.tags():
        reader.skip(kind)
        tags.append((kind, name, start, reader.offset))
    if reader.offset != len(body):
        raise ValueError("level.dat 中的 NBT 数据未正确结束")
    return version, body, tags


def validate_level(path):
    _read_level(path.read_bytes())


def _level_name_tag(name):
    encoded = name.encode("utf-8")
    if len(encoded) > 65535:
        raise ValueError("存档名称编码后过长")
    return 8, struct.pack("<H", len(encoded)) + encoded


def renamed_level(data, name):
    """生成修改了世界名称的 level.dat 字节。"""
    return _update_level(data, {b"LevelName": _level_name_tag(name)})


def configure_level(path, *, generator=None, seed=None, game_type=None, spawn=None, name=None):
    "更新世界根层设置，保留其他存档数据"
    edits = {}
    if generator is not None:
        edits[b"Generator"] = (_INT, struct.pack("<i", generator))
    if seed is not None:
        edits[b"RandomSeed"] = (_LONG, struct.pack("<q", seed))
    if game_type is not None:
        edits[b"GameType"] = (_INT, struct.pack("<i", game_type))
    if spawn is not None:
        for key, value in zip((b"SpawnX", b"SpawnY", b"SpawnZ"), spawn, strict=True):
            edits[key] = (_INT, struct.pack("<i", value))
    if name is not None:
        edits[b"LevelName"] = _level_name_tag(name)
    if not edits:
        return

    path.write_bytes(_update_level(path.read_bytes(), edits))


def _update_level(data, edits):
    version, body, tags = _read_level(data)
    replacements = []
    for kind, name, start, end in tags:
        edit = edits.pop(name, None)
        if edit is not None:
            expected, payload = edit
            if kind != expected:
                raise ValueError(f"level.dat 中的 {name.decode('ascii')} 类型不正确")
            replacements.append((start, end, payload))
    for start, end, payload in reversed(replacements):
        body[start:end] = payload

    # 部分旧存档省略默认字段，补到根复合标签末尾。
    if edits:
        body = body[:-1]
        for name, (kind, payload) in edits.items():
            body.extend(struct.pack("<BH", kind, len(name)) + name + payload)
        body.append(0)
    return _HEADER.pack(version, len(body)) + body
