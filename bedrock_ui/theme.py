"使用现有基岩贴图定义 Qt 控件的桌面样式。"
from pathlib import Path
from tempfile import TemporaryDirectory

from bedrock_ui.qt_core import G, application
from bedrock_ui.skin import pixel_icon, skin_for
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

def configure_theme(window):
    window.configure(bg=BG)
    app = application()
    app.setFont(G.QFont(FONT, 10))
    if not hasattr(app, "bedrock_style_assets"):
        app.bedrock_style_assets = TemporaryDirectory(prefix="ha-menu-qt-style-")
    directory = Path(app.bedrock_style_assets.name)
    skin = skin_for(window)

    def texture(name, scale=2):
        filename = directory / f"{name}-{scale}.png"
        image, (left, top, right, bottom) = skin.scaled(name, scale)
        if not filename.exists():
            image.save(filename)
        return f'url("{filename.as_posix()}")', (top, right, bottom, left), image.size

    def sliced(name):
        url, edges, _ = texture(name)
        inset = " ".join(map(str, edges))
        borders = " ".join(f"{value}px" for value in edges)
        return f"border-width:{borders}; border-style:solid; border-image:{url} {inset} stretch stretch;"

    def indicator(name):
        url, _, (width, height) = texture(name)
        return f"image:{url}; width:{width}px; height:{height}px;"

    def rule(selector, style):
        return f"{selector} {{ {style} }}"

    rules = [
        rule("QWidget", f"color:{INK}; selection-background-color:{ACCENT}; selection-color:{INK};"),
        rule("QDialog", f"background:{BG};"),
        rule("QPushButton, QComboBox", sliced("normal_normal") + f"color:{PAPER_INK}; padding:5px 9px; min-height:16px;"),
        rule("QPushButton:hover, QComboBox:hover", sliced("desktop_button_hover")),
        rule("QPushButton:pressed", sliced("normal_pressed")),
        rule("QPushButton:disabled, QComboBox:disabled", sliced("disabledButton") + "color:#e0e0e0;"),
        rule('QPushButton[haStyle="Action.TButton"]:enabled, QPushButton[haStyle="NavSelected.TButton"]:enabled, QPushButton[haStyle="CategorySelected.TButton"]:enabled, QPushButton[haStyle="PortalPrimary.TButton"]:enabled',
             sliced("normal_hover") + "color:#132118;"),
        rule('QPushButton[haStyle="Nav.TButton"], QPushButton[haStyle="NavSelected.TButton"]',
             "text-align:left; padding:8px 8px;"),
        rule('QPushButton[haStyle="Icon.TButton"]', "padding:2px 3px;"),
        rule('QPushButton[haStyle="InspectorTool.TButton"]',
             f"border-image:none; border:1px solid transparent; background:transparent; color:{INK}; padding:0;"),
        rule('QPushButton[haStyle="InspectorTool.TButton"]:hover, QPushButton[haStyle="InspectorTool.TButton"]:focus',
             f"border-image:none; border:1px solid {RIM}; background:{FOCUS};"),
        rule('QPushButton[haStyle="Menu.TButton"]',
             "border-image:none; border:1px solid #333335; background:#333335; color:#fff; "
             "text-align:left; padding:5px 10px;"),
        rule('QPushButton[haStyle="Menu.TButton"]:hover, QPushButton[haStyle="Menu.TButton"]:focus',
             "border-image:none; border:1px solid #c4c4c4; background:#595b5d; color:#fff;"),
        rule('QPushButton[haStyle="Menu.TButton"]:disabled',
             "border-image:none; border:1px solid #333335; background:#333335; color:#a0a0a0;"),
        rule("QComboBox", "padding-right:29px; combobox-popup:0;"),
        rule("QComboBox::drop-down", "border:0; width:28px; subcontrol-origin:padding;"),
        rule("QComboBox::down-arrow", indicator("dropdown_chevron")),
        rule("QFrame#ha_dropdown_popup", "border:0; background:#626262;"),
        rule("QListView#ha_dropdown_options", sliced("dropdown_background") + f"color:{INK}; outline:0;"),
        rule("QListView#ha_dropdown_options::item", f"color:{INK}; background:#626262; min-height:23px; padding:2px 6px;"),
        rule("QListView#ha_dropdown_options::item:selected", "background:#1f7a00; color:#ffffff;"),
        rule("QLineEdit", sliced("text_edit_base") + f"background:#5e5e5e; color:{INK}; padding:5px 8px;"),
        rule("QLineEdit:focus", sliced("text_edit_hover")),
        rule('QToolButton[haSpinStep="true"]', f"background:{PAPER}; border:1px solid {EDGE}; padding:0;"),
        rule('QToolButton[haSpinStep="true"]:hover', "background:#eeeeee;"),
        rule('QToolButton[haSpinStep="true"]:pressed', "background:#a8a8a8;"),
        rule("QColorDialog QSpinBox, QColorDialog QSpinBox QLineEdit", f"color:{PAPER_INK};"),
        rule("QComboBox QLineEdit", f"border-image:none; border:0; background:transparent; color:{PAPER_INK}; padding:0;"),
        rule("QTextEdit, QPlainTextEdit, QTreeWidget, QListWidget", f"background:{CARD}; border:1px solid {RIM};"),
        rule("QTreeWidget::item, QListWidget::item", "min-height:27px; padding-left:2px;"),
        rule("QTreeWidget::item:selected, QListWidget::item:selected", f"background:{ACCENT}; color:{INK};"),
        rule("QHeaderView::section", f"background:{PAPER}; color:{PAPER_INK}; border:1px solid {EDGE}; padding:4px 5px;"),
        rule("QTabWidget, QTabBar", f"background:{BG};"),
        rule("QTabWidget::pane", f"border:1px solid {RIM};"),
        rule("QTabBar::tab", sliced("TabTopBack") + "padding:5px 12px; min-width:88px;"),
        rule("QTabBar::tab:selected", sliced("TabTopFront") + f"color:{PAPER_INK};"),
        rule("QTabBar::tab:hover:!selected", sliced("TabTopBackHover")),
        rule("QTabBar::close-button", indicator("close_button_default")),
        rule("QSplitter::handle", f"background:{BG};"),
        rule("QScrollBar:vertical", sliced("ScrollRail") + "width:9px; margin:0;"),
        rule("QScrollBar::handle:vertical", sliced("ScrollHandle") + "min-height:15px;"),
        rule("QScrollBar:horizontal", sliced("ScrollGutterWithBG") + "height:9px; margin:0;"),
        rule("QScrollBar::handle:horizontal", sliced("ScrollBox") + "min-width:15px;"),
        rule("QScrollBar::add-line, QScrollBar::sub-line", "width:0; height:0;"),
        rule("QScrollBar::add-page, QScrollBar::sub-page", "background:transparent;"),
        rule("QProgressBar", sliced("experiencebarempty")),
        rule("QProgressBar::chunk", sliced("experiencebarfull")),
        rule("QSlider::groove:horizontal", "height:20px; background:transparent;"),
        rule("QSlider::handle:horizontal", "width:20px; margin:-6px 0; background:transparent;"),
        rule("QSlider::groove:vertical", "width:20px; background:transparent;"),
        rule("QSlider::handle:vertical", "height:20px; margin:0 -6px; background:transparent;"),
        rule("QCheckBox, QRadioButton", "spacing:4px; padding:4px 5px;"),
        rule('QCheckBox[haStyle="Property.TCheckbutton"]', "padding:0 1px;"),
        rule("QGroupBox", f"border:1px solid {RIM}; margin-top:8px;"),
        rule("QGroupBox::title", "subcontrol-origin:margin; left:9px; padding:0 4px;"),
    ]
    for selector, off, on, hover_off, hover_on in (
        ("QCheckBox", "checkbox_space", "checkbox_check", "checkbox_spaceHover", "checkbox_checkHover"),
        ('QCheckBox[haStyle="Switch.TCheckbutton"]', "toggle_off", "toggle_on", "toggle_off_hover", "toggle_on_hover"),
        ("QRadioButton", "radio_off", "radio_on", "radio_off_hover", "radio_on_hover"),
    ):
        for suffix, name in (("unchecked", off), ("checked", on), ("unchecked:hover", hover_off), ("checked:hover", hover_on)):
            rules.append(rule(f"{selector}::indicator:{suffix}", indicator(name)))
    app.setStyleSheet("\n".join(rules))
    install_text_menus(window._root())


def block_mark(parent):
    return pixel_icon(parent, "icon_crafting", 30)
