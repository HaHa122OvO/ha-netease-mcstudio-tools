# -*- coding: utf-8 -*-
"哈哈开发菜单的 Windows 界面"
import json
import os
import secrets
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk

from bedrock_ui.skin import icon_tooltip, texture_frame
from bedrock_ui.motion import PageTransition
from bedrock_ui.sound import ClickSound
from creator_platform.portal import CreatorPortalPage
from bedrock_ui.dialogs import messagebox
from desktop_tools.developer_tools import DeveloperTools, ICON, TITLE
from bedrock_ui.widgets import button as menu_button, toggle
from bedrock_ui.theme import BG, CARD, EDGE, INK, PAPER, PAPER_INK, SIDEBAR, block_mark, configure_theme
from work_library.export_source import legacy_parser
from work_library.library import DEFAULT_DOWNLOAD, STATE, ProjectLibrary, preview_export, read_json
from desktop_tools.local_mcp import LocalMcp
from game_testing.log import GameLogPage, game_session_info
from game_testing.overlay import GameOverlay
from performance.commands import PerformanceCommands
from performance.page import PerformancePage
from game_testing.commands import run_game_test_action
from game_testing.launcher import find_game_exe, launch_project_test
from desktop_tools.python_test import PYTHON_TEST_WORKER, PythonTestPage, run_python_worker


class CleanerWindow:
    def __init__(self, window, start_mcp=True, scan_library=True, *, settings_file=None):
        self.window = window
        self.mcp = None
        self.mcp_launch_lock = threading.Lock()
        self.closing = False
        self.game_sessions = {}
        self.mcp_results = queue.Queue()
        self.mcp_settings = STATE.with_name("mcp.json")
        settings = read_json(self.mcp_settings) if start_mcp else {}
        self.mcp_token = settings.get("token") or secrets.token_urlsafe(24)
        if not isinstance(self.mcp_token, str) or not self.mcp_token.isascii():
            self.mcp_token = secrets.token_urlsafe(24)
        self.mcp_enabled = tk.BooleanVar(value=bool(start_mcp and settings.get("enabled", True)))
        self.mcp_status = tk.StringVar(value="MCP 已关闭")
        self.results = queue.Queue()
        self.busy = False
        self.status = tk.StringVar(value="请选择要清理的模组 ZIP")
        window.title(TITLE)
        window.iconbitmap(str(ICON))
        window.geometry("1180x760")
        window.minsize(900, 690)
        window.protocol("WM_DELETE_WINDOW", self.close)
        configure_theme(window)
        self.click_sound = ClickSound(window, settings_file)
        self.mod_editor = None
        self.project_editors = {}
        self.editor_project = None
        self.shell = shell = tk.Frame(window, bg=PAPER, padx=7, pady=7)
        shell.pack(fill="both", expand=True)
        texture_frame(shell, "background_panel")
        header = tk.Frame(shell, bg=PAPER, padx=14, pady=5)
        header.pack(fill="x", pady=(0, 3))
        self.block_mark = block_mark(header)
        tk.Label(header, text=TITLE, image=self.block_mark or "", compound="left", padx=5,
                 bg=PAPER, fg=PAPER_INK, font=("Microsoft YaHei UI", 13, "bold")).pack(side="left")
        self.page_title = tk.Label(header, bg=PAPER, fg=PAPER_INK, font=("Microsoft YaHei UI", 11))
        self.page_title.pack(side="right")
        self.workspace = workspace = tk.Frame(shell, bg=BG, highlightbackground=EDGE, highlightthickness=2)
        workspace.pack(fill="both", expand=True)
        sidebar = tk.Frame(workspace, bg=SIDEBAR, width=176, padx=9, pady=12)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        self.navigation = {}
        self.page_titles = {}
        for key, label, icon in (
            ("library", "作品库", "world_glyph_color_2x"), ("creator_portal", "开发者平台", "icon_book_writable"),
            ("tools", "开发工具", "icon_iron_pickaxe"), ("logs", "游戏日志", "icon_sign"),
            ("python", "执行 Python", "icon_crafting"), ("performance", "性能监测", "icon_timer"),
        ):
            button = menu_button(sidebar, label, lambda page=key: self.show_page(page),
                                 style="Nav.TButton", icon=icon)
            button.pack(fill="x", pady=(0, 5))
            self.navigation[key] = button
            self.page_titles[key] = label
        resources = menu_button(sidebar, "原版资源包", self.open_vanilla_ui,
                                style="Nav.TButton", icon="storageIconColor")
        resources.pack(fill="x", pady=(12, 0))
        icon_tooltip(resources, "打开本机的原版 JSON UI 贴图目录")
        tk.Frame(workspace, bg=EDGE, width=2).pack(side="left", fill="y")
        self.content = tk.Frame(workspace, bg=BG)
        self.content.pack(side="left", fill="both", expand=True)
        self.page_transition = PageTransition(self.content)
        library = tk.Frame(self.content, bg=BG)
        panel = ttk.Frame(self.content, padding=22)
        logs = ttk.Frame(self.content, padding=18)
        python_panel = ttk.Frame(self.content, padding=18)
        performance = ttk.Frame(self.content, padding=18)
        creator_portal = ttk.Frame(self.content, padding=18)
        self.creator_portal = None
        self.pages = {"library": library, "creator_portal": creator_portal, "tools": panel, "logs": logs, "python": python_panel,
                      "performance": performance}
        self.performance = PerformancePage(performance, lambda: self.game_sessions.copy().values())
        self.performance_commands = PerformanceCommands(lambda: self.game_sessions.copy().values())
        self.game_logs = GameLogPage(logs)
        self.game_overlay = GameOverlay(window, lambda: () if self.closing else self.game_logs.tabs.values(),
                                        self.show_overlay_logs, settings_file)
        self.python_test = PythonTestPage(python_panel)
        self.library = ProjectLibrary(self, library, scan=scan_library)
        ttk.Label(panel, text="开发工具", font=("Microsoft YaHei UI", 19, "bold")).pack(anchor="w", pady=(0, 12))
        self.tools = DeveloperTools(self, panel)
        mcp_row = ttk.Frame(panel)
        mcp_row.pack(fill="x", pady=(0, 8))
        toggle(mcp_row, "启用本机 MCP", self.mcp_enabled,
                        command=self.toggle_mcp).pack(side="left")
        ttk.Label(mcp_row, textvariable=self.mcp_status).pack(side="left", padx=8)
        toggle(mcp_row, "按钮点击音效", self.click_sound.enabled, command=self.click_sound.save).pack(side="left", padx=(14, 0))
        ttk.Button(mcp_row, text="复制 MCP 连接配置", command=self.copy_mcp).pack(side="right")
        log_frame = ttk.Frame(panel)
        log_frame.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(log_frame)
        scrollbar.pack(side="right", fill="y")
        self.log = tk.Text(log_frame, wrap="char", font=("Microsoft YaHei UI", 10),
                           background=CARD, foreground=INK, highlightthickness=0,
                           relief="solid", borderwidth=1, padx=9, pady=7, state="disabled",
                           yscrollcommand=scrollbar.set)
        self.log.pack(side="left", fill="both", expand=True)
        scrollbar.configure(command=self.log.yview)
        ttk.Label(panel, textvariable=self.status).pack(anchor="w", pady=(8, 0))
        self.show_page("library")
        if self.mcp_enabled.get():
            self.toggle_mcp()
        self.window.after(150, self.poll_game_tests)

    def open_vanilla_ui(self):
        download = self.library.location.download if self.library.location else DEFAULT_DOWNLOAD
        try:
            executable = find_game_exe(download)
            if executable is None:
                raise ValueError("找不到当前 MC Studio 的游戏开发端")
            ui_textures = executable.parent / "data" / "resource_packs" / "vanilla" / "textures" / "ui"
            if not ui_textures.is_dir():
                raise ValueError(f"原版 UI 贴图目录不存在：{ui_textures}")
            os.startfile(ui_textures)
        except (OSError, ValueError) as error:
            messagebox.showerror("原版资源包", str(error), parent=self.window)

    def toggle_mcp(self):
        if self.mcp_enabled.get():
            try:
                self.mcp = LocalMcp(lambda: tuple(self.library.projects), preview_export, self.mcp_launch_test,
                                    self.list_game_tests, self.mcp_game_test_action, access_token=self.mcp_token,
                                    performance_action=self.performance_commands.call)
            except OSError as error:
                self.mcp_enabled.set(False)
                self.mcp_status.set(f"MCP 无法启动（{error}）")
                return
            self.mcp_status.set(self.mcp.url)
        else:
            if self.mcp is not None:
                self.mcp.close()
                self.mcp = None
            self.mcp_status.set("MCP 已关闭")
        try:
            self.mcp_settings.parent.mkdir(parents=True, exist_ok=True)
            self.mcp_settings.write_text(json.dumps({"enabled": self.mcp_enabled.get(), "token": self.mcp_token}),
                                         encoding="utf-8")
        except OSError:
            self.mcp_status.set(self.mcp_status.get() + "（设置未保存）")

    def copy_mcp(self):
        if self.mcp is None:
            messagebox.showinfo("本机 MCP", "请先开启 MCP", parent=self.window)
            return
        config = {"mcpServers": {"ha-developer-menu": {"url": self.mcp.url,
                  "headers": {"Authorization": "Bearer " + self.mcp.token}}}}
        self.window.clipboard_clear()
        self.window.clipboard_append(json.dumps(config, indent=2))

    def close(self):
        importer = self.library.import_window
        game_test = self.library.game_test_dialog
        if (self.closing or self.busy or self.library.exporting or self.library.pending_project is not None
                or (importer and importer.busy) or (game_test and game_test.busy)):
            return
        if not self.can_close_project_editors():
            return
        if not self.mcp_launch_lock.acquire(blocking=False):
            return
        try:
            self.closing = True
            sessions = [session for session in self.game_sessions.values() if session.process.poll() is None]
        finally:
            self.mcp_launch_lock.release()
        if sessions:
            self.window.attributes("-disabled", True)
            for session in sessions:
                session.request_window_exit()
        self.finish_close(sessions)

    def finish_close(self, sessions):
        for session in sessions:
            session.poll_exit()
        running = [session for session in sessions if session.process.poll() is None]
        if any(session.exit_state == "closing" for session in running):
            self.window.title(f"{TITLE} · 正在退出 {len(running)} 个游戏…")
            self.window.after(200, self.finish_close, running)
            return
        if running:
            self.closing = False
            self.window.attributes("-disabled", False)
            self.window.deiconify()
            self.window.title(TITLE)
            details = "\n".join(f"{session.name} · {session.exit_error or '游戏仍在运行'}" for session in running)
            messagebox.showwarning("关闭菜单", f"Windows 未能结束以下测试游戏。\n{details}", parent=self.window)
            return
        for tab in self.game_logs.tabs.values():
            tab.poll_debug(tab.session.process.poll())
        for session in self.game_sessions.values():
            if session.debug is not None and session.process.poll() is not None:
                session.debug.close()
        if self.mcp is not None:
            self.mcp.close()
        self.performance_commands.close()
        self.python_test.close()
        self.performance.close()
        self.tools.stop()
        self.window.destroy()

    def mcp_launch_test(self, project_id, addon_ids, player, debug=True, world_options=None, *, source=None):
        if not isinstance(debug, bool):
            raise ValueError("debug 应为布尔值")
        if not self.mcp_launch_lock.acquire(blocking=False):
            raise ValueError("正在准备另一个测试存档")
        try:
            if self.closing:
                raise ValueError("菜单正在关闭")
            if self.library.scanning or not self.library.location:
                raise ValueError("请等待作品库加载完成")
            importer = self.library.import_window
            game_test = self.library.game_test_dialog
            if (self.busy or self.library.pending_project is not None or (importer and importer.busy)
                    or (game_test and game_test.busy)):
                raise ValueError("请等待当前文件操作结束")
            session = launch_project_test(tuple(self.library.projects), project_id, self.library.location.download,
                                          addon_ids, player, debug=debug, world_options=world_options, source=source)
            self.game_sessions[session.world.name] = session
            self.mcp_results.put(session)
            return game_session_info(session)
        finally:
            self.mcp_launch_lock.release()

    def list_game_tests(self):
        return [game_session_info(session) for session in tuple(self.game_sessions.copy().values())]

    def mcp_game_test_action(self, name, args):
        session_id = args.get("session_id")
        session = self.game_sessions.get(session_id) if isinstance(session_id, str) else None
        if session is None:
            raise ValueError("找不到测试会话，请先调用 list_game_tests")
        return run_game_test_action(session, name, args, closing=self.closing)

    def poll_game_tests(self):
        try:
            session = self.mcp_results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.show_game_log(session)
        self.window.after(150, self.poll_game_tests)
        self.tools.poll_tray()

    def show_game_log(self, session):
        self.game_sessions[session.world.name] = session
        self.game_logs.add(session)
        if self.mod_editor is None:
            self.show_page("logs")

    def show_overlay_logs(self, tab):
        self.window.deiconify()
        self.show_page("logs")
        self.game_logs.show_tab(tab)
        self.window.lift()
        self.window.focus_force()

    def open_mod_editor(self, project):
        if self.editor_project is not None and self.editor_project.folder != project.folder:
            if not self.close_mod_editor():
                return
        self.editor_project = project
        self.switch_project_editor("mod")

    def switch_project_editor(self, mode):
        if mode in self.project_editors and self.mod_editor is self.project_editors[mode]:
            return
        if mode not in self.project_editors:
            on_close = lambda: self.close_mod_editor(confirmed=self.mod_editor)
            if mode == "structure":
                from structure_preview.workspace import StructureEditor

                editor = StructureEditor(self.shell, self.editor_project, on_close, self.switch_project_editor)
            elif mode == "ui":
                from json_ui_editor.workspace import JsonUiEditor

                editor = JsonUiEditor(self.shell, self.editor_project, on_close, self.game_sessions.values,
                                      switch=lambda: self.switch_project_editor("mod"),
                                      structure=lambda: self.switch_project_editor("structure"))
            else:
                from mod_editor.editor import ModEditor

                editor = ModEditor(self.shell, self.editor_project, on_close,
                                   switch=lambda: self.switch_project_editor("ui"),
                                   structure=lambda: self.switch_project_editor("structure"))
            self.project_editors[mode] = editor
        if self.mod_editor is not None:
            self.mod_editor.pack_forget()
        self.mod_editor = self.project_editors[mode]
        self.workspace.pack_forget()
        self.mod_editor.pack(fill="both", expand=True)
        self.page_title.configure(text={"mod": "模组编辑", "ui": "JSON UI 编辑", "structure": "结构预览"}[mode])
        self.mod_editor.focus_set()

    def can_close_project_editors(self, confirmed=None):
        return all(editor is confirmed or editor.can_discard() for editor in self.project_editors.values())

    def close_mod_editor(self, confirmed=None):
        if not self.can_close_project_editors(confirmed):
            return False
        for editor in self.project_editors.values():
            editor.destroy()
        self.project_editors.clear()
        self.mod_editor = self.editor_project = None
        self.workspace.pack(fill="both", expand=True)
        self.page_title.configure(text=self.page_titles[self.visible_page])
        return True

    def show_page(self, selected):
        if self.mod_editor is not None and not self.close_mod_editor():
            return
        if selected == "performance":
            self.performance.activate()
        previous = getattr(self, "visible_page", None)
        if previous != selected:
            direction = 1
            if previous is not None:
                order = tuple(self.navigation)
                direction = order.index(selected) - order.index(previous)
                self.navigation[previous].configure(style="Nav.TButton")
            self.visible_page = selected
            self.navigation[selected].configure(style="NavSelected.TButton")
            self.page_title.configure(text=self.page_titles[selected])
            self.page_transition.show(self.pages[selected], direction)
        if selected == "creator_portal":
            if self.creator_portal is None:
                self.creator_portal = CreatorPortalPage(self.pages[selected])
            self.creator_portal.activate()

    def start_job(self, callback, *args):
        self.busy = True
        self.status.set("正在处理，请等待完成")
        self.tools.clean_zip_button.state(["disabled"])
        self.write_log("")
        threading.Thread(target=callback, args=args, daemon=True).start()
        self.window.after(75, self.show_result)

    def write_log(self, value):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.insert("1.0", value)
        self.log.configure(state="disabled")

    def show_result(self):
        try:
            output, error = self.results.get_nowait()
        except queue.Empty:
            self.window.after(75, self.show_result)
            return
        self.busy = False
        self.tools.clean_zip_button.state(["!disabled"])
        self.status.set("操作完成" if error is None else "操作停止，请查看日志")
        self.write_log(output + ("\n" + error if error else ""))


def main():
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == PYTHON_TEST_WORKER:
        sys.exit(run_python_worker(Path(args[1])))
    if args and args not in (["--library"], ["--smoke-test"]):
        from menu_cli import main as cli_main

        from desktop_tools.windows_console import prepare_console

        prepare_console()
        sys.exit(cli_main(args))
    if args == ["--smoke-test"]:
        parser = legacy_parser()
        assert "print(1)" in str(parser.refactor_string("print 1\n", "<smoke-test>"))
        window = tk.Tk()
        window.withdraw()
        ui = CleanerWindow(window, start_mcp=False, scan_library=False)
        assert ui.library.window is window
        ui.show_page("tools")
        ui.show_page("python")
        assert ui.python_test.version
        assert ui.performance.capture_button.cget("text") == "采样函数耗时"
        ui.show_page("library")
        window.update_idletasks()
        window.destroy()
        return
    window = tk.Tk()
    ui = CleanerWindow(window, settings_file=STATE.with_name("settings.json"))
    ui.tools.start_tray()
    window.mainloop()


if __name__ == "__main__":
    main()
