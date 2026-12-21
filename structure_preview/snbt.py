"编辑结构的 SNBT 文本并保留基岩版 NBT 类型。"
from array import array
from dataclasses import dataclass
import gzip
import json
import os
from pathlib import Path
import re
from struct import error as StructError, pack
import sys
from tempfile import NamedTemporaryFile

from mod_editor.documents import linked
from .nbt import (FORMATS, MAX_BLOCKS, MAX_BYTES, NbtList, NbtReader, NbtTag, decode_structure,
                  file_bytes, format_snbt, raw_nbt, root_tag)

END = 0
ARRAYS = {"B": (7, 1), "I": (11, 3), "L": (12, 4)}
ARRAY_TYPES = {tag: member for tag, member in ARRAYS.values()}
NUMBER_SUFFIXES = {"b": 1, "s": 2, "": 3, "l": 4, "f": 5, "d": 6}
NUMBER = re.compile(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)([bBsSlLfFdD]?)\Z")
SPECIAL_FLOAT = re.compile(r"([+-]?(?:inf(?:inity)?|nan))([fd])\Z", re.I)
TOKEN = re.compile(r'''\s*(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[{}\[\]:;,]|[^\s"'\[\]{}:;,]+)''', re.S)


def tag_code(value):
    if isinstance(value, NbtTag):
        return value.code
    if isinstance(value, NbtList):
        return 9
    if isinstance(value, dict):
        return 10
    return 8


class SnbtReader:
    def __init__(self, source):
        self.source = source
        self.offset = 0
        self.current = None
        self.position = 0
        self.next()

    def fail(self, message):
        line = self.source.count("\n", 0, self.position) + 1
        column = self.position - self.source.rfind("\n", 0, self.position)
        raise ValueError(f"第 {line} 行，第 {column} 列 · {message}")

    def next(self):
        self.position = self.offset
        match = TOKEN.match(self.source, self.offset)
        if match is not None:
            token = match.group().lstrip()
            self.position = match.end() - len(token)
            self.offset = match.end()
            self.current = token
        elif not self.source[self.offset:].strip():
            self.current = None
        else:
            self.fail("无法读取文本，检查引号和转义字符")

    def expect(self, token):
        if self.current != token:
            self.fail(f"需要 {token}")
        self.next()

    def literal(self):
        token = self.current
        if token is None or token in "{}[]:;,":
            self.fail("需要字段名或值")
        if token.startswith('"'):
            try:
                token = json.loads(token)
            except ValueError:
                self.fail("字符串中的转义字符无效")
        elif token.startswith("'"):
            # 单引号字符串使用相同的转义规则。
            converted = token[1:-1].replace(r"\'", "'")
            try:
                token = json.loads('"' + re.sub(r'(?<!\\)"', r'\"', converted) + '"')
            except ValueError:
                self.fail("字符串中的转义字符无效")
        return token

    def value(self, depth=0):
        if depth > 64:
            self.fail("NBT 嵌套层级过深")
        token = self.current
        if token == "{":
            self.next()
            result = {}
            while self.current != "}":
                key = self.literal()
                if key in result:
                    self.fail(f"字段重复 {key}")
                self.next()
                self.expect(":")
                result[key] = self.value(depth + 1)
                if self.current != ",":
                    break
                self.next()
            self.expect("}")
            return result
        if token == "[":
            return self.list_value(depth)
        value = self.literal()
        self.next()
        if token[0] in "\"'":
            return value
        if token.lower() in ("true", "false"):
            return NbtTag(1, int(token.lower() == "true"))
        if match := SPECIAL_FLOAT.fullmatch(token):
            return NbtTag(NUMBER_SUFFIXES[match[2].lower()], float(match[1]))
        if match := NUMBER.fullmatch(token):
            number, suffix = match.groups()
            code = NUMBER_SUFFIXES[suffix.lower()]
            if not suffix and any(char in number for char in ".eE"):
                code = 6
            try:
                return NbtTag(code, float(number) if code in (5, 6) else int(number))
            except ValueError:
                self.fail("整数标签不能包含小数或指数")
        return value

    def list_value(self, depth):
        self.expect("[")
        first = None
        tag = None
        if self.current in ARRAYS:
            prefix = self.current
            self.next()
            if self.current == ";":
                tag, member = ARRAYS[prefix]
                self.next()
            else:
                first = prefix
        if tag is None:
            if first is None and self.current == "]":
                self.next()
                return NbtList(END, [])
            if first is None:
                first = self.value(depth + 1)
            member = tag_code(first)
        items = array(FORMATS[member]) if member in FORMATS else []
        if first is not None:
            self.append_list_value(items, first, member, tag)
            if self.current != "]":
                self.expect(",")
        while self.current != "]":
            if len(items) >= MAX_BLOCKS:
                self.fail("列表或数组超过结构格式支持的长度")
            self.append_list_value(items, self.value(depth + 1), member, tag)
            if self.current != ",":
                break
            self.next()
        self.expect("]")
        return NbtList(member, items) if tag is None else NbtTag(tag, items)

    def append_list_value(self, items, value, member, tag):
        if tag is None:
            if tag_code(value) != member:
                self.fail("同一个 NBT 列表的元素必须使用相同类型")
        elif not isinstance(value, NbtTag) or type(value.value) is not int:
            self.fail("B、I、L 数组只支持整数")
        try:
            items.append(value.value if isinstance(items, array) else value)
        except OverflowError:
            self.fail("数组中的数值超出标签范围")

    def read(self):
        result = self.value()
        if not isinstance(result, dict) or self.current is not None:
            self.fail("结构源文件必须是单个 NBT 复合标签")
        return result


def array_bytes(values):
    if sys.byteorder != "little":
        values = values[:]
        values.byteswap()
    return values.tobytes()


def encode_document(name, root, before, tail):
    content = bytearray()

    def string(value):
        encoded = value.encode("utf-8")
        if len(encoded) > 65535:
            raise ValueError("NBT 标签名或字符串超过 65535 字节")
        content.extend(pack("<H", len(encoded)))
        content.extend(encoded)

    def payload(value, original=None):
        code = tag_code(value)
        if code == 10:
            previous = original if isinstance(original, dict) else {}
            for key, member in value.items():
                content.append(tag_code(member))
                string(key)
                payload(member, previous.get(key))
            content.append(END)
        elif code == 9:
            prior = original if isinstance(original, NbtList) else None
            member = prior.member if not value.values and prior else value.member
            content.extend(pack("<Bi", member, len(value.values)))
            if isinstance(value.values, array):
                content.extend(array_bytes(value.values))
            else:
                old = prior.values if prior else ()
                for index, item in enumerate(value.values):
                    payload(item, old[index] if index < len(old) else None)
        elif code in ARRAY_TYPES:
            content.extend(pack("<i", len(value.value)))
            content.extend(array_bytes(value.value))
        elif code in FORMATS:
            content.extend(pack("<" + FORMATS[code], value.value))
        else:
            string(value)
        if len(content) > MAX_BYTES:
            raise ValueError("编码后的结构超过 128 MiB")

    try:
        if name is not None:
            content.append(10)
            string(name)
        payload(root, before)
    except (OverflowError, StructError) as error:
        raise ValueError("数值超出对应 NBT 标签能保存的范围") from error
    return bytes(content) + tail


@dataclass
class StructureSource:
    path: object
    original: bytes
    name: str
    root: dict
    tail: bytes
    text: str

    @classmethod
    def open(cls, path, *, render=True, wrap_arrays=False):
        original = file_bytes(path)
        name, root, tail = root_tag(raw_nbt(original), typed=True)
        return cls(path, original, name, root, tail, format_snbt(root, wrap_arrays=wrap_arrays) if render else "")

    def save(self, source):
        if source == self.text:
            return False
        return self.save_root(SnbtReader(source).read(), preserve_empty_list_types=True)

    def save_root(self, root, *, preserve_empty_list_types=False):
        plain = encode_document(self.name, root, self.root if preserve_empty_list_types else None, self.tail)
        decode_structure(root_tag(plain)[1])
        return write_structure(self.path, self.original, plain)


def write_structure(path, original, plain, *, check_target=None):
    from .concurrency import exclusive_structure_change
    with exclusive_structure_change(path,"file"):
        return _write_structure(path, original, plain, check_target=check_target)


def _write_structure(path, original, plain, *, check_target=None):
    """Commit against the bytes originally read by the text editor."""
    if len(plain) > MAX_BYTES:
        raise ValueError("编码后的结构超过 128 MiB")
    def validate():
        if check_target is not None:
            check_target()
        if original is None:
            if path.exists() or linked(path):
                raise ValueError("结构文件已存在")
        elif linked(path) or file_bytes(path) != original:
            raise ValueError("结构文件已被其他程序修改，请重新打开后再编辑")

    validate()
    if original is not None and raw_nbt(original) == plain:
        return False
    encoded = gzip.compress(plain, mtime=0) if original is not None and original.startswith(b"\x1f\x8b") else plain
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".ha-structure-", delete=False) as stream:
            temporary = stream.name
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        validate()
        if original is not None:
            os.replace(temporary, path)
        elif os.name == "nt":
            os.rename(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
    return True


def block_entity_span(raw, index):
    reader = NbtReader(raw)
    if reader.number("B", 1) != 10:
        raise ValueError("结构根标签应为复合标签")
    reader.string()
    for key in ("structure", "palette", "default", "block_position_data", str(index), "block_entity_data"):
        while code := reader.number("B", 1):
            name = reader.string()
            if name == key and code == 10:
                break
            reader.value(code)
        else:
            raise ValueError("这个局部坐标没有方块实体 NBT")
    start = reader.offset
    data = reader.value(10, typed=True)
    return start, reader.offset, data


@dataclass
class BlockEntitySource:
    path: Path
    original: bytes
    position: tuple
    block_name: str
    start: int
    end: int
    data: dict
    text: str

    @classmethod
    def open(cls, path, position, *, render=True, wrap_arrays=False):
        if (not isinstance(position, (list, tuple)) or len(position) != 3 or
                any(type(value) is not int for value in position)):
            raise ValueError("局部坐标必须是三个整数 [x, y, z]")
        original = file_bytes(path)
        raw = raw_nbt(original)
        structure = decode_structure(root_tag(raw)[1])
        if structure.index(position) < 0:
            raise ValueError("局部坐标超出结构范围")
        block = structure.block_at(position)
        if block is None or structure.block_entity_at(position) is None:
            raise ValueError("这个局部坐标没有方块实体 NBT")
        start, end, data = block_entity_span(raw, structure.index(position))
        text = format_snbt(data, wrap_arrays=wrap_arrays) if render else ""
        return cls(path, original, tuple(position), block.name, start, end, data, text)

    def save(self, source):
        if source == self.text:
            return False
        return self.save_root(SnbtReader(source).read(), preserve_empty_list_types=True)

    def save_root(self, edited, *, preserve_empty_list_types=False):
        payload = encode_document(None, edited, self.data if preserve_empty_list_types else None, b"")
        raw = raw_nbt(self.original)
        changed = write_structure(self.path, self.original, raw[:self.start] + payload + raw[self.end:])
        self.data = edited
        return changed
