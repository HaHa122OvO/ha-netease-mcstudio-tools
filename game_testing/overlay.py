"跟随菜单启动的测试游戏窗口显示外置调试工具栏"
import ctypes
from ctypes import wintypes
from time import monotonic
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed
from bedrock_ui.qt_core import Qt

import pywintypes
import win32api
import win32con
import win32gui
import win32process

from desktop_tools.settings import read_settings, write_setting
from game_testing.debug import RENDER_RELOADS, UI_RELOAD, UI_RELOAD_LABEL
from bedrock_ui.skin import pixel_icon, texture_frame
from bedrock_ui.theme import BG, EDGE, INK, MUTED, RIM


POSITION_CHOICES = (
    ("左上", "上中", "右上"),
    ("左中", "正中", "右中"),
    ("左下", "下中", "右下"),
)
POSITIONS = {label: (column, row) for row, labels in enumerate(POSITION_CHOICES)
             for column, label in enumerate(labels)}
DEFAULT_POSITION = "右上"
POSITION_SETTING = "game_overlay_position"
USER32 = ctypes.WinDLL("user32", use_last_error=True)
WINDOW_EVENT_PROC = ctypes.WINFUNCTYPE(
    None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG,
    wintypes.DWORD, wintypes.DWORD)
USER32.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINDOW_EVENT_PROC,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
USER32.SetWinEventHook.restype = wintypes.HANDLE
USER32.UnhookWinEvent.argtypes = (wintypes.HANDLE,)
USER32.UnhookWinEvent.restype = wintypes.BOOL
USER32.GetDpiForWindow.argtypes = (wintypes.HWND,)
USER32.GetDpiForWindow.restype = wintypes.UINT


def save_overlay_position(path, position):
    write_setting(path, POSITION_SETTING, position)


def load_overlay_position(path):
    legacy = path.with_name("game_overlay_position.txt")
    try:
        legacy_value = legacy.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        legacy_value = None
    position = legacy_value if legacy_value in POSITIONS else DEFAULT_POSITION
    try:
        settings = read_settings(path)
        if POSITION_SETTING in settings:
            value = settings[POSITION_SETTING]
            return (value, True) if isinstance(value, str) and value in POSITIONS else (position, False)
        save_overlay_position(path, position)
    except (OSError, ValueError):
        return position, False
    if legacy_value in POSITIONS:
        try:
            legacy.unlink(missing_ok=True)
        except OSError:
            pass
    return position, True


def overlay_bounds(client, size, position):
    left, top, width, height = client
    dx = max(width - size[0], 0)
    dy = max(height - size[1], 0)
    margin_x, margin_y = min(10, dx // 2), min(10, dy // 2)
    column, row = POSITIONS[position]
    x = left + (margin_x, dx // 2, dx - margin_x)[column]
    y = top + (margin_y, dy // 2, dy - margin_y)[row]
    return x, y, *size


def panel_bounds(client, button, size, position):
    left, top, width, height = client
    x, y, button_width, button_height = button
    panel_width, panel_height = size
    column, row = POSITIONS[position]
    gap = 5
    align_x = (x, x + (button_width - panel_width) // 2, x + button_width - panel_width)[column]
    below, above = y + button_height + gap, y - panel_height - gap
    vertical = (above, below) if row == 2 else (below, above)
    for panel_y in vertical:
        if top <= panel_y <= top + height - panel_height:
            panel_x = max(left, min(align_x, left + width - panel_width))
            return panel_x, panel_y, *size
    right, leftward = x + button_width + gap, x - panel_width - gap
    horizontal = (leftward, right) if column == 2 else (right, leftward)
    for panel_x in horizontal:
        if left <= panel_x <= left + width - panel_width:
            middle = y + (button_height - panel_height) // 2
            panel_y = max(top, min(middle, top + height - panel_height))
            return panel_x, panel_y, *size
    panel_x = max(left, min(align_x, left + width - panel_width))
    panel_y = max(top, min(vertical[0], top + height - panel_height))
    return panel_x, panel_y, *size


class _Animation:
    def __init__(self, window):
        self.window = window
        self.job = None
        self.generation = 0

    def stop(self):
        self.generation += 1
        if self.job is not None:
            self.window.after_cancel(self.job)
            self.job = None

    def play(self, duration, draw, finish=None):
        self.stop()
        generation = self.generation
        started = monotonic()

        def tick():
            self.job = None
            fraction = min(1.0, (monotonic() - started) / duration)
            draw(fraction * fraction * (3.0 - 2.0 * fraction))
            if self.generation != generation:
                return
            if fraction < 1.0:
                self.job = self.window.after(16, tick)
            elif finish is not None:
                finish()

        tick()


class GameOverlay:
    def __init__(self, owner, tabs, show_logs, settings_file=None):
        self.owner = owner
        self.tabs = tabs
        self.show_logs = show_logs
        self.settings_file = settings_file
        self.position, self.position_saved = (load_overlay_position(settings_file) if settings_file is not None
                                              else (DEFAULT_POSITION, True))
        self.window = None
        self.popup = None
        self.hwnd = None
        self.panel_hwnd = None
        self.panel_bounds = None
        self.panel_opacity = 0.0
        self.game_window = None
        self.tab = None
        self.expanded = False
        self.key_down = False
        self.bounds = None
        self.closed = False
        self.event_job = None
        self.needs_foreground_check = False
        self.window_hooks = ()
        self.event_callback = WINDOW_EVENT_PROC(self.on_window_event)
        self.foreground_hook = self.watch_events(win32con.EVENT_SYSTEM_FOREGROUND, win32con.EVENT_SYSTEM_FOREGROUND)
        self.poll_job = owner.after(180, self.poll)
        owner.bind("<Destroy>", self.close, add="+")

    def watch_events(self, first, last, pid=0):
        return USER32.SetWinEventHook(first, last, None, self.event_callback, pid, 0,
                                      win32con.WINEVENT_OUTOFCONTEXT)

    def watch_game_window(self, pid):
        self.window_hooks = (
            self.watch_events(win32con.EVENT_SYSTEM_MINIMIZESTART, win32con.EVENT_SYSTEM_MINIMIZEEND, pid),
            self.watch_events(win32con.EVENT_OBJECT_DESTROY, win32con.EVENT_OBJECT_LOCATIONCHANGE, pid),
        )

    def stop_watching_game(self):
        for hook in self.window_hooks:
            if hook:
                USER32.UnhookWinEvent(hook)
        self.window_hooks = ()

    def on_window_event(self, _hook, event, hwnd, object_id, child_id, _thread, _timestamp):
        if self.closed:
            return
        if event != win32con.EVENT_SYSTEM_FOREGROUND:
            if not self.game_window or hwnd != self.game_window or object_id != win32con.OBJID_WINDOW or child_id:
                return
            if event not in (win32con.EVENT_OBJECT_LOCATIONCHANGE, win32con.EVENT_OBJECT_DESTROY,
                             win32con.EVENT_OBJECT_HIDE, win32con.EVENT_OBJECT_SHOW,
                             win32con.EVENT_SYSTEM_MINIMIZESTART, win32con.EVENT_SYSTEM_MINIMIZEEND):
                return
        if event != win32con.EVENT_OBJECT_LOCATIONCHANGE:
            self.needs_foreground_check = True
        if self.event_job is None:
            self.event_job = self.owner.after_idle(self.handle_window_events)

    def handle_window_events(self):
        self.event_job = None
        check_foreground, self.needs_foreground_check = self.needs_foreground_check, False
        if check_foreground:
            try:
                self.update()
            except pywintypes.error:
                self.hide()
        else:
            self.reposition()

    def close(self, _event=None):
        if self.closed:
            return
        self.closed = True
        self.stop_watching_game()
        if self.foreground_hook:
            USER32.UnhookWinEvent(self.foreground_hook)
            self.foreground_hook = None
        for job in (self.poll_job, self.event_job):
            if job is not None:
                self.owner.after_cancel(job)
        if self.window is not None:
            self.hide()
            self.popup.destroy()
            self.window.destroy()

    def new_window(self):
        # 独立工具窗口可随游戏显示，即使开发菜单已经最小化。
        window = widgets.Toplevel()
        window.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        window.setAttribute(Qt.WA_ShowWithoutActivating)
        window.withdraw()
        window.configure(bg=BG, highlightthickness=1, highlightbackground=RIM)
        return window

    def build(self):
        self.window = self.new_window()
        self.popup = self.new_window()
        self.fade = _Animation(self.popup)
        self.menu_icon = pixel_icon(self.window, "menu_threebars", 19) or pixel_icon(self.window, "gear", 19)
        self.toggle = themed.Button(self.window, text="" if self.menu_icon else "≡", image=self.menu_icon or "",
                                 style="Icon.TButton", command=self.toggle_panel, takefocus=False)
        self.toggle.pack(fill="both", expand=True)
        self.panel = widgets.Frame(self.popup, bg=BG, padx=7, pady=6,
                              highlightthickness=1, highlightbackground=EDGE)
        self.panel.pack(fill="both", expand=True)
        texture_frame(self.panel, "button_inside_dark")
        widgets.Label(self.panel, text="开发测试", bg=BG, fg=INK, anchor="w",
                 font=("Microsoft YaHei UI", 10, "bold")).pack(fill="x", pady=(0, 6))
        self.commands = []
        for action, label in (("reload", "热更脚本"), ("restart", "重载存档"),
                              (UI_RELOAD, UI_RELOAD_LABEL), *RENDER_RELOADS.items()):
            button = themed.Button(self.panel, text=label, takefocus=False,
                                command=lambda selected=action: self.tab.send("client", selected) if self.tab else None)
            button.pack(fill="x", pady=(0, 4))
            self.commands.append((action, button))
        themed.Button(self.panel, text="查看日志", command=self.open_logs, takefocus=False).pack(fill="x", pady=(0, 4))
        self.position_button = themed.Button(self.panel, command=self.toggle_positions, takefocus=False)
        self.position_button.pack(fill="x")
        self.position_grid = themed.Frame(self.panel)
        self.position_choices = {}
        for label, (column, row) in POSITIONS.items():
            choice = themed.Button(self.position_grid, text=label, width=5, padding=(4, 3), takefocus=False,
                                command=lambda selected=label: self.select_position(selected))
            choice.grid(row=row, column=column, sticky="ew", padx=1, pady=1)
            self.position_grid.columnconfigure(column, weight=1)
            self.position_choices[label] = choice
        self.update_position_choices()
        self.status = widgets.Label(self.panel, anchor="nw", justify="left", wraplength=164, bg=BG, fg=MUTED,
                               font=("Microsoft YaHei UI", 9), width=22, height=3)
        self.status.pack(fill="x", pady=(6, 0))
        widgets.Label(self.panel, text="Ctrl+Shift+F8 展开 / 收起", anchor="w", bg=BG, fg=MUTED,
                 font=("Microsoft YaHei UI", 8)).pack(fill="x", pady=(4, 0))
        self.button_size = self.required_size(self.window)
        self.menu_size = self.required_size(self.popup)
        self.hwnd = self.window_handle(self.window)
        self.panel_hwnd = self.window_handle(self.popup)
        self.apply_window_style(self.hwnd)
        self.apply_window_style(self.panel_hwnd, layered=True)

    @staticmethod
    def window_handle(window):
        frame = int(window.wm_frame(), 0)
        return win32gui.GetAncestor(frame, win32con.GA_ROOT) or frame

    @staticmethod
    def required_size(window):
        return window.winfo_reqwidth(), window.winfo_reqheight()

    @staticmethod
    def apply_window_style(hwnd, *, layered=False):
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        style |= win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOOLWINDOW
        if layered:
            style |= win32con.WS_EX_LAYERED
        win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style)

    def set_opacity(self, amount):
        try:
            win32gui.SetLayeredWindowAttributes(self.panel_hwnd, 0, round(amount * 255), win32con.LWA_ALPHA)
        except pywintypes.error:
            self.hide()
        else:
            self.panel_opacity = amount

    @staticmethod
    def pressed_shortcut():
        return all(win32api.GetAsyncKeyState(vk) & 0x8000
                   for vk in (win32con.VK_CONTROL, win32con.VK_SHIFT, win32con.VK_F8))

    def foreground_test(self):
        tabs = tuple(self.tabs())
        if not tabs:
            return None
        foreground = win32gui.GetForegroundWindow()
        if foreground and foreground in (self.hwnd, self.panel_hwnd):
            foreground = self.game_window
        if not foreground or win32gui.IsIconic(foreground) or not win32gui.IsWindowVisible(foreground):
            return None
        _, pid = win32process.GetWindowThreadProcessId(foreground)
        for tab in tabs:
            session = tab.session
            if (session.process.pid == pid and session.debug is not None
                    and session.exit_state != "closing" and session.process.poll() is None):
                owner = win32gui.GetAncestor(foreground, win32con.GA_ROOTOWNER)
                if (owner and owner != foreground and win32gui.IsWindowVisible(owner)
                        and not win32gui.IsIconic(owner) and win32process.GetWindowThreadProcessId(owner)[1] == pid):
                    return tab, owner
                return tab, foreground
        return None

    def update_position_choices(self):
        self.position_button.configure(text=f"按钮位置 · {self.position}")
        for label, button in self.position_choices.items():
            button.configure(style="Action.TButton" if label == self.position else "TButton")

    def toggle_positions(self):
        if self.position_grid.winfo_manager():
            self.position_grid.pack_forget()
        else:
            self.position_grid.pack(fill="x", before=self.status, pady=(4, 0))
        self.menu_size = self.required_size(self.popup)
        self.reposition()

    def select_position(self, position):
        self.position = position
        self.set_expanded(False, animate=False)
        self.update_position_choices()
        if self.settings_file is not None:
            try:
                save_overlay_position(self.settings_file, position)
            except (OSError, ValueError):
                self.position_saved = False
            else:
                self.position_saved = True
        self.reposition()

    def hide_panel(self):
        self.fade.stop()
        self.popup.withdraw()
        self.panel_opacity = 0.0
        self.panel_bounds = None
        if self.position_grid.winfo_manager():
            self.position_grid.pack_forget()
            self.menu_size = self.required_size(self.popup)

    def set_expanded(self, expanded, *, animate=True):
        if self.expanded == expanded and animate:
            return
        self.expanded = expanded
        icon = "" if expanded else self.menu_icon or ""
        self.toggle.configure(text="×" if expanded else "" if icon else "≡", image=icon)
        if not expanded and not animate:
            self.hide_panel()
            return
        if expanded:
            if self.tab is not None:
                self.update_status()
            self.reposition()
        if self.tab is None:
            return
        start = self.panel_opacity
        end = 1.0 if expanded else 0.0
        if animate and start != end:
            self.fade.play(0.16 if expanded else 0.12, lambda factor: self.set_opacity(start + (end - start) * factor),
                           None if expanded else self.hide_panel)
        elif expanded:
            self.set_opacity(end)
        else:
            self.hide_panel()

    def toggle_panel(self):
        if self.tab is not None:
            self.set_expanded(not self.expanded)

    def open_logs(self):
        if self.tab is not None:
            tab = self.tab
            self.hide()
            self.show_logs(tab)

    def hide(self):
        if self.tab is None:
            return
        self.set_expanded(False, animate=False)
        self.window.withdraw()
        self.stop_watching_game()
        self.tab = self.game_window = self.bounds = None
        self.key_down = False

    def update_status(self):
        enabled = {action for side, action, button in self.tab.debug_actions
                   if side == "client" and not button.instate(("disabled",))}
        for action, button in self.commands:
            state = ("!disabled",) if action in enabled else ("disabled",)
            if not button.instate(state):
                button.state(state)
        status = self.tab.debug_status.get()
        if not self.position_saved:
            status += "\n按钮位置未保存"
        if status != self.status.cget("text"):
            self.status.configure(text=status)

    def reposition(self):
        if self.tab is not None:
            try:
                self.place_window()
            except pywintypes.error:
                self.hide()

    def place_window(self):
        if not win32gui.IsWindowVisible(self.game_window) or win32gui.IsIconic(self.game_window):
            self.hide()
            return
        _, _, width, height = win32gui.GetClientRect(self.game_window)
        if width <= 0 or height <= 0:
            self.hide()
            return
        left, top = win32gui.ClientToScreen(self.game_window, (0, 0))
        client = (left, top, width, height)
        scale = (USER32.GetDpiForWindow(self.game_window) or 96) / 96
        size = tuple(round(value * scale) for value in self.button_size)
        bounds = overlay_bounds(client, size, self.position)
        if bounds != self.bounds:
            self.hwnd = self.place_surface(self.window, self.hwnd, bounds)
            self.bounds = bounds
        if self.expanded or self.popup.isVisible():
            size = tuple(round(value * scale) for value in self.menu_size)
            bounds = panel_bounds(client, self.bounds, size, self.position)
            if bounds != self.panel_bounds:
                self.panel_hwnd = self.place_surface(self.popup, self.panel_hwnd, bounds, layered=True)
                self.panel_bounds = bounds

    def place_surface(self, widget, hwnd, bounds, *, layered=False):
        flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOOWNERZORDER
        above = self.hwnd if layered else win32con.HWND_TOPMOST
        if not widget.isVisible():
            # HWND 坐标与游戏客户区都来自 Win32，避免 Qt 逻辑坐标在高 DPI 下偏移。
            win32gui.SetWindowPos(hwnd, above, *bounds, flags)
            if layered:
                win32gui.SetLayeredWindowAttributes(hwnd, 0, round(self.panel_opacity * 255), win32con.LWA_ALPHA)
            widget.deiconify()
            hwnd = self.window_handle(widget)
            self.apply_window_style(hwnd, layered=layered)
            if layered:
                win32gui.SetLayeredWindowAttributes(hwnd, 0, round(self.panel_opacity * 255), win32con.LWA_ALPHA)
        else:
            flags |= win32con.SWP_NOZORDER
        win32gui.SetWindowPos(hwnd, above, *bounds, flags)
        return hwnd

    def update(self):
        foreground = self.foreground_test()
        if foreground is None:
            self.hide()
            return
        tab, game_window = foreground
        if self.window is None:
            self.build()
        down = self.pressed_shortcut()
        if tab is not self.tab or game_window != self.game_window:
            self.hide()
            self.tab, self.game_window = tab, game_window
            self.watch_game_window(tab.session.process.pid)
            self.reposition()
        elif not self.window_hooks or not self.window_hooks[-1]:
            self.reposition()
        if self.tab is None:
            return
        if down and not self.key_down:
            self.set_expanded(not self.expanded)
        self.key_down = down
        if self.expanded:
            self.update_status()

    def poll(self):
        self.poll_job = None
        if self.closed:
            return
        try:
            self.update()
        except pywintypes.error:
            # 游戏窗口在切换显示模式或退出时可能刚好失效
            self.hide()
        self.poll_job = self.owner.after(55 if self.tab is not None else 180, self.poll)
