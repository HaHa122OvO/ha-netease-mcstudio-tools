"使用基岩版贴图主题的通用 Qt 控件。"

from bedrock_ui.qt_api import themed

from bedrock_ui.skin import pixel_icon


def button(parent, text, command, *, style="TButton", icon=None, **options):
    "文字按钮，可附带最近邻缩放的 PNG 图标。"
    if icon:
        image = pixel_icon(parent, icon)
        if image:
            options.update(image=image, compound="left")
    return themed.Button(parent, text=text, command=command, style=style, **options)


def toggle(parent, text, variable, *, command=None, **options):
    "绑定布尔变量的双态开关。"
    options.setdefault("style", "Switch.TCheckbutton")
    return themed.Checkbutton(parent, text=text, variable=variable, command=command, **options)


def checkbox(parent, text, variable, *, command=None, **options):
    "使用内置的选中和未选中贴图编辑布尔值。"
    return themed.Checkbutton(parent, text=text, variable=variable, command=command, **options)


def text_input(parent, *, search=False, **options):
    "可编辑的文本输入框，可显示搜索图标。"
    if search:
        options.setdefault("style", "Search.TEntry")
    return themed.Entry(parent, **options)


def dropdown(parent, *, editable=False, **options):
    "可通过鼠标和键盘打开的下拉选择框。"
    options.setdefault("state", "normal" if editable else "readonly")
    return themed.Combobox(parent, **options)


def slider(parent, *, minimum=0, maximum=100, **options):
    "水平滑块，通过变量或回调读取数值。"
    return themed.Scale(parent, from_=minimum, to=maximum, orient="horizontal", **options)


def progress(parent, **options):
    "使用基岩版经验条贴图的进度条。"
    return themed.Progressbar(parent, **options)
