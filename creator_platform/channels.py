"站内消息、评论与平台结果的本地展示。"
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import font, themed
import webbrowser

from creator_platform.layout import (PageTree, BACKGROUND, CYAN, GREEN, LINE, MUTED, SURFACE, SURFACE_ALT, TEXT,
                                  button, date_text, heading, label, plain_text, portal_datetime)
from bedrock_ui.collections import ScrollList, ScrollPanel
from bedrock_ui.dialogs import CenteredDialog, messagebox
from bedrock_ui.navigation import PageNavigation, SearchField
from creator_platform.media import ImagePreview, image_url
from bedrock_ui.skin import skin_for
from bedrock_ui.text_menu import bind_label_copy
from bedrock_ui.theme import FONT


FIELDS = {
    "item_name": "作品名称", "name": "名称", "title": "标题", "res_name": "资源名称",
    "id": "编号", "_id": "编号", "item_id": "作品编号", "job": "任务编号", "job_id": "任务编号", "channel": "渠道",
    "status": "状态", "phase": "阶段", "state": "状态", "version": "版本", "mod_version": "作品版本",
    "type": "类型", "category": "类别", "platform": "平台", "price": "价格",
    "author": "作者", "nickname": "昵称", "email": "邮箱", "rating": "评分", "likes": "点赞",
    "rank": "排名", "downloads": "下载量", "download_count": "下载量", "download_delta": "新增下载",
    "total_downloads": "总下载量", "download": "下载量", "diamonds": "钻石", "diamond": "钻石",
    "emeralds": "绿宝石", "orders": "订单数", "refunds": "退款数", "refund_amount": "退款额",
    "income": "收益", "share": "分成", "estimate": "预估收益", "total": "合计", "unread": "未读",
    "income_yuan": "预估收益（元）", "points": "积分", "internal_ratio": "内部分成比例",
    "netease_ratio": "网易分成比例", "refund_pending": "待退款", "refunded": "已退款",
    "refund_other": "其他退款", "release_at": "发布时间", "csv": "CSV 文件",
    "error": "错误", "partial": "部分数据读取失败", "valid": "通过校验",
    "res_name": "资源名称", "target": "目标", "output": "输出", "source": "来源",
    "from": "开始日期", "to": "结束日期", "date": "日期", "date_range": "日期范围",
    "message": "平台消息", "msg": "平台消息", "feedback": "审核意见", "rich_feedback": "审核意见",
    "text": "正文", "content": "正文", "description": "简介", "brief": "简介", "info": "介绍",
    "body": "正文", "notes": "备注", "reason": "原因", "pack_error_code": "打包错误码",
    "published_at": "发布时间", "created_at": "创建时间", "updated_at": "更新时间",
    "send_time": "发送时间", "create_time": "创建时间", "review_time": "审核时间",
    "is_original": "原创作品", "online_time": "上架时间", "saved": "已保存",
    "deleted": "已移除", "dry_run": "校验模式", "resumed": "已恢复", "submitted": "已提审",
    "width": "宽度", "height": "高度", "path": "文件路径", "size": "大小",
    "file": "文件", "filename": "文件名", "mc_version": "游戏版本", "reply_count": "回复数",
    "this_month_diamond": "本月钻石", "last_month_diamond": "上月钻石",
    "yesterday_diamond": "昨日钻石", "days_14_average_diamond": "钻石日均值",
    "this_month_download": "本月下载", "last_month_download": "上月下载",
    "yesterday_download": "昨日下载", "days_14_average_download": "下载日均值",
    "pri_type": "资源大类", "sub_type": "资源小类", "tag": "标签", "tags": "标签",
    "internal": "内部分成比例", "netease": "平台分成比例", "tax": "税率", "taxRate": "税率",
}
GROUPS = {
    "data": "平台处理结果", "items": "结果列表", "rows": "明细", "details": "详情", "detail": "作品详情",
    "developer": "开发者", "user": "账号资料", "author": "作者资料", "assets": "素材",
    "files": "文件", "packages": "资源包", "results": "处理结果", "comments": "评论", "summary": "汇总",
    "options": "平台选择项", "price_settings": "定价设置", "channel": "渠道", "pri_type": "资源大类",
    "sub_type": "资源小类", "price_type": "定价类型", "totals": "汇总", "plan": "上传计划",
    "draft": "草稿内容", "rank": "榜单", "payload_preview": "校验结果", "prepare": "准备结果",
    "payload": "作品信息",
    "uploads": "待上传文件", "jobs": "任务列表", "presets": "收益预设", "errors": "错误明细",
}
LONG_FIELDS = {"message", "msg", "text", "body", "content", "info", "feedback", "rich_feedback",
               "description", "brief", "reason", "notes"}


def display_value(key, value):
    if isinstance(value, bool):
        return "是" if value else "否"
    if key.endswith("_time") or key.endswith("_at"):
        return date_text(value)
    if key == "income_yuan" and isinstance(value, (int, float)):
        return f"{value:,.2f}"
    if key == "status":
        return {"init": "待提交审核", "online": "已上架", "offline": "已下架",
                "accept": "审核通过", "reject": "审核驳回", "self_test": "机审自测中",
                "reviewing": "审核中", "preparing": "审核准备中",
                "appoint_online": "定时上架", "self_test_prepare": "自测准备中"}.get(str(value), plain_text(value))
    if isinstance(value, list) and all(isinstance(x, (str, int, float)) for x in value):
        return "、".join(str(x) for x in value)
    return plain_text(value)


def read_panel(parent, title, *, size=(730, 515)):
    root = parent.winfo_toplevel()
    dialog = CenteredDialog(root, title)
    width = min(size[0], max(390, root.winfo_width() - 45)) if root.winfo_width() > 100 else size[0]
    height = min(size[1], max(310, root.winfo_height() - 40)) if root.winfo_height() > 100 else size[1]
    dialog.geometry(f"{width}x{height}")
    dialog.bind("<Escape>", lambda _: dialog.dismiss())
    base = widgets.Frame(dialog, bg=BACKGROUND, padx=14, pady=12)
    base.pack(fill="both", expand=True)
    return dialog, base


def detail_dialog(parent, title, meta, body, *, rich=False, cover=None, gallery=()):
    dialog, panel = read_panel(parent, title)
    heading_row = widgets.Frame(panel, bg=BACKGROUND)
    heading_row.pack(fill="x", pady=(2, 9))
    if cover := image_url(cover):
        preview = ImagePreview(heading_row, width=58, height=58, bg=SURFACE, color=MUTED, fallback="封面")
        preview.pack(side="left", padx=(0, 10))
        preview.show(cover)
    label(heading_row, title, size=18, bold=True, wraplength=570).pack(side="left", fill="x", expand=True)
    for key, value in meta:
        row = widgets.Frame(panel, bg=SURFACE, padx=10, pady=5)
        row.pack(fill="x", pady=(0, 2))
        label(row, key, color=CYAN, width=11).pack(side="left")
        value_label = label(row, value or "—", wraplength=450)
        value_label.pack(side="left", fill="x", expand=True)
        bind_label_copy(value_label)
    box = widgets.Frame(panel, bg=SURFACE)
    box.pack(fill="both", expand=True, pady=(10, 5))
    if rich:
        from creator_platform.rich_text import RichDescription
        RichDescription(box, body or "暂无正文", read_only=True, gallery=gallery).pack(fill="both", expand=True)
    else:
        scrollbar = themed.Scrollbar(box)
        scrollbar.pack(side="right", fill="y")
        text = widgets.Text(box, wrap="word", bg=SURFACE, fg=TEXT, highlightthickness=0,
                       font=("Microsoft YaHei UI", 10), padx=10, pady=8, yscrollcommand=scrollbar.set)
        text.pack(fill="both", expand=True)
        scrollbar.configure(command=text.yview)
        text.insert("1.0", body or "暂无正文")
        text.configure(state="disabled")
    button(panel, "关闭", dialog.dismiss, primary=True).pack(side="right", pady=(6, 0))
    dialog.show()


def show_result(parent, title, data):
    dialog, panel = read_panel(parent, title)
    label(panel, title, size=17, bold=True).pack(fill="x", pady=(0, 10))
    scroller = ScrollPanel(panel)
    scroller.pack(fill="both", expand=True)
    body = scroller.body

    def render(container, value, depth=0):
        if depth >= 5:
            return False
        if isinstance(value, list):
            if len(value) > 1 and all(isinstance(item, dict) for item in value):
                priority = ("name", "item_name", "res_name", "title", "author", "path", "id",
                            "phase", "status", "diamonds", "downloads", "income_yuan", "message")
                columns = [key for key in priority if any(display_value(key, item.get(key)) for item in value)][:4]
                if len(columns) >= 2:
                    table = records_table(container, [(FIELDS[key], 115) for key in columns], height=min(7, len(value)))
                    for index, item in enumerate(value):
                        table.insert("", "end", iid=str(index), values=[display_value(k, item.get(k)) for k in columns],
                                     tags=("alternate",) if index % 2 else ())

                    def open_record(event):
                        row = table.identify_row(event.y)
                        if not row:
                            return
                        show_result(dialog, "记录详情", value[int(row)])

                    table.bind("<Double-1>", open_record)
                    return True
            filled = False
            for item in value:
                filled = render(container, item, depth + 1) or filled
            return filled
        if not isinstance(value, dict):
            description = plain_text(value)
            if description:
                label(container, description, wraplength=510).pack(fill="x", padx=10, pady=7)
            return bool(description)
        card = widgets.Frame(container, bg=SURFACE, padx=12, pady=8)
        filled = False
        for key, item in value.items():
            if key not in FIELDS:
                continue
            description = display_value(key, item)
            if not description:
                continue
            filled = True
            if key in LONG_FIELDS:
                label(card, FIELDS[key], size=9, color=CYAN, bold=True).pack(fill="x")
                label(card, description, wraplength=510).pack(fill="x", pady=(2, 7))
            else:
                row = widgets.Frame(card, bg=SURFACE)
                row.pack(fill="x", pady=2)
                label(row, FIELDS[key], color=MUTED, width=14).pack(side="left")
                label(row, description, wraplength=380).pack(side="left", fill="x", expand=True)
        if filled:
            card.pack(fill="x", padx=(0, 3), pady=(0, 8))
        else:
            card.destroy()
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item and key in GROUPS:
                group = widgets.Frame(container, bg=BACKGROUND)
                label(group, GROUPS[key], size=11, bold=True, color=GREEN).pack(fill="x", pady=(4, 4))
                if render(group, item, depth + 1):
                    group.pack(fill="x")
                    filled = True
                else:
                    group.destroy()
        return filled

    if not render(body, data):
        label(body, "暂无可显示的结果。", color=MUTED).pack(fill="x", pady=10)
    scroller.bind_wheel(body)
    button(panel, "关闭", dialog.dismiss, primary=True).pack(side="right", pady=(8, 0))
    dialog.show()


def records_table(parent, columns, *, height=12, show="headings"):
    panel = ScrollList(parent, columns, height=height, bg=SURFACE, border=LINE,
                       alternate=SURFACE_ALT, style="Portal.Treeview", show=show)
    panel.pack(fill="both", expand=True)
    return panel.table


class ReaderPane(widgets.Frame):
    def __init__(self, parent, empty):
        super().__init__(parent, bg=SURFACE, padx=14, pady=12)
        self.heading = label(self, empty, size=15, bold=True)
        self.heading.pack(fill="x", pady=(0, 6))
        self.meta = label(self, color=MUTED)
        self.meta.pack(fill="x", pady=(0, 9))
        bind_label_copy(self.heading)
        bind_label_copy(self.meta)
        self.content = widgets.Frame(self, bg=SURFACE)
        self.content.pack(fill="both", expand=True)

    def show(self, title, meta="", body="", *, html=False):
        self.heading.configure(text=title)
        self.meta.configure(text=meta)
        for child in self.content.winfo_children():
            child.destroy()
        if not body:
            return
        if html:
            from creator_platform.rich_text import RichDescription
            RichDescription(self.content, body, read_only=True).pack(fill="both", expand=True)
        else:
            content = widgets.Text(self.content, bg=SURFACE, fg=TEXT, wrap="word", relief="flat",
                              font=("Microsoft YaHei UI", 11), padx=6, pady=5)
            scroll = themed.Scrollbar(self.content, command=content.yview)
            scroll.pack(side="right", fill="y")
            content.pack(side="left", fill="both", expand=True)
            content.configure(yscrollcommand=scroll.set)
            content.insert("1.0", body)
            content.configure(state="disabled")


def split_reader(parent, columns, empty, *, show="headings"):
    split = widgets.PanedWindow(parent, orient="horizontal", bg=BACKGROUND, bd=0,
                           sashwidth=7, sashrelief="flat")
    split.pack(fill="both", expand=True)
    listing = widgets.Frame(split, bg=SURFACE)
    table = records_table(listing, columns, show=show)
    reader = ReaderPane(split, empty)
    split.add(listing, minsize=320, width=450, stretch="never")
    split.add(reader, minsize=260, stretch="always")
    return table, reader


class MailPage(widgets.Frame):
    types = {"全部": "all", "未读": "all", "问题反馈": "issue_feedback", "公告": "system_notice",
             "审核通知": "review_notice", "重要通知": "important_notice", "收益通知": "income_notice",
             "其他通知": "notify"}
    page_size = 50

    def __init__(self, parent, submit, signed_in, submit_update):
        super().__init__(parent, bg=BACKGROUND)
        self.submit, self.signed_in, self.submit_update = submit, signed_in, submit_update
        self.kind = "全部"
        self.rows = {}
        self.by_identifier = {}
        self.checked = set()
        self.details = {}
        self.page = 0
        self.has_more = False
        self.busy = False
        self.total = self.unread = 0
        self.focused_id = ""
        self.unread_dirty = False
        heading(self, "站内邮件", "选择左侧邮件，在右侧阅读正文")
        toolbar = widgets.Frame(self, bg=BACKGROUND)
        toolbar.pack(fill="x", pady=(0, 9))
        self.tabs = {}
        for title in self.types:
            control = button(toolbar, title, lambda kind=title: self.select_kind(kind),
                             primary=title == self.kind, quiet=title != self.kind)
            control.pack(side="left", padx=(0, 3))
            self.tabs[title] = control
        querybar = widgets.Frame(self, bg=BACKGROUND)
        querybar.pack(fill="x", pady=(0, 9))
        search = SearchField(querybar, "搜索邮件主题", on_search=self.search, style="Portal.TEntry")
        search.pack(side="left", fill="x", expand=True, padx=(0, 7))
        self.query = search.entry
        self.search_button = button(querybar, "搜索 / 刷新", self.search, primary=True)
        self.search_button.pack(side="right")
        self.delete_read_button = button(querybar, "删除已读", self.delete_read, quiet=True)
        self.delete_read_button.pack(side="right", padx=(0, 5))
        self.read_all_button = button(querybar, "全部已读", self.read_all, quiet=True)
        self.read_all_button.pack(side="right", padx=(0, 5))

        self.table, self.reader = split_reader(self, (("状态", 62), ("发送时间", 139), ("邮件主题", 210)),
                                               "请从左侧选择一封邮件", show=("tree", "headings"))
        self.table.column("#0", width=52, minwidth=52, stretch=False, anchor="center")
        self.table.heading("#0", text="勾选", command=self.toggle_loaded_read)
        skin = skin_for(self.table)
        self.mail_check_images = (skin.image("checkbox_space", 2), skin.image("checkbox_check", 2))
        self.table.bind("<Button-1>", self.check_clicked)
        self.subject_font = font.Font(root=self, font=(FONT, 10))
        self.subject_job = None
        self.table.bind("<Configure>", self.queue_subject_layout, add="+")
        self.table.bind("<ButtonRelease-1>", self.queue_subject_layout, add="+")
        self.table.bind("<<TreeviewSelect>>", lambda _: self.open_selected())
        self.table.bind("<Return>", lambda _: self.open_selected(retry=True))
        self.table.bind("<Double-1>", lambda _: self.open_selected(retry=True))
        scrollbar = next(child for child in self.table.master.winfo_children()
                         if isinstance(child, themed.Scrollbar))
        self.table.configure(yscrollcommand=lambda first, end: self.on_scroll(scrollbar, first, end))
        footer = widgets.Frame(self, bg=BACKGROUND)
        footer.pack(fill="x", pady=(8, 0))
        self.count = label(footer, "登录后查看邮件", color=MUTED)
        self.count.pack(side="left")
        self.more = button(footer, "加载更多", self.load_more, quiet=True)
        self.more.pack(side="right")
        self.update_controls()

    def clear(self):
        self.reset_rows()
        self.details.clear()
        self.reader.show("请从左侧选择一封邮件")
        self.total = self.unread = 0
        self.count.configure(text="登录后查看邮件")
        self.update_controls()

    def reset_rows(self):
        self.table.delete(*self.table.get_children())
        self.rows.clear()
        self.by_identifier.clear()
        self.checked.clear()
        self.focused_id = ""
        self.page = 0
        self.has_more = False
        self.unread_dirty = False

    def select_kind(self, kind):
        if self.busy:
            return
        self.kind = kind
        for name, control in self.tabs.items():
            control.configure(style="PortalPrimary.TButton" if name == kind else "PortalQuiet.TButton")
        self.search()

    def update_controls(self):
        available = self.signed_in() and not self.busy
        self.more.configure(state="normal" if available and self.has_more else "disabled",
                            text="刷新未读列表" if self.unread_dirty else "加载更多")
        self.read_all_button.configure(state="normal" if available and self.unread else "disabled")
        self.delete_read_button.configure(state="normal" if available and self.checked else "disabled")
        for control in (*self.tabs.values(), self.search_button):
            control.configure(state="disabled" if self.busy else "normal")

    def check_clicked(self, event):
        if self.table.identify_region(event.x, event.y) not in ("tree", "cell"):
            return
        if self.table.identify_column(event.x) != "#0":
            return
        row = self.table.identify_row(event.y)
        record = self.rows.get(row)
        if self.signed_in() and not self.busy and record and record[0] and record[3]:
            self.set_checked(row, row not in self.checked)
            self.update_controls()
        return "break"

    def set_checked(self, row, checked):
        if checked:
            self.checked.add(row)
        else:
            self.checked.discard(row)
        self.table.item(row, image=self.mail_check_images[checked])

    def toggle_loaded_read(self):
        if self.busy or not self.signed_in():
            return
        rows = [row for row, (identifier, _, _, read) in self.rows.items() if identifier and read]
        checked = any(row not in self.checked for row in rows)
        for row in rows:
            self.set_checked(row, checked)
        self.update_controls()

    def read_all(self):
        if self.busy or not self.signed_in() or not self.unread:
            return
        if messagebox.askyesno("全部已读", "将账号里的所有未读站内邮件标为已读？", parent=self):
            self.run_mail_update("read_all", (), "正在将邮件标为已读…")

    def delete_read(self):
        if self.busy or not self.signed_in() or not self.checked:
            return
        identifiers = tuple(record[0] for row, record in self.rows.items() if row in self.checked and record[0] and record[3])
        if identifiers and messagebox.askyesno("删除已读", f"确定删除勾选的 {len(identifiers)} 封已读邮件？",
                                               parent=self):
            self.run_mail_update("delete_read", identifiers, "正在删除勾选的已读邮件…")

    def run_mail_update(self, action, identifiers, progress):
        def completed(_data):
            self.busy = False
            self.details.clear()
            self.reset_rows()
            self.reader.show("请从左侧选择一封邮件")
            self.update_controls()
            self.search()

        def failed(error):
            self.busy = False
            self.count.configure(text=f"邮件操作失败 · {error}")
            self.update_controls()

        if self.submit_update(action, identifiers, completed, progress, on_error=failed):
            self.busy = True
            self.count.configure(text=progress)
            self.update_controls()

    def queue_subject_layout(self, event=None):
        if self.subject_job is None:
            self.subject_job = self.after_idle(self.fit_subjects)

    def fit_subjects(self):
        self.subject_job = None
        items = self.table.get_children()
        first, last = self.table.yview()
        width = min(self.table.column("邮件主题", "width"),
                    self.table.winfo_width() - self.table.column("状态", "width")
                    - self.table.column("发送时间", "width") - self.table.column("#0", "width")) - 12
        if width <= 0:
            return
        start = max(0, int(first * len(items)) - 2)
        stop = min(len(items), int(last * len(items)) + 3)
        for item in items[start:stop]:
            title = self.rows[item][1]
            shown = title
            if self.subject_font.measure(title) > width:
                low, high = 0, len(title)
                while low < high:
                    cut = (low + high + 1) // 2
                    if self.subject_font.measure(title[:cut] + "…") <= width:
                        low = cut
                    else:
                        high = cut - 1
                shown = title[:low] + "…"
            if shown != self.table.set(item, "邮件主题"):
                self.table.set(item, "邮件主题", shown)

    def on_scroll(self, scrollbar, first, end):
        scrollbar.set(first, end)
        self.queue_subject_layout()
        if float(end) >= .98 and self.has_more and self.table.winfo_ismapped() and not (self.busy or self.unread_dirty):
            self.after_idle(self.load_more)

    def search(self):
        if self.busy or not self.signed_in():
            return
        self.request_page(1, (self.types[self.kind], self.query.get().strip(), self.kind == "未读"))

    def load_more(self):
        if not self.busy and self.has_more and self.signed_in():
            if self.unread_dirty:
                self.search()
            else:
                self.request_page(self.page + 1, self.criteria)

    def request_page(self, page, criteria):
        kind, query, unread = criteria
        args = ["mail", "list", "--type", kind, "--limit", str(self.page_size), "--page", str(page)]
        if query:
            args.append(f"--query={query}")
        if unread:
            args.append("--unread")

        def render(data):
            if page == 1:
                self.reset_rows()
                self.reader.show("请从左侧选择一封邮件")
            self.criteria = criteria
            self.page = page
            self.total = int(data.get("total") or 0)
            self.unread = int(data.get("unread") or 0)
            for item in data.get("items", ()):
                identifier = str(item.get("_id") or item.get("id") or "")
                if identifier and identifier in self.by_identifier:
                    continue
                title = plain_text(item.get("title") or item.get("subject")) or "无标题"
                read = item.get("have_read", item.get("read")) in (True, "true", 1)
                date = date_text(item.get("time") or item.get("send_time") or item.get("create_time"))
                tags = ("alternate",) if len(self.rows) % 2 else ()
                image = self.mail_check_images[False] if identifier and read else ""
                line = self.table.insert("", "end", values=("已读" if read else "● 未读", date, title),
                                         tags=tags, image=image)
                self.rows[line] = identifier, title, date, read
                if identifier:
                    self.by_identifier[identifier] = line
            self.has_more = bool(data.get("items")) and data.get("next_offset") is not None
            self.busy = False
            self.update_count()
            self.update_controls()

        def failed(error):
            self.busy = False
            self.count.configure(text=f"邮件读取失败 · {error}")
            self.update_controls()

        if self.submit(args, render, "正在读取站内邮件…", on_error=failed):
            self.busy = True
            self.count.configure(text="正在读取邮件…")
            self.update_controls()

    def update_count(self):
        self.count.configure(text=f"已加载 {len(self.rows):,} / {self.total:,} 封 · 未读 {self.unread:,}")

    def open_selected(self, retry=False):
        selection = self.table.selection()
        if not selection or not self.signed_in() or self.busy:
            return
        row = selection[0]
        identifier, title, date, read = self.rows[row]
        if not identifier or (identifier == self.focused_id and not retry):
            return
        self.focused_id = identifier

        def display(data):
            body = data.get("detail") or data.get("content") or data.get("body") or data.get("text") or ""
            self.reader.show(plain_text(data.get("title")) or title, date, str(body) if isinstance(body, str) else "",
                             html=True)

        if identifier in self.details:
            display(self.details[identifier])
            return

        def render(data):
            self.busy = False
            self.details[identifier] = data
            if not read:
                self.unread = max(0, self.unread - 1)
                self.rows[row] = identifier, title, date, True
                self.table.set(row, "状态", "已读")
                self.set_checked(row, False)
            display(data)
            # 标记一封邮件已读可能改变后续未读邮件的偏移量。
            if self.criteria[2] and not read and self.has_more:
                self.unread_dirty = True
            self.update_count()
            self.update_controls()
            self.after_idle(self.open_selected)

        def failed(error):
            self.busy = False
            self.reader.show(title, date, f"读取失败 · {error}")
            self.update_controls()
            self.after_idle(self.open_selected)

        if self.submit(("mail", "show", "--", identifier), render, "正在读取邮件正文…", on_error=failed):
            self.busy = True
            self.reader.show(title, date, "正在加载正文…")
            self.update_controls()


class FeedbackPage(widgets.Frame):
    modes = {"玩家反馈": "feedback", "评论管理": "comment", "审核意见": ""}

    def __init__(self, parent, submit, player_request, signed_in, platforms, open_review_mail, on_layout):
        super().__init__(parent, bg=BACKGROUND)
        self.submit, self.player_request = submit, player_request
        self.on_layout = on_layout
        self.signed_in, self.platforms = signed_in, platforms
        self.mode = "玩家反馈"
        self.rows = {}
        bar = heading(self, "反馈与评论")
        button(bar, "全站审核通知", open_review_mail, quiet=True).pack(side="right")
        tabs = widgets.Frame(self, bg=BACKGROUND)
        tabs.pack(fill="x", pady=(0, 10))
        self.tabs = {}
        for mode in self.modes:
            tab = button(tabs, mode, lambda chosen=mode: self.switch_mode(chosen),
                         primary=mode == self.mode, quiet=mode != self.mode)
            tab.pack(side="left", padx=(0, 6))
            self.tabs[mode] = tab

        filters = widgets.Frame(self, bg=SURFACE, padx=10, pady=8)
        filters.pack(fill="x", pady=(0, 9))
        self.platform = themed.Combobox(filters, values=tuple(platforms), width=13, state="readonly",
                                     style="Portal.TCombobox")
        self.platform.current(0)
        self.search_field = SearchField(filters, "作品名称 / 编号", bg=SURFACE, on_search=self.search, style="Portal.TEntry")
        self.search_field.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.query = self.search_field.entry
        button(filters, "搜索", self.search, primary=True).pack(side="left")
        button(filters, "清空搜索", self.reset_search, quiet=True).pack(side="left", padx=5)
        self.order = themed.Combobox(filters, values=("最新优先", "最早优先"), width=10,
                                  state="readonly", style="Portal.TCombobox")
        self.order.current(0)
        self.order.pack(side="left")
        self.order.bind("<<ComboboxSelected>>", lambda _: self.request(1))

        footer = widgets.Frame(self, bg=BACKGROUND)
        footer.pack(side="bottom", fill="x", pady=(9, 0))
        self.info = label(footer, color=MUTED)
        self.info.pack(side="left", fill="x", expand=True)
        self.details = button(footer, "查看详情", self.open_details, quiet=True)
        self.details.pack(side="left", padx=(4, 5))
        self.reply = button(footer, "回复", self.open_reply, primary=True)
        self.reply.pack(side="left", padx=(0, 12))
        self.page_text = widgets.StringVar(footer)
        self.navigation = PageNavigation(footer, lambda step: self.request(self.page + step),
                                         style="PortalQuiet.TButton", position=self.page_text)
        self.navigation.pack(side="left")
        self.table = PageTree(self, (("作品", 24), ("时间", 17), ("类型", 12),
                                     ("玩家", 13), ("回复状态", 10), ("内容摘要", 42)),
                              self.resize_page, compact=("作品", "时间", "玩家", "内容摘要"))
        self.table.pack(fill="both", expand=True)
        self.empty = label(self.table, "暂无记录", color=MUTED, bg=SURFACE)
        self.table.bind("<<TreeviewSelect>>", lambda _: self.update_buttons())
        self.table.bind("<Double-1>", lambda event: self.open_details() if self.table.identify_row(event.y) else None)
        self.table.bind("<Return>", lambda _: self.open_details())
        self.clear()

    def clear(self):
        self.pending = None
        self.page, self.total = 1, 0
        self.page_size = self.table.capacity
        self.loaded = False
        self.loading = False
        self.audit_rows = None
        self.applied_query = ""
        self.audit_title = ""
        self.query.delete(0, "end")
        self.clear_rows("暂无记录")
        self.update_pagination()

    def clear_rows(self, message):
        self.table.delete(*self.table.get_children())
        self.rows.clear()
        self.info.configure(text=message)
        self.empty.configure(text=message)
        self.empty.place(relx=.5, rely=.48, anchor="center")
        self.update_buttons()

    def switch_mode(self, mode, *, query=True):
        if mode == self.mode:
            return
        self.mode = mode
        self.clear()
        for name, button_ in self.tabs.items():
            button_.configure(style="PortalPrimary.TButton" if name == mode else "PortalQuiet.TButton")
        if mode == "审核意见":
            self.platform.pack(side="left", before=self.search_field, padx=(0, 8))
            self.search_field.caption.configure(text="作品编号")
            self.order.pack_forget()
            self.reply.pack_forget()
        else:
            self.platform.pack_forget()
            self.search_field.caption.configure(text="作品名称 / 编号")
            self.order.pack(side="left")
            self.reply.pack(side="left", before=self.navigation, padx=(0, 12))
        if query:
            self.search()

    def search(self, event=None):
        self.applied_query = self.query.get().strip()
        self.audit_title = ""
        self.audit_rows = None
        self.request(1)

    def reset_search(self):
        self.query.delete(0, "end")
        self.search()

    def show_work(self, category, identifier, name=""):
        self.switch_mode("审核意见", query=False)
        for title, code in self.platforms.items():
            if code == category:
                self.platform.set(title)
                break
        self.query.delete(0, "end")
        self.query.insert(0, identifier)
        self.applied_query = identifier
        self.audit_title = name
        self.audit_rows = None
        self.request(1)

    def resize_page(self):
        size = self.table.capacity
        if not self.loaded and not self.loading:
            self.on_layout()
            return
        if size != self.page_size and self.loaded and not self.loading:
            index = (self.page - 1) * self.page_size
            self.request(index // size + 1)

    def request(self, page):
        if not self.signed_in() or page < 1:
            return
        mode, query = self.mode, self.applied_query
        kind = self.modes[mode]
        category = self.platforms[self.platform.get()]
        order = "ASC" if self.order.current() == 1 else "DESC"
        if not kind and not query.isdecimal():
            self.pending = None
            self.page, self.total = 1, 0
            self.loaded = False
            self.clear_rows("输入作品编号查看审核意见，跨作品审核通知可在站内邮件查看")
            self.update_pagination()
            return
        size = self.table.capacity
        if not kind and self.audit_rows is not None:
            offset = (page - 1) * size
            self.display(self.audit_rows[offset:offset + size], page, len(self.audit_rows), size)
            return
        self.pending = (page, mode, query, category, order, size)
        self.run_pending()

    def run_pending(self):
        if self.pending is None or not self.signed_in():
            return
        token = self.pending
        page, mode, query, category, order, size = token
        kind = self.modes[mode]

        def current():
            return (self.mode == mode and self.applied_query == query
                    and (self.pending is None or self.pending == token))

        def ready(data):
            self.loading = False
            if not current():
                return
            raw = data.get("items", ()) if kind else data
            rows = [self.player_record(item, kind) if kind else self.audit_record(item, query)
                    for item in raw if isinstance(item, dict)]
            if not kind:
                self.audit_rows = rows
            total = data.get("total", 0) if kind else len(rows)
            self.display(rows[:size], page, total, size)
            self.resize_page()

        def failed(error):
            self.loading = False
            if current():
                self.clear_rows(f"读取失败 · {error}")

        if kind:
            span = next(span for span in (10, 20, 50) if span >= size)
            started = self.player_request(("list", kind, str((page - 1) * size), str(span),
                                           order, query), ready, "正在读取玩家记录…", on_error=failed)
        else:
            started = self.submit(("resource", "feedback", "--category", category, "--", query),
                                  ready, "正在读取审核意见…", on_error=failed)
        if started:
            self.pending = None
            self.loading = True
            self.clear_rows("正在读取选中的记录范围…")
            self.navigation.set_available(False, False)

    @staticmethod
    def player_record(item, kind):
        is_comment = kind == "comment"
        replies = item.get("developer_reply") if is_comment else item.get("reply")
        if isinstance(replies, list):
            replies = "\n".join(plain_text(entry.get("comment")) for entry in replies if isinstance(entry, dict))
        previous = plain_text(replies)
        date = item.get("publish_time" if is_comment else "create_time")
        timestamp = portal_datetime(date)
        images = item.get("pic_list")
        return {
            "id": str(item.get("_id") or ""),
            "work_id": str(item.get("iid") or ""),
            "work": plain_text(item.get("res_name")) or "未命名作品",
            "date": timestamp.strftime("%Y-%m-%d %H:%M:%S") if timestamp else date_text(date),
            "type": plain_text(item.get("comment_tag" if is_comment else "type")) or "默认类型",
            "author": plain_text(item.get("nickname" if is_comment else "commit_nickname")) or "玩家",
            "body": plain_text(item.get("user_comment" if is_comment else "content")),
            "previous": previous,
            "images": [url for url in images if isinstance(url, str) and url.startswith("https://")]
                      if isinstance(images, list) else [],
            "uid": str(item.get("uid") or ""),
            "rating": plain_text(item.get("stars")) if is_comment else "",
            "likes": plain_text(item.get("good_num")) if is_comment else "",
            "can_reply": bool(item.get("_id")) and (
                not item.get("developer_reply") if is_comment else not (item.get("forbid_reply") or item.get("reply_again"))
            ),
        }

    def audit_record(self, item, identifier):
        body = plain_text(item.get("rich_feedback") or item.get("feedback") or item.get("content"))
        if item.get("pack_error_code"):
            body += f"\n\n打包错误码 {item['pack_error_code']}"
        return {"work": self.audit_title or identifier, "work_id": identifier,
                "date": date_text(item.get("create_time") or item.get("time")), "type": "审核意见",
                "author": "平台审核", "body": body, "previous": "", "images": [], "can_reply": False}

    def display(self, rows, page, total, size):
        self.page, self.total, self.page_size = page, int(total or 0), size
        self.loaded = True
        scope = self.applied_query or "全部作品"
        self.clear_rows(f"{scope} · 共 {self.total:,} 条" if rows else f"{scope} · 暂无记录")
        if rows:
            self.empty.place_forget()
        for index, row in enumerate(rows):
            status = "已回复" if row["previous"] else "可回复" if row["can_reply"] else "—"
            excerpt = " ".join(row["body"].split())
            if row["images"]:
                excerpt = f"[图片 {len(row['images'])} 张] {excerpt}"
            iid = self.table.insert("", "end", values=(row["work"], row["date"], row["type"], row["author"],
                                                       status, excerpt), tags=("alternate",) if index % 2 else ())
            self.rows[iid] = row
        self.update_pagination()

    def update_pagination(self):
        pages = max(1, (self.total + self.page_size - 1) // self.page_size)
        self.page_text.set(f"{self.page} / {pages}")
        self.navigation.set_available(self.page > 1, self.page < pages)

    def selected(self):
        selection = self.table.selection()
        return self.rows.get(selection[0]) if selection else None

    def update_buttons(self):
        row = self.selected()
        self.details.state(["!disabled" if row else "disabled"])
        self.reply.state(["!disabled" if row and row["can_reply"] else "disabled"])
        self.reply.configure(text="再次回复" if row and row["previous"] and row["can_reply"] else "回复")

    def open_details(self):
        if row := self.selected():
            self.show_record(row, "记录详情")

    def open_reply(self):
        row = self.selected()
        kind = self.modes[self.mode]
        if kind and row and row["can_reply"]:
            self.show_record(row, "回复评论" if kind == "comment" else "回复玩家反馈", focus_reply=True)

    def show_record(self, row, title, *, focus_reply=False):
        kind = self.modes[self.mode]
        dialog, panel = read_panel(self, title, size=(810, 615))
        footer = widgets.Frame(panel, bg=SURFACE)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        button(footer, "关闭", dialog.dismiss, quiet=True).pack(side="right")
        box = self.reply_composer(panel, footer, dialog, row, kind) if kind and row["can_reply"] else None
        if row["images"]:
            images = widgets.Frame(panel, bg=SURFACE)
            images.pack(side="bottom", fill="x", pady=(6, 0))
            for index, url in enumerate(row["images"], 1):
                button(images, f"查看图片 {index}", lambda link=url: webbrowser.open_new_tab(link), quiet=True).pack(
                    side="left", padx=3)

        reader = ReaderPane(panel, "")
        if kind == "comment":
            fields = (("玩家 UID", row.get("uid")), ("评分", row.get("rating")), ("点赞", row.get("likes")))
            stats = widgets.Frame(reader, bg=SURFACE)
            stats.pack(before=reader.content, fill="x", pady=(0, 9))
            for caption, value in fields:
                if value:
                    display_value = f"{value} / 5" if caption == "评分" else value
                    fact = label(stats, f"{caption}  {display_value}", color=CYAN)
                    fact.pack(side="left", padx=(0, 14))
                    bind_label_copy(fact, value)
        body = row["body"] or "暂无正文"
        if row["previous"]:
            body += f"\n\n已有回复\n{row['previous']}"
        reader.show(row["work"], " · ".join((row["work_id"], row["author"], row["type"], row["date"])), body)
        reader.pack(fill="both", expand=True)
        dialog.show()
        if focus_reply and box is not None:
            box.focus_set()

    def reply_composer(self, parent, footer, dialog, row, kind):
        limit = 100 if kind == "comment" else 500
        composer = widgets.Frame(parent, bg=SURFACE, padx=10, pady=8)
        composer.pack(side="bottom", fill="x", pady=(6, 0))
        label(composer, "回复评论" if kind == "comment" else "回复玩家反馈", bold=True).pack(fill="x", pady=(0, 4))
        box = widgets.Text(composer, height=4, bg=SURFACE_ALT, fg=TEXT, insertbackground=TEXT, wrap="word",
                      highlightthickness=1, highlightbackground=LINE, padx=8, pady=5,
                      font=("Microsoft YaHei UI", 10))
        box.pack(fill="x")
        label(composer, "回复发布后会通知玩家" if kind == "comment" else "回复将提交到开发者平台",
              color=MUTED, size=9).pack(fill="x", pady=(4, 0))
        status = label(footer, f"0 / {limit} 字", color=MUTED)
        status.pack(side="left", fill="x", expand=True, padx=8)
        blocked = False

        def read():
            content = box.get("1.0", "end-1c").strip()
            return content, len(content.encode("utf-16-le")) // 2

        def update_count(event):
            if not box.edit_modified():
                return
            box.edit_modified(False)
            if not blocked:
                _, length = read()
                status.configure(text=f"{length} / {limit} 字")
                send.state(["!disabled" if 0 < length <= limit else "disabled"])

        def post():
            nonlocal blocked
            if blocked:
                return
            content, length = read()
            if not 0 < length <= limit:
                status.configure(text=f"请输入 1 到 {limit} 字")
                return

            def ready(data):
                if self.winfo_exists():
                    if dialog.winfo_exists():
                        dialog.dismiss()
                    if self.modes[self.mode] == kind:
                        self.request(self.page)

            def failed(error):
                nonlocal blocked
                if dialog.winfo_exists():
                    status.configure(text=str(error))
                    if getattr(error, "code", "") != "outcome_unknown":
                        blocked = False
                        box.configure(state="normal")
                        send.state(["!disabled"])

            if self.player_request(("reply", kind, row["id"]), ready, "正在提交回复…",
                                   content=content, on_error=failed):
                blocked = True
                status.configure(text="正在提交…")
                send.state(["disabled"])
                box.configure(state="disabled")
            else:
                status.configure(text="当前有平台请求正在处理，请稍后重试")

        send = button(footer, "提交回复", post, primary=True)
        send.pack(side="right", padx=7)
        send.state(["disabled"])
        box.bind("<<Modified>>", update_count)
        return box
