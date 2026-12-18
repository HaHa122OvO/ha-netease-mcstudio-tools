"可读 JSON 与带类型的基岩版 NBT 之间的转换。"
from array import array
import json
from math import isfinite

from .nbt import FORMATS, MAX_BLOCKS, NbtList, NbtTag
from .snbt import ARRAY_TYPES, tag_code


TYPES = ("end", "byte", "short", "int", "long", "float", "double", "byte_array", "string", "list",
         "compound", "int_array", "long_array")
TYPE_CODES = {name: code for code, name in enumerate(TYPES)}
TAG = "$nbt"
SPECIAL_NUMBERS = {"nan": float("nan"), "inf": float("inf"), "-inf": float("-inf")}


def number_json(value, code):
    if code == 4 or (code in (5, 6) and not isfinite(value)):
        return str(value)
    return value


def nbt_to_json(value):
    if isinstance(value, dict):
        result = {key: nbt_to_json(item) for key, item in value.items()}
        return {TAG: "compound", "value": result} if TAG in result else result
    if isinstance(value, NbtTag):
        if value.code == 3:
            return value.value
        if value.code in ARRAY_TYPES:
            items = [number_json(item, ARRAY_TYPES[value.code]) for item in value.value]
            return {TAG: TYPES[value.code], "value": items}
        return {TAG: TYPES[value.code], "value": number_json(value.value, value.code)}
    if isinstance(value, NbtList):
        if value.member == 0:
            return []
        if value.member == 3 and value.values:
            return list(value.values)
        if value.member in FORMATS:
            items = [number_json(item, value.member) for item in value.values]
        else:
            items = [nbt_to_json(item) for item in value.values]
            if items:
                return items
        return {TAG: "list", "element": TYPES[value.member], "value": items}
    return value


def parse_number(value, code):
    if code in (5, 6):
        if isinstance(value, str) and value in SPECIAL_NUMBERS:
            return SPECIAL_NUMBERS[value]
        if type(value) in (float, int):
            return float(value)
        raise ValueError("浮点 NBT 标签需要数字")
    if code == 4 and isinstance(value, str):
        try:
            value = int(value)
        except ValueError as error:
            raise ValueError("long 标签需要十进制整数字符串") from error
    if type(value) is not int:
        raise ValueError("整型 NBT 标签需要整数")
    return value


def bounded_list(items):
    if not isinstance(items, list) or len(items) > MAX_BLOCKS:
        raise ValueError("NBT 列表应为 JSON 数组，且长度不得超过结构上限")
    return items


def json_to_nbt(data):
    if isinstance(data, str):
        data = json.loads(data)
    budget = MAX_BLOCKS * 2

    def convert(value, depth):
        nonlocal budget
        budget -= 1
        if depth > 64 or budget < 0:
            raise ValueError("NBT 节点数量或嵌套层级超限")
        if isinstance(value, dict):
            if TAG not in value:
                return {key: convert(item, depth + 1) for key, item in value.items()}
            name = value[TAG]
            if not isinstance(name, str) or name not in TYPE_CODES or "value" not in value:
                raise ValueError("未知或不完整的 $nbt 类型标签")
            code = TYPE_CODES[name]
            payload = value["value"]
            if code in FORMATS:
                return NbtTag(code, parse_number(payload, code))
            if code in ARRAY_TYPES:
                member = ARRAY_TYPES[code]
                return NbtTag(code, array(FORMATS[member], (parse_number(item, member) for item in bounded_list(payload))))
            if code == 9:
                element = value.get("element")
                if not isinstance(element, str) or element not in TYPE_CODES:
                    raise ValueError("NBT 列表缺少合法的 element 标签类型")
                return make_list(bounded_list(payload), depth, TYPE_CODES[element])
            if code == 10 and isinstance(payload, dict):
                return {key: convert(item, depth + 1) for key, item in payload.items()}
            if code == 8 and isinstance(payload, str):
                return payload
            raise ValueError(f"{name} 标签的 value 类型错误")
        if isinstance(value, list):
            return make_list(bounded_list(value), depth)
        if type(value) is bool:
            return NbtTag(1, int(value))
        if type(value) is int:
            return NbtTag(3 if -(1 << 31) <= value < (1 << 31) else 4, value)
        if type(value) is float:
            return NbtTag(6, value)
        if isinstance(value, str):
            return value
        raise ValueError("NBT 不支持 null")

    def make_list(items, depth, member=None):
        if member in FORMATS:
            return NbtList(member, array(FORMATS[member], (parse_number(item, member) for item in items)))
        if member is None and items and all(type(item) is int and -(1 << 31) <= item < (1 << 31) for item in items):
            return NbtList(3, array("i", items))
        values = [convert(item, depth + 1) for item in items]
        if member is None:
            member = tag_code(values[0]) if values else 0
        if (member == 0 and values) or any(tag_code(item) != member for item in values):
            raise ValueError("NBT 列表中的元素必须是同一种标签类型")
        return NbtList(member, values)

    if not isinstance(data, dict):
        raise ValueError("结构或方块实体的 JSON 根节点应为对象")
    try:
        root = convert(data, 0)
    except OverflowError as error:
        raise ValueError("数值超出对应 NBT 标签的范围") from error
    if not isinstance(root, dict):
        raise ValueError("结构或方块实体的 NBT 根节点应为复合标签")
    return root
