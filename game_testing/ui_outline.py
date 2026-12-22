"在测试游戏客户区显示控件轮廓，并读取该窗口内的点选。"
from ctypes import wintypes
from math import isfinite

import pywintypes
import win32con
import win32gui
import win32process

from bedrock_ui.qt_core import G, Qt, W

DEFAULT_OUTLINE_WIDTH = 5


class OutlineWindow(W.QWidget):
    def __init__(self, pick, *, capture_clicks=True, line_width=DEFAULT_OUTLINE_WIDTH):
        flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        if not capture_clicks:
            flags |= Qt.WindowTransparentForInput
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.pick = pick
        self.outline = None
        self.capture_clicks = capture_clicks
        self.line_width = line_width

    def paintEvent(self, _event):
        painter = G.QPainter(self)
        # Win32 分层窗口会让全透明像素漏过点击，非零 alpha 保留命中区域。
        if self.capture_clicks:
            painter.fillRect(self.rect(), G.QColor(0, 0, 0, 26))
        if self.outline:
            logical, rect = self.outline
            bounds = pixel_bounds((0, 0, self.width(), self.height()), logical, rect)
            if bounds:
                x, y, w, h = bounds
                # 边框留在控件内，小控件保留可辨认的内容区域。
                width = min(self.line_width, max(1, min(w, h) // 3))
                color = G.QColor("#ff2828")
                painter.fillRect(x, y, w, width, color)
                painter.fillRect(x, y + h - width, w, width, color)
                painter.fillRect(x, y, width, h, color)
                painter.fillRect(x + w - width, y, width, h, color)
        painter.end()

    def nativeEvent(self, event_type, message):
        event = wintypes.MSG.from_address(int(message))
        if self.capture_clicks and event.message == win32con.WM_NCHITTEST:
            return True, win32con.HTCLIENT
        if event.message == win32con.WM_MOUSEACTIVATE:
            return True, win32con.MA_NOACTIVATE
        return super().nativeEvent(event_type, message)

    def mousePressEvent(self, event):
        if not self.capture_clicks:
            event.ignore()
            return
        event.accept()
        if event.button() == Qt.LeftButton:
            position = event.position()
            if 0 <= position.x() < self.width() and 0 <= position.y() < self.height():
                self.pick((position.x() / self.width(), position.y() / self.height()))

    def mouseReleaseEvent(self, event):
        event.accept()

    def mouseDoubleClickEvent(self, event):
        event.accept()

    def contextMenuEvent(self, event):
        event.accept()


def pixel_bounds(client, logical, rect):
    """把游戏 UI 逻辑坐标映射到 Win32 客户区，并裁到窗口内。"""
    left, top, width, height = client
    ui_width, ui_height = logical
    x, y, w, h = rect
    if not all(isfinite(value) for value in (x, y, w, h, ui_width, ui_height)) or (
            min(width, height, ui_width, ui_height, w, h) <= 0):
        return None
    sx, sy = width / ui_width, height / ui_height
    x1, y1 = max(0, round(x * sx)), max(0, round(y * sy))
    x2, y2 = min(width, round((x + w) * sx)), min(height, round((y + h) * sy))
    return (left + x1, top + y1, x2 - x1, y2 - y1) if x2 > x1 and y2 > y1 else None


class UiOutline:
    def __init__(self, owner, session, selected, pick):
        self.owner, self.session, self.selected, self.pick = owner, session, selected, pick
        self.window = None
        self.job = None
        self.bounds = None
        self.capture_clicks = True
        self.line_width = DEFAULT_OUTLINE_WIDTH
        owner.bind("<Destroy>", self.close, add="+")

    def start(self):
        if self.job is None:
            self.job = self.owner.after(32, self.poll)

    def stop(self):
        if self.job is not None:
            self.owner.after_cancel(self.job)
            self.job = None
        self.hide()

    def close(self, _event=None):
        self.stop()
        if self.window is not None:
            self.window.deleteLater()
            self.window = None

    def hide(self):
        if self.window is not None:
            self.window.hide()
        self.bounds = None

    def set_capture(self, enabled):
        self.capture_clicks = enabled
        if self.window is not None:
            self.hide()
            self.window.capture_clicks = enabled
            # Qt 更新原生窗口的输入穿透，红框仍可独立绘制。
            self.window.setWindowFlag(Qt.WindowTransparentForInput, not enabled)
            self.window.update()

    def set_line_width(self, width):
        self.line_width = width
        if self.window is not None:
            self.window.line_width = width
            self.window.update()

    def poll(self):
        if self.session.process.poll() is not None or self.session.exit_state == "closing":
            self.stop()
            return
        self.job = self.owner.after(32, self.poll)
        if self.owner.isMinimized() or not self.owner.winfo_viewable():
            self.hide()
            return
        try:
            hwnd = win32gui.GetForegroundWindow()
            if not hwnd or win32process.GetWindowThreadProcessId(hwnd)[1] != self.session.process.pid:
                self.hide()
                return
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            width, height = right - left, bottom - top
            if width <= 0 or height <= 0:
                self.hide()
                return
            x, y = win32gui.ClientToScreen(hwnd, (left, top))
            bounds = x, y, width, height
            logical, rect = self.selected()
            outline = (logical, rect) if logical and rect else None
            if not self.capture_clicks and outline is None:
                self.hide()
                return
            if self.window is None:
                self.window = OutlineWindow(self.pick, capture_clicks=self.capture_clicks, line_width=self.line_width)
            if self.window.outline != outline:
                self.window.outline = outline
                self.window.update()
            if bounds != self.bounds:
                self.window.show()
                win32gui.SetWindowPos(int(self.window.winId()), win32con.HWND_TOPMOST, *bounds,
                                      win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)
                self.bounds = bounds
        except pywintypes.error:
            self.hide()
