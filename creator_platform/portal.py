"网易开发者平台的原生界面，使用 mcdev_income 的命令行。"
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
import threading
from bedrock_ui.qt_api import ui as widgets
import webbrowser
from bedrock_ui.qt_api import themed

from bedrock_ui.motion import PageTransition
from bedrock_ui.navigation import PageNavigation, SearchField, filter_choice
from bedrock_ui.skin import PixelMenu
from creator_platform.api import ORIGIN, PortalError, player_messages, request, update_mailbox
from creator_platform.media import ImagePreview, image_url
from creator_platform.lobby import (LobbyOperationsWindow, LobbySortWindow, OPERATIONS_TITLE, SORT_TITLE,
                                    load_lobby_configuration, save_operations, save_sort_key)
from creator_platform.channels import FeedbackPage, MailPage, detail_dialog, read_panel, records_table, show_result
from creator_platform.forms import CommandForm, WorkEditor, apply_work_manifest, choice_labels
from creator_platform.insights import RANK_KINDS, RANK_TYPES, InsightsPage, ProfilePage, RankingPage
from creator_platform.layout import (BACKGROUND, CYAN, DASHBOARD_RANK_LIMIT, GOLD, GREEN, MUTED, RAIL, RED, SURFACE,
                                  Dashboard, WorkList, button, date_text,
                                  heading, label, plain_text, platform_link)
from bedrock_ui.dialogs import CenteredDialog, messagebox, simpledialog


CATEGORIES = {"手机版": "pe", "电脑版": "pc", "手游网络游戏": "pe_multi", "端游网络游戏": "multi"}
WORK_TYPES = {
    "模组与地图": ("手机版", "电脑版"),
    "网络游戏": ("手游网络游戏", "端游网络游戏"),
}
RESOURCE_STATUS = {
    "init": "待提交审核", "preparing": "审核准备中", "reviewing": "审核中",
    "accept": "审核通过", "reject": "审核驳回", "online": "已上架", "offline": "已下架",
    "appoint_online": "定时上架", "self_test": "机审自测中", "self_test_prepare": "自测准备中",
}


def work_id(item):
    return str(item.get("item_id") or item.get("id") or item.get("_id") or item.get("resource_id") or "")


def work_status(item):
    value = str(item.get("status") or "")
    return RESOURCE_STATUS.get(value, value or "—")


class CreatorClient:
    def __init__(self):
        app = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else (
            Path(__file__).resolve().parents[2] / "app")
        self.executable = app / "mcdev_income" / "minecraft_developer_manager.exe"
        self.home = Path(os.environ["LOCALAPPDATA"]) / "HaDeveloperMenu" / "mcdev"

    def environment(self):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("MCDEV_")}
        env["MCDEV_HOME"] = str(self.home)
        return env

    def run(self, *arguments, password=None, timeout=30):
        if not self.executable.is_file():
            raise PortalError("找不到开发者平台组件，请保留程序旁的 mcdev_income 文件夹。")
        return self.run_component(self.executable, ("--headless", *arguments), password, timeout)

    def list_works(self, category, *options, all_pages=False):
        # 查询组件允许官网请求等待 45 秒，外层给手机版留出启动和返回结果的时间。
        if all_pages:
            return self.run("list", "--category", category, *options, "--all", timeout=90)
        return self.run("list", "--category", category, *options, timeout=60 if category == "pe" else 30)

    def run_player(self, *arguments, content=None):
        return player_messages(self.home, *arguments, content=content)

    def run_component(self, executable, arguments, value, timeout, *, mutation=False):
        input_options = {"stdin": subprocess.DEVNULL} if value is None else {"input": value.encode("utf-8")}
        try:
            result = subprocess.run(
                [str(executable), *arguments],
                cwd=executable.parent, env=self.environment(), capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout, **input_options,
            )
            reply = json.loads(result.stdout.decode("utf-8-sig"))
        except (subprocess.TimeoutExpired, OSError, ValueError) as error:
            if mutation:
                raise PortalError("回复结果未知，请先刷新列表核对。", "outcome_unknown") from None
            if isinstance(error, subprocess.TimeoutExpired):
                raise PortalError("开发者平台响应超时，请重试。") from None
            raise PortalError("无法读取开发者平台组件的返回结果。") from None
        if not isinstance(reply, dict):
            raise PortalError("开发者平台组件返回了无效数据。")
        if result.returncode != 0 or reply.get("ok") is not True:
            error = reply.get("error")
            if not isinstance(error, dict):
                raise PortalError("开发者平台请求失败。")
            code = error.get("code", "")
            if code == "login_failed":
                raise PortalError(str(error.get("message") or "登录失败，请核对账号与密码。")[:280], code)
            details = error.get("details") if code == "partial_income" else None
            raise PortalError(str(error.get("message") or "开发者平台请求失败。")[:280], code, details)
        return reply.get("data")


class CreatorPortalPage:
    def __init__(self, panel):
        self.panel = panel
        self.client = CreatorClient()
        self.pending = None
        self.results = Queue()
        self.signed_in = False
        self.page, self.total = 1, 0
        self.works_page_size = 0
        self.has_next = False
        self.active_query = ("pe", "", "")
        self.resource_options = {}
        self.lobby_work_ids = set()
        self.filtered_works = None
        self.visited = set()
        self.selected = "dashboard"
        self.checked = False
        self.create_after_list = False
        self.tools_loaded = False
        self.tools_requested = False
        self.compact = None
        self.shell = widgets.Frame(panel, bg=BACKGROUND)
        self.shell.pack(fill="both", expand=True)
        top = widgets.Frame(self.shell, bg=SURFACE, padx=15, pady=9)
        top.pack(fill="x", pady=(0, 10))
        label(top, "开发者平台", size=13, bold=True).pack(side="left")
        self.breadcrumb = label(top, "", color=CYAN)
        self.breadcrumb.pack(side="left", padx=14)
        self.account_button = button(top, "登录", self.change_login, primary=True)
        self.account_button.pack(side="right")
        self.account = label(top, "未登录", color=MUTED)
        self.account.pack(side="right", padx=12)
        self.refresh_button = button(top, "刷新会话", lambda: self.activate(force=True), quiet=True)
        self.refresh_button.pack(side="right", padx=(0, 4))

        footer = widgets.Frame(self.shell, bg=RAIL, padx=11, pady=6)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.status = label(footer, "正在检查本机登录会话…", color=MUTED, size=9)
        self.status.pack(side="left", fill="x", expand=True)
        self.progress = themed.Progressbar(footer, length=94, mode="indeterminate",
                                        style="Portal.Horizontal.TProgressbar")
        self.workspace = widgets.Frame(self.shell, bg=BACKGROUND)
        self.workspace.pack(fill="both", expand=True)
        self.workspace.columnconfigure(1, weight=1)
        self.workspace.rowconfigure(1, weight=1)
        self.rail = widgets.Frame(self.workspace, bg=RAIL, padx=6, pady=5)
        self.stage = widgets.Frame(self.workspace, bg=BACKGROUND)
        self.stage.grid(row=1, column=1, sticky="nsew")
        self.view_transition = PageTransition(self.stage)
        self.nav = {}
        self.titles = {"dashboard": "工作台", "works": "作品管理", "feedback": "反馈与评论",
                       "mail": "站内邮件", "insights": "数据分析", "ranking": "作品榜单",
                       "profile": "账号管理", "tools": "其它工具"}
        for key, title in self.titles.items():
            item = button(self.rail, title, lambda view=key: self.open_view(view), quiet=True)
            item.configure(width=10)
            self.nav[key] = item
        self.workspace.bind("<Configure>", self.reflow)
        self.dashboard_feed_loading = False
        self.dashboard = Dashboard(self.stage, lambda: self.open_view("works"), self.create_from_dashboard,
                                   lambda: self.open_view("mail"), self.refresh_dashboard, self.open_ranking_tools,
                                   open_notices=self.open_announcements, open_insights=lambda: self.open_view("insights"),
                                   rank_changed=self.refresh_dashboard_rank, rank_types=RANK_TYPES, rank_kinds=RANK_KINDS,
                                   open_mobile=self.show_mobile_tools, open_agreement=self.show_platform_agreement,
                                   open_social=self.show_platform_social)
        self.works_panel = widgets.Frame(self.stage, bg=BACKGROUND)
        self.build_works()
        self.feedback = FeedbackPage(self.stage, self.submit, self.submit_player, lambda: self.signed_in,
                                     CATEGORIES, self.open_review_mail, self.load_active)
        self.mail = MailPage(self.stage, self.submit, lambda: self.signed_in, self.submit_mail_update)
        self.insights = InsightsPage(self.stage, self.start_request, lambda: self.signed_in, self.client)
        self.ranking = RankingPage(self.stage, self.submit, lambda: self.signed_in)
        self.profile = ProfilePage(self.stage, self.submit, lambda: self.signed_in)
        self.tools_panel = widgets.Frame(self.stage, bg=BACKGROUND)
        tools_header = heading(self.tools_panel, "其它工具", "管理草稿、上传任务与资源素材")
        button(tools_header, "上传任务…", self.open_upload_jobs, quiet=True).pack(side="right")
        tools_body = themed.Frame(self.tools_panel, padding=10)
        tools_body.pack(fill="both", expand=True)
        self.tool_form = CommandForm(tools_body, self.submit)
        self.views = {"dashboard": self.dashboard, "works": self.works_panel, "feedback": self.feedback,
                      "mail": self.mail, "insights": self.insights, "ranking": self.ranking,
                      "profile": self.profile, "tools": self.tools_panel}
        self.open_view("dashboard")
        self.update_controls()
        self.workspace.after_idle(self.reflow)

    def build_works(self):
        bar = heading(self.works_panel, "上架与资源管理", "管理线上作品、自测、审核和上架")
        self.create_button = button(bar, "发布新资源", lambda: self.edit_work(new=True), primary=True)
        self.create_button.pack(side="right")
        filters = widgets.Frame(self.works_panel, bg=SURFACE, padx=10, pady=8)
        filters.pack(fill="x", pady=(0, 10))

        categories = widgets.Frame(self.works_panel, bg=BACKGROUND)
        categories.pack(fill="x", before=filters, pady=(0, 8))
        self.work_type = next(iter(WORK_TYPES))
        self.work_type_buttons = {}
        for title in WORK_TYPES:
            control = button(categories, title, lambda kind=title: self.select_work_type(kind),
                             primary=title == self.work_type, quiet=title != self.work_type)
            control.pack(side="left", padx=(0, 6))
            self.work_type_buttons[title] = control
        self.category = filter_choice(filters, "平台", WORK_TYPES[self.work_type], 10, style="Portal.TCombobox", bold=True)
        self.category.bind("<<ComboboxSelected>>", self.change_work_platform)
        self.resource_filter = filter_choice(filters, "资源类别", ("全部类别",), 12, style="Portal.TCombobox", bold=True)
        self.resource_filter.bind("<<ComboboxSelected>>", self.search)
        self.state_filter = filter_choice(filters, "审核状态", ("全部状态", *RESOURCE_STATUS.values()),
                                          style="Portal.TCombobox", bold=True)
        self.state_filter.bind("<<ComboboxSelected>>", self.search)
        search = SearchField(filters, "资源名称 / 编号", bg=SURFACE, stacked=True, on_search=self.search,
                             width=12, style="Portal.TEntry")
        search.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.query = search.entry
        self.search_button = button(filters, "查询作品", self.search, primary=True)
        self.search_button.pack(side="right", anchor="s")
        self.works = WorkList(self.works_panel, self.show_work, lambda item: self.edit_work(item=item),
                              self.row_menu, self.load_active)
        self.works.pack(fill="both", expand=True)

        navigation = widgets.Frame(self.works_panel, bg=BACKGROUND)
        navigation.pack(fill="x", pady=(8, 0))
        self.page_text = label(navigation, "共 0 件作品", color=MUTED)
        self.page_text.pack(side="left")
        self.navigation = PageNavigation(navigation, lambda step: self.load_page(self.page + step),
                                         style="PortalQuiet.TButton", on_jump=self.jump_page, entry_style="Portal.TEntry")
        self.navigation.pack(side="right")

    def reflow(self, event=None):
        width = event.width if event is not None else self.workspace.winfo_width()
        compact = width < 930
        if compact == self.compact:
            return
        self.compact = compact
        if compact:
            self.rail.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
            self.stage.grid(row=1, column=0, columnspan=2, sticky="nsew")
        else:
            self.rail.grid(row=1, column=0, columnspan=1, sticky="ns", padx=(0, 12), pady=0)
            self.stage.grid(row=1, column=1, columnspan=1, sticky="nsew")
        columns = 4 if compact else 1
        for pos, item in enumerate(self.nav.values()):
            row, col = divmod(pos, columns)
            item.grid(row=row, column=col, sticky="ew", padx=(0, 4) if compact else 0, pady=(0, 5))

    def open_view(self, view, *, load=True):
        previous = self.selected
        self.selected = view
        if previous != view or not self.views[view].winfo_manager():
            direction = 1
            if previous in self.views and previous != view:
                order = tuple(self.views)
                direction = order.index(view) - order.index(previous)
                self.nav[previous].configure(style="PortalQuiet.TButton")
            self.nav[view].configure(style="PortalPrimary.TButton")
            self.view_transition.show(self.views[view], direction)
            self.breadcrumb.configure(text=self.titles[view])
        if load:
            self.load_active()

    def load_active(self):
        view = self.selected
        if self.pending is not None:
            return
        if view == "works" and not self.works.table.measured:
            return
        if view == "feedback" and not self.feedback.table.measured:
            return
        if view == "tools" and not self.tools_requested:
            self.tools_requested = True
            self.submit(("schema",), self.load_tools, "正在加载平台功能…")
        elif self.signed_in and view not in self.visited:
            self.visited.add(view)
            if view == "dashboard":
                self.refresh_dashboard()
            elif view == "works":
                self.search()
            elif view == "mail":
                self.mail.search()
            elif view == "feedback":
                if self.feedback.pending is not None:
                    self.feedback.run_pending()
                elif not self.feedback.loaded and not self.feedback.loading:
                    self.feedback.search()
            elif view == "ranking":
                self.ranking.refresh()
            elif view == "profile":
                self.profile.refresh()
        elif self.signed_in and view == "works" and self.works_page_size:
            size = self.works.table.capacity
            if size != self.works_page_size:
                index = (self.page - 1) * self.works_page_size
                self.load_page(index // size + 1, resized=True)
        elif self.signed_in and view == "feedback":
            self.feedback.run_pending()
        elif self.signed_in and view == "dashboard" and self.dashboard.rank_dirty:
            self.refresh_dashboard_rank()

    def open_ranking_tools(self):
        self.ranking.board.set(self.dashboard.board.get())
        self.ranking.kind.set(self.dashboard.kind.get())
        self.visited.discard("ranking")
        self.open_view("ranking")

    def show_mobile_tools(self):
        dialog, panel = read_panel(self.panel, "手机版测试工具", size=(560, 320))
        label(panel, "手机版测试工具", size=16, bold=True).pack(fill="x", pady=(0, 12))
        label(panel, "Android 下载和版本选择可在官网工作台打开。", color=MUTED).pack(fill="x", pady=(0, 10))
        button(panel, "在官网查看 Android 下载",
               lambda: webbrowser.open_new_tab(ORIGIN + "/#/square")).pack(fill="x", pady=(0, 7))
        button(panel, "通过 TestFlight 获取 iOS 版",
               lambda: webbrowser.open_new_tab("https://testflight.apple.com/join/mOxZm1dD")).pack(fill="x")
        dialog.show()

    def show_platform_agreement(self):
        def show(data):
            if isinstance(data, dict) and data.get("content"):
                body = str(data["content"])
                detail_dialog(self.panel, plain_text(data.get("title")) or "开发者协议", (), body, rich=True)
            else:
                self.status.configure(text="平台暂时未返回协议内容。")
        self.start_request(
            lambda: request(self.client.home, "/users/agreement", params={"type": "agreement"}),
            show, "正在读取开发者协议…",
        )

    def show_platform_social(self):
        def show(data):
            config = data.get("setting", {}) if isinstance(data, dict) else {}
            dialog, panel = read_panel(self.panel, "开发者社媒账号汇总", size=(540, 455))
            label(panel, "开发者社媒账号汇总", size=16, bold=True).pack(fill="x", pady=(0, 10))
            for key, title in (("bilibili_link", "哔哩哔哩"), ("qq_group_link", "开发者 QQ 群")):
                link = config.get(key)
                if platform_link(link):
                    button(panel, title, lambda url=link: webbrowser.open_new_tab(url)).pack(fill="x", pady=(0, 6))
            qrcode = image_url(config.get("wechat_qrcode"))
            if qrcode:
                label(panel, "微信公众号", color=MUTED).pack(fill="x")
                preview = ImagePreview(panel, width=220, height=215, bg=SURFACE, color=MUTED, fallback="微信公众号")
                preview.pack(anchor="w")
                preview.show(qrcode)
            if len(panel.winfo_children()) == 1:
                label(panel, "平台暂时未返回社媒信息。", color=MUTED).pack(fill="x")
            dialog.show()

        self.start_request(
            lambda: request(self.client.home, "/setting/common/", params={"name": "navigate_instruction"}),
            show, "正在读取官方社媒入口…",
        )

    def open_announcements(self, title=""):
        self.visited.add("mail")
        self.open_view("mail", load=False)
        self.mail.query.delete(0, "end")
        if title:
            self.mail.query.insert(0, title)
        self.mail.select_kind("公告")

    def create_from_dashboard(self):
        self.open_view("works")
        # 首次加载与平台请求共用后台线程，加载结束后再打开新建表单。
        if self.pending is None:
            self.edit_work(new=True)
        else:
            self.create_after_list = True

    def refresh_dashboard_feed(self):
        if self.dashboard_feed_loading:
            return
        self.dashboard_feed_loading = True
        self.dashboard.banner_status("正在读取推荐配图…")
        result_queue = Queue()

        def fetch(path):
            try:
                return request(self.client.home, path)
            except PortalError:
                return None

        def worker():
            content = news = None
            try:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    content, news = pool.map(fetch, ("/square/content/", "/square/news/"))
            finally:
                result_queue.put((content, news))

        def ready():
            try:
                content, news = result_queue.get_nowait()
            except Empty:
                self.panel.after(80, ready)
                return
            self.dashboard_feed_loading = False
            if self.signed_in:
                self.dashboard.display_feed(content, news)
                self.dashboard.banner_status("暂无推荐配图" if content is not None else "配图暂时无法读取，可刷新工作台")

        threading.Thread(target=worker, name="portal-dashboard-feed", daemon=True).start()
        self.panel.after(80, ready)

    def refresh_dashboard(self):
        if not self.signed_in:
            self.status.configure(text="请先登录网易开发者账号。")
            return
        if self.pending is not None:
            return
        self.refresh_dashboard_feed()
        selected = self.dashboard.rank_choice()
        board, kind = selected
        requests = {
            "overview": ("overview",),
            "notices": ("mail", "list", "--type", "system_notice", "--limit", "4", "--page", "1"),
            "ranking": ("rank", "--type", board, "--kind", kind, "--limit", str(DASHBOARD_RANK_LIMIT)),
        }

        def collect():
            data = {}
            errors = {}
            with ThreadPoolExecutor(max_workers=len(requests)) as pool:
                tasks = {key: pool.submit(self.client.run, *args, timeout=24) for key, args in requests.items()}
                for key, task in tasks.items():
                    try:
                        data[key] = task.result()
                    except PortalError as error:
                        errors[key] = error
                        data[key] = {}
            if all(key in errors for key in requests):
                raise next((error for error in errors.values() if error.code in ("auth_required", "auth_expired")),
                           next(iter(errors.values())))
            return data, errors

        def ready(result):
            data, errors = result
            self.dashboard.display_overview(data["overview"])
            self.dashboard.display_notices(data["notices"].get("items", ()),
                                           "平台公告暂时无法读取" if "notices" in errors else "暂无平台公告")
            if self.dashboard.rank_choice() == selected:
                self.dashboard.rank_dirty = False
                self.dashboard.display_ranking(data["ranking"].get("items", ()),
                                               "榜单暂时无法读取" if "ranking" in errors else "暂无榜单结果")
            if errors:
                self.status.configure(text="工作台部分数据暂时无法读取")

        self.start_request(collect, ready, "正在读取公告、数据与榜单…")

    def refresh_dashboard_rank(self):
        if not self.signed_in or self.pending is not None:
            return
        selected = self.dashboard.rank_choice()
        board, kind = selected

        def ready(result):
            if self.dashboard.rank_choice() == selected:
                self.dashboard.rank_dirty = False
                self.dashboard.display_ranking(result.get("items", ()), "暂无榜单结果")

        def failed(error):
            if self.dashboard.rank_choice() == selected:
                self.dashboard.rank_dirty = False
                self.dashboard.display_ranking([], "榜单暂时无法读取")

        self.submit(("rank", "--type", board, "--kind", kind, "--limit", str(DASHBOARD_RANK_LIMIT)), ready,
                    "正在切换榜单…", on_error=failed)

    def update_controls(self):
        idle = self.pending is None
        online = idle and self.signed_in
        if self.tools_loaded:
            self.tool_form.run.configure(state="normal" if idle else "disabled")
        for control, enabled in (
            (self.account_button, idle), (self.refresh_button, idle), (self.search_button, online),
            (self.query, online), (self.dashboard.create, online),
            (self.create_button, online and self.category.get() in ("手机版", "电脑版")),
            (self.navigation.entry, online),
        ):
            control.configure(state="normal" if enabled else "disabled")
        self.navigation.set_available(online and self.page > 1, online and self.has_next)
        for selector in (self.category, self.state_filter, self.resource_filter):
            selector.configure(state="readonly" if online else "disabled")
        for control in self.work_type_buttons.values():
            control.configure(state="normal" if online else "disabled")
        if idle:
            self.progress.stop()
            self.progress.pack_forget()
        elif not self.progress.winfo_manager():
            self.progress.pack(side="right", padx=(8, 0))
            self.progress.start(12)

    def works_page_count(self):
        size = self.works_page_size or self.works.table.capacity
        return max(1, (self.total + size - 1) // size)

    def jump_page(self, event=None):
        value = self.navigation.entry.get().strip()
        if not value.isdecimal() or not 1 <= int(value) <= self.works_page_count():
            self.status.configure(text="请输入有效页码。")
            return
        if int(value) != self.page:
            self.load_page(int(value))

    def submit(self, arguments, completed, progress, password=None, *, on_error=None, timeout=30):
        return self.start_request(lambda: self.client.run(*arguments, password=password, timeout=timeout),
                           completed, progress, on_error)

    def submit_player(self, arguments, completed, progress, *, content=None, on_error=None):
        return self.start_request(lambda: self.client.run_player(*arguments, content=content),
                                  completed, progress, on_error)

    def submit_mail_update(self, action, mail_ids, completed, progress, *, on_error=None):
        return self.start_request(lambda: update_mailbox(self.client.home, action, mail_ids),
                                  completed, progress, on_error)

    def start_request(self, operation, completed, progress, on_error=None):
        if self.pending is not None:
            return False
        self.pending = (completed, on_error)
        self.status.configure(text=progress)
        self.update_controls()

        def worker():
            try:
                self.results.put((operation(), None))
            except (PortalError, OSError, ValueError, TypeError, KeyError) as error:
                self.results.put((None, error))

        threading.Thread(target=worker, daemon=True).start()
        self.panel.after(80, self.receive)
        return True

    def receive(self):
        try:
            data, error = self.results.get_nowait()
        except Empty:
            self.panel.after(80, self.receive)
            return
        completed, on_error = self.pending
        self.pending = None
        if error is None:
            self.status.configure(text="已更新")
            completed(data)
        else:
            if getattr(error, "code", "") in ("auth_required", "auth_expired"):
                self.set_account({"logged_in": False})
            self.status.configure(text=str(error))
            if on_error is not None:
                on_error(error)
        self.update_controls()
        self.load_active()

    def activate(self, force=False):
        if self.checked and not force:
            self.load_active()
            return
        if self.pending is None:
            self.checked = True
            self.visited.discard(self.selected)
            if not self.tools_loaded:
                self.tools_requested = False
            self.submit(("auth", "status"), self.set_account, "正在检查本机登录会话…",
                        on_error=lambda _: setattr(self, "checked", False))

    def set_account(self, data):
        self.signed_in = data.get("logged_in") is True
        email = str(data.get("email") or "")
        prefix, separator, domain = email.partition("@")
        account = (prefix[:2] + "***@" + domain) if prefix and separator else "已登录"
        self.account.configure(text=account if self.signed_in else "未登录")
        self.account_button.configure(text="退出登录" if self.signed_in else "登录")
        if self.signed_in:
            self.status.configure(text="已登录网易开发者平台。")
            self.load_active()
        else:
            self.visited.clear()
            self.resource_options.clear()
            self.lobby_work_ids.clear()
            self.filtered_works = None
            self.resource_filter.configure(values=("全部类别",))
            self.resource_filter.current(0)
            self.dashboard.display({}, [])
            self.mail.clear()
            self.feedback.clear()
            self.insights.clear()
            self.ranking.clear()
            self.profile.clear()
            self.works.show([], "请先登录以查看线上作品")
            self.page, self.total, self.has_next = 1, 0, False
            self.page_text.configure(text="共 0 件作品")
            self.status.configure(text="请先登录网易开发者账号。")

    def change_login(self):
        if self.signed_in:
            if messagebox.askyesno("退出登录", "退出开发者平台账号？", parent=self.panel):
                self.submit(("auth", "logout"), self.set_account, "正在退出登录…")
            return
        email = simpledialog.askstring("登录开发者平台", "网易开发者账号", parent=self.panel)
        if not email or not email.strip():
            return
        password = simpledialog.askstring("登录开发者平台", "密码", show="*", parent=self.panel)
        if password:
            self.submit(("auth", "login", "--password-stdin", "--", email.strip()),
                        self.set_account, "正在登录网易开发者平台…", password)

    def select_work_type(self, kind):
        if kind == self.work_type or self.pending is not None:
            return
        self.work_type = kind
        for title, control in self.work_type_buttons.items():
            control.configure(style="PortalPrimary.TButton" if title == kind else "PortalQuiet.TButton")
        self.category.configure(values=WORK_TYPES[kind])
        self.category.current(0)
        self.change_work_platform()

    def change_work_platform(self, event=None):
        self.works.show([], "正在切换作品分类…")
        self.page, self.total, self.has_next = 1, 0, False
        self.navigation.page_number.set("1")
        self.page_text.configure(text="正在读取作品…")
        self.resource_filter.configure(values=("全部类别",))
        self.resource_filter.current(0)
        self.search()

    @staticmethod
    def upload_category(category):
        return "comp" if category == "pc" else category

    def read_resource_options(self, category):
        try:
            return self.client.run("resource", "options", "--category", self.upload_category(category))
        except PortalError:
            return {}

    def work_category_choices(self, category, options):
        raw = options.get("options") or {}
        upload_category = self.upload_category(category)
        secondary = raw.get("sub_type", {}).get(category, {})
        primary = choice_labels(raw.get("pri_type", {}).get(upload_category, ()))
        return primary, {str(id_): choice_labels(values) for id_, values in secondary.items()}

    def search(self, event=None):
        index = self.state_filter.current()
        state = tuple(RESOURCE_STATUS)[index - 1] if index > 0 else ""
        self.filtered_works = None
        self.load_page(1, (CATEGORIES[self.category.get()], self.query.get().strip(), state))

    def load_page(self, page, search=None, *, resized=False):
        if not self.signed_in or self.pending is not None or page < 1:
            return
        page_size = self.works.table.capacity
        if search is None and not resized and (page == self.page or page > self.works_page_count()):
            return
        self.visited.add("works")
        self.works_page_size = page_size
        category, query, state = self.active_query if search is None else search
        filter_name = self.resource_filter.get()
        arguments = ["--page", str(page), "--limit", str(page_size)]
        if query:
            arguments.append(f"--query={query}")
        if state:
            arguments.append(f"--status={state}")

        def fetch():
            cached = self.resource_options.get(category)
            needs_options = cached is None and category in ("pe", "pc")
            if needs_options and filter_name in ("", "全部类别"):
                with ThreadPoolExecutor(max_workers=2) as workers:
                    options = workers.submit(self.read_resource_options, category)
                    return self.client.list_works(category, *arguments), options.result(), None
            options = self.read_resource_options(category) if needs_options else (cached or {})
            if filter_name and filter_name != "全部类别":
                entries = self.filtered_works
                if entries is None:
                    primary, _ = self.work_category_choices(category, options)
                    target = primary.get(filter_name)
                    raw = self.client.list_works(category, *arguments, all_pages=True)
                    entries = [
                        item for item in raw.get("items", ())
                        if (target is not None and str(item.get("pri_type")) == str(target))
                        or plain_text(item.get("pri_type_name")) == filter_name
                    ]
                offset = (page - 1) * page_size
                return {"items": entries[offset:offset + page_size], "total": len(entries),
                        "next_offset": offset + page_size if offset + page_size < len(entries) else None}, options, entries
            return self.client.list_works(category, *arguments), options, None

        def display(result):
            data, options, self.filtered_works = result
            if options:
                self.resource_options[category] = options
            primary, secondary = self.work_category_choices(category, options)
            self.resource_filter.configure(values=("全部类别", *primary))
            self.resource_filter.set(filter_name if filter_name in primary else "全部类别")
            self.page = page
            self.total = int(data.get("total") or 0)
            self.active_query = category, query, state
            self.has_next = data.get("next_offset") is not None and bool(data.get("items"))
            rows = []
            self.lobby_work_ids.clear()
            for item in data.get("items", ()):
                identifier = work_id(item)
                if category == "pe" and identifier and str(item.get("pri_type")) == "6":
                    self.lobby_work_ids.add(identifier)
                name = plain_text(item.get("item_name") or item.get("name") or item.get("title")) or identifier or "未命名作品"
                primary_id = str(item.get("pri_type"))
                secondary_id = str(item.get("sub_type"))
                secondary_name = next((title for title, id_ in secondary.get(primary_id, {}).items()
                                       if str(id_) == secondary_id), "")
                primary_name = next((title for title, id_ in primary.items() if str(id_) == primary_id), "")
                kind = (plain_text(item.get("sub_type_name")) or secondary_name
                        or plain_text(item.get("pri_type_name") or item.get("res_type_name"))
                        or primary_name or "—")
                status = item.get("status")
                tone = {
                    "online": GREEN, "accept": GREEN, "reject": RED, "reviewing": GOLD, "init": MUTED,
                    "self_test": CYAN, "self_test_prepare": CYAN, "appoint_online": GOLD,
                }.get(status, MUTED)
                editable = category in ("pe", "pc") and not (category == "pc" and item.get("sync_pc_flag") is True)
                rows.append((name, identifier, kind, date_text(item.get("online_time") or item.get("create_time")),
                             date_text(item.get("apply_review_time") or item.get("apply_time") or item.get("review_time")),
                             work_status(item), tone, editable))
            self.works.show(rows)
            pages = max(1, (self.total + page_size - 1) // page_size)
            self.page_text.configure(text=f"共 {self.total:,} 件作品 · 第 {page} / {pages} 页")
            self.navigation.page_number.set(str(page))
            self.status.configure(text="作品列表已更新")
            if self.create_after_list:
                self.create_after_list = False
                if self.selected == "works":
                    self.edit_work(new=True)

        def failed(error):
            self.create_after_list = False
            if search is not None:
                self.page, self.total, self.has_next = 1, 0, False
                self.works.show([], "作品读取失败，可重新查询")
                self.page_text.configure(text="读取失败")

        self.start_request(fetch, display, "正在读取线上作品…", failed)

    def show_work(self, item):
        self.edit_work(item=item, read_only=True)

    def row_menu(self, anchor, item, editable, *, location=None):
        if self.pending is not None or not self.signed_in or not item[1]:
            return
        menu = PixelMenu(anchor)
        if editable:
            menu.add_command(label="自测、提审与发布…", command=lambda: self.open_actions(item))
        if self.active_query[0] == "pe" and item[1] in self.lobby_work_ids:
            menu.add_command(label=OPERATIONS_TITLE, command=lambda: self.open_lobby_config(item))
            menu.add_command(label=SORT_TITLE, command=lambda: self.open_lobby_config(item, sorting=True))
        menu.add_command(label="审核反馈", command=lambda: self.review_feedback(item))
        menu.add_command(label="复制作品编号", command=lambda: self.copy_work_id(item[1]))
        menu.popup(*(location or (anchor.winfo_rootx(), anchor.winfo_rooty() + 28)))

    def open_lobby_config(self, item, *, sorting=False):
        if not self.signed_in or self.pending is not None:
            return
        name, item_id = item
        home = self.client.home

        def open_editor(values):
            if sorting:
                LobbySortWindow(self.panel, name, item_id, values, self.start_request,
                                lambda action, environment, key: save_sort_key(home, item_id, action, environment, key))
            else:
                LobbyOperationsWindow(self.panel, name, item_id, values, self.start_request,
                                      lambda note, configs: save_operations(home, item_id, note, configs))

        self.start_request(lambda: load_lobby_configuration(home, item_id), open_editor,
                           "正在读取联机大厅配置…")

    def copy_work_id(self, identifier):
        self.panel.clipboard_clear()
        self.panel.clipboard_append(identifier)
        self.status.configure(text="已复制作品编号。")

    def edit_work(self, new=False, item=None, *, read_only=False):
        if self.pending is not None or not self.signed_in or (not new and (not item or not item[1])):
            return
        platform = CATEGORIES[self.category.get()] if new else self.active_query[0]
        category = self.upload_category(platform)
        if not read_only and category not in ("pe", "comp"):
            return
        identifier = "" if new else item[1]
        cached_options = self.resource_options.get(platform)

        def read_values():
            if not new:
                return self.client.run("resource", "get", "--category", category, identifier)
            try:
                return self.client.run("draft", "get", "--category", category, "new")
            except PortalError as error:
                if error.code != "not_found":
                    raise
                return {}

        def fetch():
            if cached_options or category not in ("pe", "comp"):
                return read_values(), cached_options or {}
            with ThreadPoolExecutor(max_workers=2) as workers:
                options = workers.submit(self.read_resource_options, platform)
                return read_values(), options.result()

        def display(result):
            values, options = result
            if options:
                self.resource_options[platform] = options
            editable = category in ("pe", "comp") and not (category == "comp" and values.get("sync_pc_flag") is True)
            if not read_only and not editable:
                return
            summary = f"{work_status(values)} · 最近更新 {date_text(values.get('update_time') or values.get('online_time'))}"
            WorkEditor(self.panel, category, identifier, {} if new else values,
                       self.save_work, self.search, draft=values if new else None, options=options,
                       submit=self.submit, read_only=read_only, editable=editable, summary=summary if not new else "")

        self.start_request(fetch, display, "正在读取作品资料和发布选项…")

    def save_work(self, manifest, base, identifier, operation, completed, editor):
        def display(data):
            titles = {"preview": "清单检查结果", "save": "作品保存结果",
                      "review": "作品提审结果", "draft": "本机草稿已保存"}
            title = titles[operation]
            self.status.configure(text=title)
            if not editor.dialog.winfo_exists():
                return
            editor.enable_save()
            if operation in ("save", "review"):
                def finish():
                    show_result(self.panel, title, data)
                    completed()
                editor.dialog.dismiss(finish)
            else:
                show_result(editor.dialog, title, data)

        def failed(error):
            if editor.dialog.winfo_exists():
                editor.enable_save()
                if getattr(error, "code", "") in ("queue_confirmation_required", "outcome_unknown"):
                    prompt = ("平台需要确认排队。可以从原任务继续，无需重新上传。"
                              if error.code == "queue_confirmation_required"
                              else "平台保存结果待核对。可以在任务列表确认当前状态。")
                    if messagebox.askyesno("上传任务待处理", prompt + "\n\n打开上传任务？", parent=editor.dialog):
                        self.open_upload_jobs(editor.dialog)
                else:
                    messagebox.showerror("作品操作失败", str(error), parent=editor.dialog)

        return self.start_request(
            lambda: apply_work_manifest(self.client, manifest, base, identifier, operation),
            display, "正在处理作品文件和表单…", failed,
        )

    def open_upload_jobs(self, parent=None):
        if not self.signed_in or self.pending is not None:
            return
        dialog, panel = read_panel(parent or self.panel, "上传任务", size=(800, 535))
        phases = {"prepared": "等待上传", "uploading": "上传中断", "save_queue": "保存待排队确认",
                  "saving": "保存结果待核对", "unknown": "保存结果待核对", "saved": "已保存",
                  "reviewing": "提审结果待核对", "review_queue": "提审待排队确认", "complete": "已完成"}
        buttons = widgets.Frame(panel, bg=BACKGROUND)
        buttons.pack(side="bottom", fill="x", pady=(8, 0))
        summary = label(buttons, "正在读取任务…", color=MUTED)
        summary.pack(side="left", fill="x", expand=True)
        table = records_table(panel, (("任务编号", 155), ("作品编号", 154), ("平台", 85),
                                      ("状态", 125), ("创建时间", 138)), height=10)
        jobs = {}

        def display(entries):
            if not dialog.winfo_exists():
                return
            jobs.clear()
            table.delete(*table.get_children())
            for entry in entries:
                job = str(entry.get("id") or "")
                category = entry.get("category")
                phase = entry.get("phase")
                if not job or category not in ("comp", "pe"):
                    continue
                status = "已提审" if entry.get("submitted") is True else phases.get(phase, "状态待核对")
                row = table.insert("", "end", values=(job, entry.get("item_id") or "—",
                                   "电脑版" if category == "comp" else "手机版", status,
                                   date_text(entry.get("created_at"))))
                jobs[row] = entry
            summary.configure(text=f"{len(jobs)} 个任务" if jobs else "暂无上传任务")
            refresh.state(["!disabled"])

        def failed(error):
            if dialog.winfo_exists():
                summary.configure(text=str(error))
                refresh.state(["!disabled"])

        def load():
            if dialog.winfo_exists() and self.submit(("jobs", "list"), display, "正在读取上传任务…", on_error=failed):
                refresh.state(["disabled"])

        def resume():
            selection = table.selection()
            if not selection or self.pending is not None:
                return
            item = jobs[selection[0]]
            phase = item.get("phase")
            if phase == "complete":
                summary.configure(text="该任务已完成。")
                return
            if phase in ("saving", "unknown"):
                summary.configure(text="先在作品管理核对平台记录，再处理此任务。")
                return
            queue = phase in ("save_queue", "review_queue")
            if queue and not messagebox.askyesno("确认平台排队", "继续原任务，并同意平台排队？", parent=dialog):
                return
            if not queue and not messagebox.askyesno("恢复原任务", "按原任务继续上传、保存或提审？", parent=dialog):
                return
            args = ["resource", "create", "--resume", str(item["id"]), "--category", item["category"]]
            if queue:
                args.append("--confirm-queue")
            if self.submit(args, lambda _: load(), "正在恢复原上传任务…", on_error=failed, timeout=600):
                summary.configure(text="正在恢复上传任务…")
                refresh.state(["disabled"])

        button(buttons, "关闭", dialog.dismiss, quiet=True).pack(side="right")
        button(buttons, "继续选中任务", resume, primary=True).pack(side="right", padx=6)
        refresh = button(buttons, "刷新", load, quiet=True)
        refresh.pack(side="right")
        dialog.show()
        load()

    def open_review_mail(self):
        self.visited.add("mail")
        self.open_view("mail", load=False)
        self.mail.select_kind("审核通知")

    def review_feedback(self, item):
        self.visited.add("feedback")
        self.open_view("feedback", load=False)
        self.feedback.show_work(self.active_query[0], item[1], item[0])

    def open_actions(self, item):
        name, identifier = item
        category = self.active_query[0]
        self.submit(("resource", "actions", "--category", category, "--", identifier),
                    lambda data: self.show_actions(name, identifier, category, data),
                    "正在读取作品可用操作…")

    def show_actions(self, name, identifier, category, data):
        actions = data.get("actions") or []
        self.status.configure(text=f"已读取作品 {identifier} 的可用操作")
        if not actions:
            messagebox.showinfo("作品操作", "当前作品状态没有可执行的操作。", parent=self.panel)
            return
        dialog = CenteredDialog(self.panel.winfo_toplevel(), "作品操作")
        dialog.geometry(f"510x{min(380, 150 + len(actions) * 14)}")
        box = widgets.Frame(dialog, bg=BACKGROUND, padx=14, pady=9)
        box.pack(fill="both", expand=True)
        label(box, name, size=16, bold=True, wraplength=460).pack(fill="x")
        label(box, identifier, color=MUTED).pack(fill="x", pady=(3, 10))
        controls = widgets.Frame(box, bg=BACKGROUND)
        controls.pack(fill="x")
        controls.columnconfigure((0, 1), weight=1)
        for pos, action in enumerate(actions):
            button(controls, action["label"], lambda entry=action: dialog.dismiss(
                lambda: self.run_work_action(name, identifier, category, entry))).grid(
                    row=pos // 2, column=pos % 2, sticky="ew", padx=3, pady=3)
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        dialog.show()

    def run_work_action(self, name, identifier, category, entry):
        action, label = entry["action"], entry["label"]
        namespace = ["resource", "submit" if action == "apply_review" else "action"]
        options = ["--category", category]
        arguments = [identifier] if action == "apply_review" else [identifier, action]
        prompts = {
            "apply_review": [("notes", "审核备注，可留空", False)],
            "appoint_online": [("at", "计划上架时间，格式 YYYY-MM-DD HH:mm", True)],
            "urgent-admin": [("reason", "加急原因", True)],
            "exempt_review": [("reason", "下架原因", False)],
            "change_price": [("price", "官方价格，可留空并改用档位", False),
                             ("rank", "官方价格档位，从 0 开始，可留空", False),
                             ("channel-price", "渠道价格，可留空", False),
                             ("channel-rank", "渠道价档位，从 0 开始，可留空", False)],
        }
        for key, prompt, required in prompts.get(action, ()):
            value = simpledialog.askstring(label, prompt, parent=self.panel)
            if value is None:
                return
            if required and not value.strip():
                messagebox.showinfo(label, "请填写必填字段。", parent=self.panel)
                return
            if value.strip():
                options.append(f"--{key}={value.strip()}")
        if not messagebox.askyesno(label, f"确认对「{name}」执行{label}？", parent=self.panel):
            return
        if action == "delete":
            options.append("--yes")

        def completed(data):
            self.status.configure(text=f"{label}成功")
            show_result(self.panel, f"{label}结果", data)
            self.search()

        def request(confirm_queue=False):
            flags = ["--confirm-queue"] if confirm_queue else []
            self.submit((*namespace, *options, *flags, "--", *arguments), completed, f"正在{label}…",
                        on_error=on_error, timeout=80)

        def on_error(error):
            if getattr(error, "code", "") == "queue_confirmation_required" and messagebox.askyesno(
                label, "平台要求确认排队。继续排队吗？", parent=self.panel,
            ):
                request(True)

        request()

    def load_tools(self, data):
        self.tool_form.configure({item["command"]: item for item in data["commands"]})
        self.tools_loaded = True
        self.status.configure(text="请选择要查询的数据或管理功能。")
