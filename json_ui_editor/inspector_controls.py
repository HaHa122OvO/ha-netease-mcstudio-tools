"""JSON UI 属性行和控件树用到的小图标。"""

from functools import lru_cache

from PIL import Image, ImageDraw

from bedrock_ui.qt_core import Qt, pil_pixmap
from bedrock_ui.widgets import button


CONTROL_ICONS = {
    "screen": "screen",
    "panel": "panel",
    "input_panel": "panel",
    "image": "image",
    "label": "text",
    "edit_box": "text",
    "button": "button",
    "toggle": "button",
    "slider": "button",
    "dropdown": "button",
    "stack_panel": "container",
    "scroll_view": "container",
    "grid": "container",
    "factory": "container",
    "scrollbar_box": "container",
    "scroll_track": "container",
    "collection_panel": "container",
}


@lru_cache(maxsize=16)
def ui_icon(kind):
    """使用适合小尺寸显示的像素线条绘制图标。"""
    image = Image.new("RGBA", (16, 16))
    draw = ImageDraw.Draw(image)
    ink = "#e1e1e1"
    accent = "#a8d77f"
    if kind in ("screen", "panel", "image", "container"):
        draw.rectangle((2, 3, 13, 12), outline=ink)
        if kind == "screen":
            draw.line((6, 14, 9, 14), fill=accent)
        elif kind == "panel":
            draw.line((5, 4, 5, 11), fill=ink)
            draw.line((6, 7, 12, 7), fill=ink)
        elif kind == "image":
            draw.polygon(((3, 11), (6, 8), (8, 10), (10, 7), (12, 11)), fill=accent)
            draw.point((5, 6), fill=ink)
        else:
            for top in (5, 8):
                draw.rectangle((4, top, 6, top + 1), fill=ink)
                draw.rectangle((9, top, 11, top + 1), fill=accent)
    elif kind == "text":
        draw.line((3, 3, 12, 3), fill=ink, width=2)
        draw.line((7, 4, 7, 12), fill=ink, width=2)
        draw.line((5, 12, 10, 12), fill=ink)
    elif kind == "button":
        draw.rectangle((2, 5, 13, 11), outline=ink)
        draw.line((5, 8, 10, 8), fill=accent)
    elif kind == "folder":
        draw.line(((2, 12), (2, 4), (6, 4), (8, 6), (13, 6), (13, 12), (2, 12)), fill=ink)
        draw.line((3, 8, 12, 8), fill=ink)
    elif kind == "trash":
        draw.line((3, 5, 12, 5), fill=ink)
        draw.line((6, 3, 9, 3), fill=ink)
        draw.line(((4, 7), (5, 13), (10, 13), (11, 7)), fill=ink)
        draw.line((7, 7, 7, 11), fill=ink)
    elif kind == "color":
        draw.polygon(((2, 13), (4, 8), (10, 2), (13, 5), (7, 11)), outline=ink)
        draw.line((8, 4, 11, 7), fill=ink, width=2)
        draw.point((3, 12), fill=accent)
    else:
        draw.polygon(((8, 2), (13, 7), (8, 12), (3, 7)), outline=ink)
        draw.rectangle((7, 6, 9, 8), fill=accent)
    return pil_pixmap(image)


def control_icon(kind):
    return ui_icon(CONTROL_ICONS.get(kind, "custom"))


def inspector_button(parent, tooltip, command, *, image=None, text="", width=28):
    """给紧凑的属性操作保留键盘焦点、提示和可访问名称。"""
    control = button(parent, text, command, image=image, style="InspectorTool.TButton", width=1)
    control.setToolTip(tooltip)
    control.setAccessibleName(tooltip)
    if text:
        font = control.fontMetrics()
        title = font.elidedText(text, Qt.ElideMiddle, 152)
        control.setText(title)
        control.setMaximumWidth(font.horizontalAdvance(title) + 12)
        control.setFixedHeight(27)
        control.bind("<Configure>", lambda event: control.setText(font.elidedText(
            text, Qt.ElideMiddle, min(152, max(0, event.width - 8)))))
    else:
        control.setFixedSize(width, 27)
    return control
