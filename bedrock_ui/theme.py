"基岩风格的桌面配色与 Tk 控件布局。"
import tkinter as tk
from tkinter import ttk

from bedrock_ui.skin import assign_element, pixel_icon, skin_for
from bedrock_ui.text_menu import install_text_menus

BG = "#313233"
CARD = "#444547"
FIELD = "#232426"
SIDEBAR = "#373839"
EDGE = "#151515"
RIM = "#767779"
INK = "#f5f5f5"
MUTED = "#c8c8c8"
PAPER = "#c6c6c6"
PAPER_INK = "#252525"
PAPER_MUTED = "#454545"
ACCENT = "#397434"
HOVER = "#4eba6b"
FOCUS = "#555858"
HIGHLIGHT = "#a8d77f"
FONT = "Microsoft YaHei UI"
BUTTON_NORMAL = ("normal_normal", (
    ("disabled", "disabledButton"), ("pressed", "normal_pressed"),
    ("focus", "desktop_button_focus"), ("active", "desktop_button_hover"),
))
BUTTON_PRIMARY = ("normal_hover", (
    ("disabled", "disabledButton"), ("pressed", "normal_pressed"),
))


def clear_readonly_dropdown_selection(event):
    # 页面可能在收到选择事件后马上禁用下拉框，直到后台查询结束。
    if event.widget.instate(("readonly",)) or event.widget.instate(("disabled",)):
        event.widget.selection_clear()


def configure_theme(window):
    window.configure(bg=BG)
    style = ttk.Style(window)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=INK, font=(FONT, 10),
                    selectbackground=ACCENT, selectforeground=INK)
    skin = skin_for(window)
    # 拉伸已预先扩展的贴图中心，使贴图铺满整个控件。
    skin.element(style, "Bedrock.Button.border", *BUTTON_NORMAL, tile_size=(192, 48))
    skin.element(style, "Bedrock.Primary.border", *BUTTON_PRIMARY, tile_size=(192, 48))
    for name, element, foreground, active, anchor, padding in (
        ("TButton", "Button", PAPER_INK, "#132118", "center", (11, 7)),
        ("GameLog.TButton", "Button", PAPER_INK, "#132118", "center", (10, 6)),
        ("Nav.TButton", "Button", PAPER_INK, "#132118", "w", (10, 10)),
        ("NavSelected.TButton", "Primary", "#132118", "#132118", "w", (10, 10)),
        ("Action.TButton", "Primary", "#132118", "#132118", "center", (11, 7)),
        ("Category.TButton", "Button", PAPER_INK, PAPER_INK, "center", (11, 7)),
        ("CategorySelected.TButton", "Primary", "#132118", "#132118", "center", (11, 7)),
        ("Icon.TButton", "Button", PAPER_INK, "#132118", "center", (5, 4)),
    ):
        style.layout(name, [(f"Bedrock.{element}.border", {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]}),
        ]})])
        style.configure(name, foreground=foreground, relief="flat", anchor=anchor,
                        padding=padding, font=(FONT, 10))
        x_pad, y_pad = padding
        style.map(name, foreground=[("disabled", "#e0e0e0"), ("pressed", PAPER_INK),
                                    ("active", active), ("focus", active)],
                  padding=[("pressed !disabled", (x_pad, y_pad + 1, x_pad, y_pad - 1))])
    skin.element(style, "Bedrock.Switch", "toggle_off",
                 (("disabled selected", "toggle_on"), ("disabled", "toggle_off"),
                  ("selected active", "toggle_on_hover"), ("selected focus", "toggle_on_hover"),
                  ("selected", "toggle_on"), ("active", "toggle_off_hover"),
                  ("focus", "toggle_off_hover")), scale=2, sliced=False)
    skin.element(style, "Bedrock.Checkbox", "checkbox_space",
                 (("disabled selected", "checkbox_checkDisabled"), ("disabled", "checkbox_spaceDisabled"),
                  ("selected active", "checkbox_checkHover"), ("selected focus", "checkbox_checkHover"),
                  ("selected", "checkbox_check"), ("active", "checkbox_spaceHover"),
                  ("focus", "checkbox_spaceHover")), scale=2, sliced=False)
    skin.element(style, "Bedrock.Radio", "radio_off",
                 (("disabled selected", "radio_on"), ("disabled", "radio_off"),
                  ("selected active", "radio_on_hover"), ("selected focus", "radio_on_hover"),
                  ("selected", "radio_on"), ("active", "radio_off_hover"),
                  ("focus", "radio_off_hover")), scale=2, sliced=False)
    for name, control, indicator in (("Switch.TCheckbutton", "Checkbutton", "Switch"),
                                     ("TCheckbutton", "Checkbutton", "Checkbox"),
                                     ("Property.TCheckbutton", "Checkbutton", "Checkbox"),
                                     ("TRadiobutton", "Radiobutton", "Radio")):
        style.layout(name, [(f"{control}.padding", {"sticky": "nswe", "children": [
            (f"Bedrock.{indicator}", {"side": "left"}),
            (f"{control}.label", {"side": "left", "sticky": "nswe"}),
        ]})])
        style.configure(name, foreground=INK, padding=(1, 0) if name == "Property.TCheckbutton" else (5, 4))
        style.map(name, background=[("disabled", BG), ("focus", FOCUS), ("active", FOCUS)],
                  foreground=[("disabled", "#a1a1a1")])

    skin.element(style, "Bedrock.Entry.field", "text_edit_base",
                 (("focus", "text_edit_hover"), ("active", "text_edit_hover")), tile_size=(160, 40))
    assign_element(style, "TEntry", "Entry.field", "Bedrock.Entry.field", source="TEntry")
    style.configure("TEntry", padding=(8, 6), foreground=INK, insertcolor=INK, fieldbackground="#5e5e5e")
    style.map("TEntry", foreground=[("disabled", MUTED), ("readonly", INK)])
    if pixel_icon(window, "magnifying_glass", 14):
        skin.element(style, "Bedrock.Search.icon", "magnifying_glass", scale=2, sliced=False)
        style.layout("Search.TEntry", [("Bedrock.Entry.field", {"sticky": "nswe", "children": [
            ("Entry.padding", {"sticky": "nswe", "children": [
                ("Bedrock.Search.icon", {"side": "left", "sticky": ""}),
                ("Entry.textarea", {"sticky": "nswe"}),
            ]}),
        ]})])
    style.configure("Search.TEntry", padding=(9, 7))

    skin.element(style, "Bedrock.Combo.field", "normal_normal",
                 (("disabled", "disabledButton"), ("pressed", "normal_pressed"),
                  ("focus", "desktop_button_focus"), ("active", "desktop_button_hover")), tile_size=(160, 40))
    skin.element(style, "Bedrock.Combo.downarrow", "dropdown_chevron", scale=2, sliced=False)
    style.layout("TCombobox", [("Bedrock.Combo.field", {"sticky": "nswe", "children": [
        ("Combobox.padding", {"sticky": "nswe", "children": [
            ("Bedrock.Combo.downarrow", {"side": "right", "sticky": ""}),
            ("Combobox.textarea", {"sticky": "nswe"}),
        ]}),
    ]})])
    style.configure("TCombobox", padding=(10, 6), foreground=PAPER_INK, postoffset=(0, 2, 0, 0),
                    fieldbackground=PAPER, background=PAPER, insertcolor=PAPER_INK)
    style.map("TCombobox", fieldbackground=[("readonly", PAPER)],
              foreground=[("disabled", "#e0e0e0"), ("readonly", PAPER_INK)])

    if not window.bind_class("TCombobox", "<<ComboboxSelected>>"):
        window.bind_class("TCombobox", "<<ComboboxSelected>>", clear_readonly_dropdown_selection)

    assign_element(style, "TSpinbox", "Spinbox.field", "Bedrock.Combo.field")
    style.configure("TSpinbox", padding=(8, 6), foreground=PAPER_INK, insertcolor=PAPER_INK,
                    fieldbackground=PAPER, background=PAPER, arrowcolor=PAPER_INK, arrowsize=11)
    style.map("TSpinbox", foreground=[("disabled", PAPER_MUTED), ("readonly", PAPER_INK)],
              fieldbackground=[("disabled", PAPER), ("readonly", PAPER)])
    style.configure("Inspector.TSpinbox", arrowsize=21)

    skin.element(style, "Bedrock.Combo.popup", "dropdown_background", tile_size=(144, 144))
    style.layout("ComboboxPopdownFrame", [("Bedrock.Combo.popup", {"sticky": "nswe"})])
    style.configure("ComboboxPopdownFrame", padding=3)
    # 选项色参考原版设置界面，同时保留 Tk 下拉框的交互。
    for option, setting in (("background", "#626262"), ("foreground", INK),
                            ("selectBackground", "#1f7a00"), ("selectForeground", "#ffffff"),
                            ("font", (FONT, 12)), ("borderWidth", 0), ("selectBorderWidth", 2)):
        window.option_add(f"*TCombobox*Listbox.{option}", setting)

    style.configure("Treeview", borderwidth=2, bordercolor=EDGE, background=CARD, fieldbackground=CARD,
                    foreground=INK, rowheight=29)
    style.configure("Treeview.Heading", foreground=PAPER_INK, background=PAPER,
                    lightcolor="#ffffff", darkcolor="#575757", bordercolor=EDGE,
                    padding=(6, 4), font=(FONT, 9, "bold"))
    style.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", INK)])
    style.configure("CheckList.Treeview", rowheight=36, indent=0)
    style.layout("CheckList.Treeview.Item", [("Treeitem.padding", {"sticky": "nswe", "children": [
        ("Treeitem.image", {"side": "left", "sticky": ""}),
        ("Treeitem.text", {"sticky": "nswe"}),
    ]})])

    skin.element(style, "Bedrock.Notebook.tab", "TabTopBack",
                 (("active", "TabTopBackHover"), ("selected", "TabTopFront")), fixed_size=(156, 34))
    assign_element(style, "TNotebook.Tab", "Notebook.tab", "Bedrock.Notebook.tab", source="TNotebook.Tab")
    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure("TNotebook.Tab", foreground=INK, padding=(13, 8, 13, 7))
    style.map("TNotebook.Tab", foreground=[("active", INK), ("selected", PAPER_INK)])

    for orientation in ("Vertical", "Horizontal"):
        root = f"Bedrock.{orientation}.Scrollbar"
        if orientation == "Vertical":
            skin.element(style, f"{root}.trough", "ScrollRail", tile_size=(10, 144), minimum=(10, 2))
            skin.element(style, f"{root}.thumb", "ScrollHandle", tile_size=(10, 144), minimum=(10, 20))
        else:
            skin.element(style, f"{root}.trough", "ScrollGutterWithBG", tile_size=(144, 10), minimum=(2, 10))
            skin.element(style, f"{root}.thumb", "ScrollBox", tile_size=(144, 10), minimum=(20, 10))
        style.layout(f"{orientation}.TScrollbar", [(f"{root}.trough", {
            "sticky": "nswe", "children": [(f"{root}.thumb", {"sticky": "nswe"})],
        })])
    skin.element(style, "Bedrock.Scale.trough", "slider_background", tile_size=(160, 24))
    skin.element(style, "Bedrock.Scale.slider", "slider_button_default",
                 (("disabled", "slider_button_locked"), ("active", "slider_button_hover"),
                  ("focus", "slider_button_hover")), scale=1, sliced=False)
    style.layout("Horizontal.TScale", [("Bedrock.Scale.trough", {"sticky": "we", "children": [
        ("Bedrock.Scale.slider", {"side": "left", "sticky": ""}),
    ]})])
    skin.element(style, "Bedrock.Progress.trough", "experiencebarempty", tile_size=(160, 40))
    skin.element(style, "Bedrock.Progress.pbar", "experiencebarfull", tile_size=(160, 40))
    style.layout("Horizontal.TProgressbar", [("Bedrock.Progress.trough", {
        "sticky": "nswe", "children": [("Bedrock.Progress.pbar", {"side": "left", "sticky": "ns"})],
    })])
    window.option_add("*Text.selectBackground", ACCENT)
    # 右键菜单暂时获得焦点时，文本仍以相同的绿色标出选区。
    window.option_add("*Text.inactiveSelectBackground", ACCENT)
    window.option_add("*Text.selectForeground", INK)
    install_text_menus(window._root())


def block_mark(parent):
    return pixel_icon(parent, "icon_crafting", 30)
