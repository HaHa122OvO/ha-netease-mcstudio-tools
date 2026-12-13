"使用基岩版贴图主题的通用 Tk 控件。"

from tkinter import ttk

from bedrock_ui.skin import pixel_icon


def button(parent, text, command, *, style="TButton", icon=None, **options):
    "文字按钮，可附带最近邻缩放的 PNG 图标。"
    if icon:
        image = pixel_icon(parent, icon)
        if image:
            options.update(image=image, compound="left")
    return ttk.Button(parent, text=text, command=command, style=style, **options)


def toggle(parent, text, variable, *, command=None, **options):
    "绑定 Tk 布尔变量的双态开关。"
    options.setdefault("style", "Switch.TCheckbutton")
    return ttk.Checkbutton(parent, text=text, variable=variable, command=command, **options)


def checkbox(parent, text, variable, *, command=None, **options):
    "使用内置的选中和未选中贴图编辑布尔值。"
    return ttk.Checkbutton(parent, text=text, variable=variable, command=command, **options)


def text_input(parent, *, search=False, **options):
    "可编辑的文本输入框，可显示搜索图标。"
    if search:
        options.setdefault("style", "Search.TEntry")
    return ttk.Entry(parent, **options)


def dropdown(parent, *, editable=False, **options):
    "可通过鼠标和键盘打开的下拉选择框。"
    options.setdefault("state", "normal" if editable else "readonly")
    return ttk.Combobox(parent, **options)


def slider(parent, *, minimum=0, maximum=100, **options):
    "水平滑块，通过 Tk 变量或回调读取数值。"
    return ttk.Scale(parent, from_=minimum, to=maximum, orient="horizontal", **options)


def progress(parent, **options):
    "基岩版经验条外观的进度条，使用 Tk 进度条接口。"
    return ttk.Progressbar(parent, **options)
