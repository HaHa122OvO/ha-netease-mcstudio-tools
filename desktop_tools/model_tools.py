"""内置模型工具的 MCP 参数和命令行入口。"""

import math
from pathlib import Path

from desktop_tools.blockbench.operations import convert_netease_block, render_model_png


TEXT = {"type": "string"}
FLAG = {"type": "boolean"}
NUMBER = {"type": "number"}
TEXTURES = {"type": "array", "items": TEXT, "minItems": 1, "description": "按模型顺序提供的贴图路径"}
OFFSET = {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3, "description": "导出前的 XYZ 平移"}
INPUT = {"source": TEXT, "textures": TEXTURES, "identifier": TEXT, "overwrite": FLAG}

CATALOG = {
    "render_model_png": (
        "将 BBModel、Bedrock 或网易几何渲染为透明 PNG。MCP 文件参数使用本机绝对路径",
        render_model_png,
        {**INPUT, "output": TEXT, "yaw": NUMBER, "pitch": NUMBER, "padding": NUMBER,
         "size": {"type": "integer", "minimum": 1, "maximum": 4096},
         "aa": {"type": "integer", "minimum": 1, "maximum": 4},
         "shade": FLAG, "trim": FLAG, "hidden": {"type": "array", "items": TEXT}},
        ("source", "output"),
    ),
    "convert_netease_block": (
        "转换静态 BBModel 为网易方块模型并合并贴图索引。MCP 文件参数使用本机绝对路径",
        convert_netease_block,
        {**INPUT, "output_dir": TEXT, "offset": OFFSET, "use_ao": FLAG},
        ("source", "output_dir", "identifier"),
    ),
}
TOOLS = tuple({
    "name": name, "description": description,
    "inputSchema": {"type": "object", "properties": fields, "required": list(required),
                    "additionalProperties": False},
} for name, (description, _, fields, required) in CATALOG.items())


def check_value(name, value, schema):
    kind = schema["type"]
    if kind == "string":
        valid = isinstance(value, str) and bool(value.strip())
    elif kind == "boolean":
        valid = type(value) is bool
    elif kind == "integer":
        valid = type(value) is int and schema["minimum"] <= value <= schema["maximum"]
    elif kind == "number":
        valid = type(value) in (int, float) and math.isfinite(value)
    else:
        valid = isinstance(value, (list, tuple)) and schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", math.inf)
        if valid:
            for entry in value:
                check_value(name, entry, schema["items"])
    if not valid:
        raise ValueError(f"{name} 的参数格式或取值无效")


def invoke(name, args, *, absolute=False):
    _, handler, fields, required = CATALOG[name]
    if missing := set(required) - args.keys():
        raise ValueError("缺少参数：" + "、".join(sorted(missing)))
    if unknown := args.keys() - fields.keys():
        raise ValueError("未知参数：" + "、".join(sorted(unknown)))
    try:
        for key, value in args.items():
            check_value(key, value, fields[key])
        if absolute:
            files = [args[key] for key in ("source", "output", "output_dir") if key in args]
            if any(not Path(path).is_absolute() for path in (*files, *args.get("textures", []))):
                raise ValueError("MCP 模型、贴图和输出必须使用本机绝对路径")
        return handler(**args)
    except (OSError, KeyError, TypeError, IndexError, OverflowError, RecursionError, ImportError) as error:
        raise ValueError(f"模型工具执行失败 · {error}") from error


def add_cli(commands):
    model = commands.add_parser("model", help="渲染和转换 Blockbench 模型")
    actions = model.add_subparsers(dest="model_action", required=True)
    render = actions.add_parser("render", help="渲染透明 PNG")
    render.add_argument("source")
    render.add_argument("output")
    render.add_argument("--identifier", help="包含多个几何时指定几何标识符")
    for key in ("yaw", "pitch", "padding"):
        render.add_argument("--" + key, type=float)
    render.add_argument("--size", type=int)
    render.add_argument("--aa", type=int, choices=range(1, 5))
    render.add_argument("--trim", action="store_true")
    render.add_argument("--no-shade", dest="shade", action="store_false")
    render.add_argument("--hide", dest="hidden", action="append", help="隐藏指定骨骼，可重复")

    convert = actions.add_parser("convert-block", help="转换为网易方块模型和资源包索引")
    convert.add_argument("source")
    convert.add_argument("output_dir")
    convert.add_argument("--identifier", required=True, help="例如 demo:chair")
    convert.add_argument("--offset", type=float, nargs=3, metavar=("X", "Y", "Z"))
    convert.add_argument("--use-ao", action="store_true")
    for action in (render, convert):
        action.add_argument("-t", "--texture", dest="textures", action="append", help="按顺序指定贴图，可重复")
        action.add_argument("--overwrite", action="store_true", help="允许覆盖同名模型或贴图")


def run_cli(args):
    name = "render_model_png" if args.model_action == "render" else "convert_netease_block"
    fields = CATALOG[name][2]
    return invoke(name, {key: value for key in fields if (value := getattr(args, key, None)) is not None})
