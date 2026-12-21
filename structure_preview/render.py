"在隐藏视口渲染结构 PNG，和桌面预览共用材料与正交相机。"
from PIL import Image, ImageDraw

from json_ui_editor.layout import preview_font

from .viewport import StructureRenderer, hidden_surface


VIEWS = (("正视 · 南", (0, 0)), ("左视 · 西", (270, 0)), ("俯视 · 北朝上", (0, 90)))
RENDER_VIEWS = {"isometric": (38,30), "orthographic": (38,30), "perspective": (38,25), "section": (38,30),
                "front": (0,0), "back": (180,0), "left": (270,0), "right": (90,0),
                "top": (0,90), "bottom": (0,-90), "floor_plan": (0,90)}


def view_sheet(images):
    width, height = images[0].size
    target = Image.new("RGBA", (3 * width, height + 35), "#262a2d")
    draw = ImageDraw.Draw(target)
    for index, ((title, _), image) in enumerate(zip(VIEWS, images, strict=True)):
        target.paste(image, (index * width, 35))
        draw.text((index * width + 12, 7), title, font=preview_font(18), fill="#ffffff")
    return target


def render_captures(scene, width, height, angles, *, sheet=False, zoom=1.0, pan=(0, 0), section=None,
                    section_batches=None, perspective=False, show_grid=False, show_bounds=False,
                    lighting=True, transparent_background=False):
    """复用现有场景批次，三视图在同一离屏缓冲区完成。"""
    with hidden_surface(width, height) as surface:
        surface.upload(scene)
        renderer = StructureRenderer(scene, surface)
        renderer.perspective = perspective
        renderer.transparent_background = transparent_background
        renderer.show_grid, renderer.show_bounds, renderer.lighting = show_grid, show_bounds, lighting
        renderer.section, renderer.section_batches = section, section_batches or {}
        if sheet:
            image = view_sheet([renderer.capture(width,height,angles) for _,angles in VIEWS])
        else:
            image = renderer.capture(width, height, angles, zoom, pan)
    return image


def render_image(scene, view="isometric", width=960, height=720, *, yaw=None, pitch=None,
                 show_grid=False, show_bounds=False, lighting=True, transparent_background=False):
    if not isinstance(view, str) or view not in (*RENDER_VIEWS, "sheet"):
        raise ValueError(f"不支持的渲染视角：{view}")
    if any(type(value) is not int or not 64 <= value <= 2048 for value in (width, height)):
        raise ValueError("图片宽高应为 64 到 2048 像素")
    a, b = RENDER_VIEWS.get(view, (0, 0))
    angles = a if yaw is None else yaw, b if pitch is None else pitch
    image = render_captures(scene, width, height, angles, sheet=view == "sheet", perspective=view == "perspective",
                            show_grid=show_grid, show_bounds=show_bounds, lighting=lighting,
                            transparent_background=transparent_background)
    return image if transparent_background else image.convert("RGB")
