"菜单按钮的基岩版点击音效。"
from pathlib import Path
import tkinter as tk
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
        self.enabled = tk.BooleanVar(window, value=settings.get(CLICK_SETTING) is not False)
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
        play = self.window.register(self.play)
        for kind in ("TButton", "TCheckbutton", "Button"):
            if kind == "Button":
                release = ('if {$::tk::Priv(buttonWindow) eq "%W" && $::tk::Priv(window) eq "%W"'
                           ' && [%W cget -state] ne "disabled"}')
                active = 'if {[%W cget -state] ne "disabled"}'
            else:
                release = "%W instate {pressed !disabled}"
                active = "%W instate !disabled"
            for event, condition in (("<ButtonRelease-1>", release), ("<space>", active), ("<<Invoke>>", active)):
                native = self.window.bind_class(kind, event)
                self.window.bind_class(kind, event, condition + " {" + play + "}\n" + native)

    def play(self):
        if self.enabled.get():
            try:
                winsound.PlaySound(str(CLICK_FILE), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            except RuntimeError:
                pass
