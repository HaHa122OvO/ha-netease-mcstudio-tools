"菜单按钮的基岩版点击音效。"
from pathlib import Path
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui import qt_core
import winsound

from desktop_tools.settings import read_settings, write_setting
from bedrock_ui.dialogs import messagebox


CLICK_FILE = Path(__file__).resolve().parents[1] / "bedrock_sounds" / "click.wav"
CLICK_SETTING = "ui_click_sound"


class ClickSound:
    def __init__(self, window, settings_file):
        self.window = window
        self.settings_file = settings_file
        try:
            settings = read_settings(settings_file) if settings_file is not None else {}
        except (OSError, ValueError):
            settings = {}
        self.enabled = widgets.BooleanVar(window, value=settings.get(CLICK_SETTING) is not False)
        self.bind_buttons()

    def save(self):
        if self.settings_file is None:
            return
        enabled = self.enabled.get()
        try:
            write_setting(self.settings_file, CLICK_SETTING, enabled)
        except (OSError, ValueError):
            self.enabled.set(not enabled)
            messagebox.showerror("按钮点击音效", "无法保存设置。", parent=self.window)

    def bind_buttons(self):
        qt_core.click_sound = self.play

    def play(self):
        if self.enabled.get():
            try:
                winsound.PlaySound(str(CLICK_FILE), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            except RuntimeError:
                pass
