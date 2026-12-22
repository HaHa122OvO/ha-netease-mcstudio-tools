"从启动器向已管理的本地游戏发送原生 JSON UI 重载按键。"
import pywintypes
import win32api
import win32con
import win32gui
import win32process

from game_testing.debug import require_ui_initialized


def game_window(session):
    process = session.process
    if process.poll() is not None or session.exit_state == "closing":
        raise ValueError("测试游戏已退出或正在退出")
    foreground = win32gui.GetForegroundWindow()
    windows = []

    def collect(hwnd, _):
        try:
            if (win32process.GetWindowThreadProcessId(hwnd)[1] == process.pid
                    and win32gui.IsWindowVisible(hwnd) and not win32gui.GetWindow(hwnd, win32con.GW_OWNER)):
                windows.append(hwnd)
        except pywintypes.error:
            # 窗口可能在枚举过程中关闭。
            pass
        return True

    try:
        win32gui.EnumWindows(collect, None)
        windows = [hwnd for hwnd in windows if not win32gui.IsIconic(hwnd)]
        if not windows:
            raise ValueError("测试游戏窗口尚未显示，或已最小化")
        if foreground in windows:
            return foreground

        def area(hwnd):
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            return (right - left) * (bottom - top)

        return max(windows, key=area)
    except pywintypes.error as error:
        raise ValueError("无法定位当前测试游戏窗口") from error


def post_reload_shortcut(session, hwnd):
    require_ui_initialized(session)

    def post(key, down):
        scan = win32api.MapVirtualKey(key, 0)
        flags = 1 | scan << 16
        if not down:
            flags |= 3 << 30
        if flags >= 1 << 31:
            flags -= 1 << 32
        win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN if down else win32con.WM_KEYUP, key, flags)

    try:
        if (session.process.poll() is not None or session.exit_state == "closing"
                or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd)
                or win32process.GetWindowThreadProcessId(hwnd)[1] != session.process.pid):
            raise ValueError("同步期间游戏窗口已变化，请重新重载")
        post(win32con.VK_CONTROL, True)
        try:
            post(ord("R"), True)
            post(ord("R"), False)
        finally:
            post(win32con.VK_CONTROL, False)
    except pywintypes.error as error:
        raise ValueError("无法向测试游戏窗口发送 Ctrl+R") from error


def reload_game_ui(session):
    require_ui_initialized(session)
    hwnd = game_window(session)
    result = session.debug.reload_ui(lambda: post_reload_shortcut(session, hwnd),
                                     lambda: session.process.poll() is None and session.exit_state != "closing")
    return {"id": session.world.name, "side": "client", **result}
