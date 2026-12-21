"""把作品内保存的 JSON UI 渲染为 PNG。"""
from io import BytesIO
import re

from json_ui_editor.layout import layout
from json_ui_editor.model import UiProject
from json_ui_editor.preview import render_preview

from .structure_images import save_png
from .structure_project_io import project_path


NAME = "render_json_ui"
STATES = ("default", "hover", "pressed", "locked")
PROPERTIES = {
    "id": {"type": "string"},
    "path": {"type": "string", "description": "作品内资源包 UI 文件的相对路径"},
    "root": {"type": "string", "description": "顶层控件名。省略时优先选择画布"},
    "width": {"type": "integer", "minimum": 1, "maximum": 4000, "default": 464},
    "height": {"type": "integer", "minimum": 1, "maximum": 4000, "default": 261},
    "scale": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2},
    "state": {"enum": list(STATES), "default": "default"},
    "bindings": {"type": "object", "description": "预览用的变量和数据绑定值"},
    "background": {"type": "string", "description": "可选的背景色 #RRGGBB，默认透明"},
    "output": {"type": "string", "description": "可选的本机绝对 .png 路径"},
    "overwrite": {"type": "boolean", "default": False},
}
TOOL = {
    "name": NAME,
    "description": "按菜单预览规则渲染已保存的 JSON UI，返回 PNG，可同时导出到文件。支持指定根控件、逻辑宽高、倍率和绑定值",
    "inputSchema": {"type": "object", "properties": PROPERTIES, "required": ["id", "path"],
                    "additionalProperties": False},
}


def integer(args, key, default):
    value = args.get(key, default)
    limit = PROPERTIES[key]["maximum"]
    if type(value) is not int or not 1 <= value <= limit:
        raise ValueError(f"{key} 应为 1 到 {limit} 的整数")
    return value


def render_json_ui(project, args):
    if extra := args.keys() - PROPERTIES.keys():
        raise ValueError("未知渲染参数：" + "、".join(sorted(extra)))
    width, height = integer(args, "width", 464), integer(args, "height", 261)
    scale = integer(args, "scale", 2)
    if width * height * scale * scale > 8_000_000:
        raise ValueError("导出图片超过 800 万像素，请减小宽高或倍率")
    state, bindings = args.get("state", "default"), args.get("bindings", {})
    if state not in STATES or not isinstance(bindings, dict):
        raise ValueError("预览状态无效或绑定值不是对象")
    background = args.get("background")
    if background is not None and (not isinstance(background, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", background)):
        raise ValueError("背景色应为 #RRGGBB")
    overwrite = args.get("overwrite", False)
    if type(overwrite) is not bool:
        raise ValueError("overwrite 应为布尔值")
    requested = args.get("root")
    if requested is not None and (not isinstance(requested, str) or not requested.strip()):
        raise ValueError("根控件名应为非空字符串")

    folder, path = project_path(project, args.get("path"))
    assets = UiProject(folder)
    record = assets.records.get(path)
    if record is None:
        raise ValueError("请选择作品资源包 ui 目录下的界面文件")
    data = assets.files.get(path)
    if data is None:
        raise ValueError("无法读取当前界面文件，请检查 JSON 语法")
    definitions = assets.definitions(data)
    if not definitions:
        raise ValueError("界面文件没有可预览的顶层控件")
    if requested is None:
        key = next((key for key, props in definitions.items()
                    if props.get("type") == "screen" or key.endswith("@common.base_screen")), next(iter(definitions)))
    elif requested in definitions:
        key = requested
    else:
        matches = [key for key in definitions if key.split("@", 1)[0] == requested]
        if len(matches) != 1:
            raise ValueError("找不到唯一匹配的根控件，可使用 JSON 中含继承后缀的完整键名")
        key = matches[0]

    assets.use_data(path, data)
    node = assets.resolve(path, key)
    dimensions = width, height
    frames = layout(node, assets, dimensions, bindings=bindings, state=state)
    image = render_preview(frames, assets, record.pack, dimensions, scale, background)
    result = {"path": path.relative_to(folder).as_posix(), "root": key, "width": image.width,
              "height": image.height, "controls": len(frames), "warnings": assets.warnings}
    with BytesIO() as stream:
        image.save(stream, "PNG")
        result["image_png"] = png = stream.getvalue()
    if "output" in args:
        result["output"] = save_png(args["output"], png, overwrite)
    return result
