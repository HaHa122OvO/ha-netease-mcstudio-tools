"用平台命令提供可操作的账号、统计和榜单页面。"
import csv
from datetime import date, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed

from PIL import Image
from bedrock_ui.qt_api import pil_pixmap

from creator_platform.channels import detail_dialog, records_table
from creator_platform.layout import (BACKGROUND, MUTED, SURFACE,
                                   button, date_text, heading, label, plain_text)
from bedrock_ui.collections import ScrollPanel
from bedrock_ui.dialogs import filedialog, messagebox
from bedrock_ui.navigation import PageNavigation, filter_choice
from bedrock_ui.skin import pixel_icon
from creator_platform.media import artwork_cover, request_thumbnail


RANK_TYPES = {
    "手游热门飙升": "pe_hot", "热搜榜": "hot_search", "手游免费榜": "pe_download",
    "手游畅销榜": "pe_sell", "端游下载榜": "pc_download", "端游点赞榜": "pc_like",
}
RANK_KINDS = {"模组": "mods", "地图": "maps", "材质光影": "textures", "联机大厅": "multiplayer"}
STAT_PLATFORMS = {"手机版": "pe", "电脑版": "java"}
STAT_MODES = {"区间下载": "downloads", "累计下载": "total", "收益与退款": "income"}
DOWNLOAD_COLUMNS = (("作品", 240, "name"), ("作品编号", 168, "id"), ("下载次数", 125, "downloads"))
INCOME_COLUMNS = (*DOWNLOAD_COLUMNS, ("钻石", 78, "diamonds"), ("绿宝石", 84, "points"),
                  ("订单", 78, "orders"), ("待退款", 78, "refund_pending"),
                  ("已退款", 78, "refunded"), ("其他退款", 78, "refund_other"),
                  ("状态", 160, "error"))


def scalar(value):
    return plain_text(value) if type(value) in (str, int, float) else ""


def first_value(values, *keys):
    for key in keys:
        value = values.get(key)
        if value is not None and value != "":
            return value
    return None


def format_number(value):
    if type(value) is int:
        return f"{value:,}"
    if type(value) is float:
        return f"{value:,.2f}"
    return scalar(value) or "—"


def bool_text(value):
    if value in (True, 1, "1", "true"):
        return "是"
    if value in (False, 0, "0", "false"):
        return "否"
    return scalar(value)


def mask_contact(value, *, email=False):
    value = scalar(value)
    if not value:
        return ""
    if email:
        name, separator, domain = value.partition("@")
        return f"{name[:2]}***@{domain}" if name and separator and domain else "***"
    return f"{value[:3]}****{value[-2:]}" if len(value) > 5 else "***"


def profile_rows(data):
    author = data.get("author") or {}
    user = data.get("user") or {}
    profile = (
        ("开发者昵称", first_value(user, "nickname", "nick_name", "display_name", "user_name", "name")),
        ("账号编号", first_value(user, "uid", "user_id", "account_id", "id")),
        ("作者状态", first_value(author, "status", "author_status")),
        ("创作者简介", first_value(author, "description", "bio", "brief", "intro")),
        ("实名认证", bool_text(user.get("is_unirealname"))),
        ("邮箱", mask_contact(user.get("email"), email=True)),
        ("手机号", mask_contact(first_value(user, "mobile", "phone"))),
        ("签约主体", user.get("provider_name")),
        ("资料更新时间", date_text(first_value(author, "updated_at", "update_time", "updatedAt"))),
    )
    permissions = (
        ("可设置更新推送", bool_text(user.get("can_set_item_update_push"))),
        ("官方资质", bool_text(user.get("official_authority")) if isinstance(user.get("official_authority"), bool)
         else user.get("official_authority")),
    )
    return (
        ("账号资料", [(title, scalar(value)) for title, value in profile if scalar(value) not in ("", "—")]),
        ("平台权限", [(title, scalar(value)) for title, value in permissions if scalar(value)]),
    )


class ProfilePage(widgets.Frame):
    def __init__(self, parent, submit, signed_in):
        super().__init__(parent, bg=BACKGROUND)
        self.submit, self.signed_in = submit, signed_in
        bar = heading(self, "账号管理", "开发者资料和平台权限")
        button(bar, "刷新资料", self.refresh, primary=True).pack(side="right")
        self.scroller = ScrollPanel(self)
        self.scroller.pack(fill="both", expand=True)
        self.clear()

    def refresh(self):
        if not self.signed_in():
            return
        self.submit(("profile",), self.display, "正在读取开发者资料…",
                    on_error=lambda error: self.clear(f"资料读取失败 · {error}"))

    def clear(self, text="登录后查看开发者资料"):
        for widget in self.scroller.body.winfo_children():
            widget.destroy()
        if text:
            label(self.scroller.body, text, color=MUTED).pack(fill="x", pady=8)

    def display(self, data):
        self.clear("")
        sections = profile_rows(data)
        if not any(rows for _, rows in sections):
            self.clear("平台未返回可显示的账号资料")
            return
        for title, rows in sections:
            if not rows:
                continue
            card = widgets.Frame(self.scroller.body, bg=SURFACE, padx=15, pady=12)
            card.pack(fill="x", pady=(0, 10))
            label(card, title, size=13, bold=True).pack(fill="x", pady=(0, 7))
            for name, value in rows:
                row = widgets.Frame(card, bg=SURFACE)
                row.pack(fill="x", pady=4)
                label(row, name, size=9, color=MUTED, width=15).pack(side="left", anchor="n")
                field = label(row, value, wraplength=550)
                field.pack(side="left", fill="x", expand=True)
                row.bind("<Configure>", lambda event, text=field: text.configure(wraplength=max(170, event.width - 145)))
        self.scroller.bind_wheel(self.scroller.body)


def stat_dates(start, end):
    left, right = date.fromisoformat(start), date.fromisoformat(end)
    if left.isoformat() != start or right.isoformat() != end:
        raise ValueError("日期格式应为 YYYY-MM-DD。")
    if left > right:
        raise ValueError("起始日期不能晚于结束日期。")
    return left.isoformat(), right.isoformat()


def csv_value(value):
    if isinstance(value, str):
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
            return "'" + value
    return value


def export_rows(path, columns, rows):
    destination = Path(path)
    temp = None
    try:
        with NamedTemporaryFile(dir=destination.parent, prefix="ha-stat-", suffix=".csv",
                                delete=False, mode="w", encoding="utf-8-sig", newline="") as out:
            temp = Path(out.name)
            writer = csv.writer(out)
            writer.writerow(title for title, _, _ in columns)
            for row in rows:
                writer.writerow(csv_value(scalar(row.get(key)) if key in ("name", "id", "error")
                                          else row.get(key, "")) for _, _, key in columns)
        temp.replace(destination)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


class InsightsPage(widgets.Frame):
    def __init__(self, parent, start_request, signed_in, client):
        super().__init__(parent, bg=BACKGROUND)
        self.start_request, self.signed_in, self.client = start_request, signed_in, client
        self.rows = []
        self.columns = DOWNLOAD_COLUMNS
        self.summary = {}
        bar = heading(self, "数据分析与收益", "按日期和作品查询下载、订单与退款")
        self.export = button(bar, "导出 CSV…", self.save_csv, quiet=True)
        self.export.pack(side="right")
        filters = widgets.Frame(self, bg=SURFACE, padx=10, pady=8)
        filters.pack(fill="x", pady=(0, 8))
        self.platform = filter_choice(filters, "平台", STAT_PLATFORMS, 8, style="Portal.TCombobox")
        self.mode = filter_choice(filters, "统计项目", STAT_MODES, 12, style="Portal.TCombobox")
        yesterday = date.today() - timedelta(days=1)
        self.first = self.entry(filters, "起始日期", yesterday.replace(day=1).isoformat(), 11)
        self.last = self.entry(filters, "截止日期", yesterday.isoformat(), 11)
        self.query = self.entry(filters, "作品名称或编号（可留空）", "", 12, expand=True)
        self.run = button(filters, "查询数据", self.refresh, primary=True)
        self.run.pack(side="right", anchor="s")
        self.result = widgets.Frame(self, bg=BACKGROUND)
        self.result.pack(fill="both", expand=True)
        self.message = label(self, color=MUTED)
        self.message.pack(fill="x", pady=(8, 0))
        self.clear()

    def entry(self, parent, title, value, width, *, expand=False):
        group = widgets.Frame(parent, bg=parent.cget("bg"))
        group.pack(side="left", padx=(0, 7), fill="x", expand=expand)
        label(group, title, color=MUTED, size=9).pack(anchor="w", pady=(0, 3))
        widget = themed.Entry(group, width=width, style="Portal.TEntry")
        widget.insert(0, value)
        widget.pack(fill="x")
        widget.bind("<Return>", lambda _: self.refresh())
        return widget

    def clear(self):
        self.rows.clear()
        self.summary.clear()
        self.display({}, DOWNLOAD_COLUMNS, "填写筛选条件后查询" if self.signed_in() else "登录后查看作品数据")

    def refresh(self):
        if not self.signed_in():
            self.message.configure(text="请先登录开发者账号")
            return
        try:
            start, end = stat_dates(self.first.get().strip(), self.last.get().strip())
        except ValueError:
            self.message.configure(text="请输入有效且按先后排列的日期，格式为 YYYY-MM-DD")
            return
        platform = STAT_PLATFORMS[self.platform.get()]
        mode = STAT_MODES[self.mode.get()]
        query = self.query.get().strip()
        columns = INCOME_COLUMNS if mode == "income" else DOWNLOAD_COLUMNS
        caption = f"{self.platform.get()} · {self.mode.get()} · {start} 至 {end}"
        args = ["income"] if mode == "income" else ["mods", "sales"]
        args.extend(("--category", platform, "--from", start, "--to", end))
        if mode == "total":
            args.append("--total")

        def fetch():
            if query:
                matches = self.client.run("mods", "list", "--category", platform, f"--query={query}", timeout=45)
                identifiers = [str(item["id"]) for item in matches.get("items", ()) if item.get("id")]
                if not identifiers:
                    return {"items": []}
                args.append(f"--id={','.join(identifiers)}")
            return self.client.run(*args, timeout=420 if mode == "income" else 100)

        def ready(data):
            self.run.state(["!disabled"])
            self.display(data, columns, caption)

        def fail(error):
            self.run.state(["!disabled"])
            details = getattr(error, "details", None)
            if getattr(error, "code", "") == "partial_income" and isinstance(details, dict):
                self.display(details, columns, f"{caption} · 部分作品读取失败")
            else:
                self.display({}, columns, f"查询失败 · {error}")

        if self.start_request(fetch, ready, "正在读取平台作品统计…", fail):
            self.run.state(["disabled"])
            self.export.state(["disabled"])
            self.message.configure(text=f"正在查询 · {caption}")

    def display(self, data, columns, caption):
        self.columns = columns
        self.rows = list(data.get("items") or [])
        self.summary = data.get("totals") or {}
        for child in self.result.winfo_children():
            child.destroy()
        table = records_table(self.result, [(title, width) for title, width, _ in columns], height=12)
        table.column("作品", stretch=True)
        for title, _, key in columns:
            table.heading(title, command=lambda k=key: self.sort(table, k))
        self.order = None
        self.fill(table)
        self.export.state(["!disabled" if self.rows else "disabled"])
        counts = [f"{len(self.rows):,} 件作品"]
        if self.rows:
            downloads = sum(row.get("downloads", 0) for row in self.rows if type(row.get("downloads")) is int)
            counts.append(f"下载 {downloads:,}")
            if self.summary:
                partial = "已返回" if data.get("partial") else "合计"
                counts.append(f"{partial}钻石 {format_number(self.summary.get('diamonds'))}")
        self.message.configure(text=f"{caption} · {' · '.join(counts)}" if self.rows else caption)

    def fill(self, table):
        table.delete(*table.get_children())
        for index, row in enumerate(self.rows):
            cells = [("查询失败" if row.get("error") else "成功") if key == "error"
                     else (scalar(row.get(key)) or "—") if key in ("id", "name")
                     else format_number(row.get(key)) for _, _, key in self.columns]
            table.insert("", "end", values=cells, tags=("alternate",) if index % 2 else ())

        def show_error(event):
            item = table.identify_row(event.y)
            if item:
                row = self.rows[table.index(item)]
                if row.get("error"):
                    detail_dialog(self, scalar(row.get("name")) or "作品统计", [],
                                  scalar(row.get("error")) or "该作品统计读取失败")

        table.bind("<Double-1>", show_error)

    def sort(self, table, key):
        reverse = not (self.order == (key, True)) if key not in ("name", "id", "error") else self.order == (key, False)
        self.order = key, reverse

        def value(row):
            raw = row.get(key)
            if key in ("name", "id", "error"):
                return scalar(raw).casefold()
            return raw if type(raw) in (int, float) else -1

        self.rows.sort(key=value, reverse=reverse)
        self.fill(table)

    def save_csv(self):
        if not self.rows:
            return
        path = filedialog.asksaveasfilename(parent=self, title="保存作品统计", defaultextension=".csv",
                                            initialfile="作品统计.csv", filetypes=[("CSV", "*.csv")])
        if path:
            try:
                export_rows(path, self.columns, self.rows)
            except OSError as error:
                messagebox.showerror("导出失败", str(error), parent=self)
            else:
                self.message.configure(text=f"已导出 {Path(path).name}")


class RankingPage(widgets.Frame):
    limit = 30
    thumbnail_size = 32

    def __init__(self, parent, submit, signed_in):
        super().__init__(parent, bg=BACKGROUND)
        self.submit, self.signed_in = submit, signed_in
        self.rows = {}
        self.thumbnail_jobs = {}
        self.thumbnails = {}
        self.thumbnail_timer = None
        self.page = 1
        self.criteria = None
        self.has_next = False
        heading(self, "作品榜单", "查看平台榜单与作品介绍")
        filters = widgets.Frame(self, bg=SURFACE, padx=10, pady=8)
        filters.pack(fill="x", pady=(0, 8))
        self.board = filter_choice(filters, "榜单", RANK_TYPES, 15, style="Portal.TCombobox")
        self.kind = filter_choice(filters, "资源类别", RANK_KINDS, style="Portal.TCombobox")
        self.board.bind("<<ComboboxSelected>>", self.refresh)
        self.kind.bind("<<ComboboxSelected>>", self.refresh)
        button(filters, "刷新榜单", self.refresh, primary=True).pack(side="right", anchor="s")
        footer = widgets.Frame(self, bg=BACKGROUND)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.info = label(footer, color=MUTED)
        self.info.pack(side="left")
        self.navigation = PageNavigation(footer, lambda step: self.load(self.page + step), style="PortalQuiet.TButton")
        self.navigation.pack(side="right")
        button(footer, "查看作品", self.open_selected).pack(side="right", padx=4)
        self.table = records_table(self, (("排名", 66), ("作品名称", 235), ("开发者", 145), ("排名变化", 92), ("指标", 148)))
        self.table.configure(show=("tree", "headings"))
        self.table.heading("#0", text="封面", anchor="w")
        self.table.column("#0", width=60, minwidth=60, stretch=False, anchor="w")
        self.table.column("作品名称", stretch=True)
        self.cover_placeholder = pixel_icon(self.table, "icon_crafting", 26)
        self.bind("<Destroy>", self.cancel_thumbnails, add="+")
        self.table.bind("<Double-1>", lambda _: self.open_selected())
        self.table.bind("<Return>", lambda _: self.open_selected())
        self.clear()

    def clear(self):
        self.clear_entries()
        self.page, self.criteria, self.has_next = 1, None, False
        self.navigation.set_available(False, False)
        self.info.configure(text="登录后查看平台榜单" if not self.signed_in() else "请选择榜单")

    def cancel_thumbnails(self, event=None):
        if event is not None and event.widget is not self:
            return
        if self.thumbnail_timer is not None:
            self.after_cancel(self.thumbnail_timer)
            self.thumbnail_timer = None
        for future in self.thumbnail_jobs.values():
            future.cancel()
        self.thumbnail_jobs.clear()

    def clear_entries(self):
        self.cancel_thumbnails()
        self.table.delete(*self.table.get_children())
        self.rows.clear()
        self.thumbnails.clear()

    def fill_thumbnails(self):
        self.thumbnail_timer = None
        for iid, future in tuple(self.thumbnail_jobs.items()):
            if not future.done():
                continue
            self.thumbnail_jobs.pop(iid)
            image = future.result()
            if image is not None:
                tile = Image.new("RGBA", (self.thumbnail_size, self.thumbnail_size))
                tile.paste(image, ((tile.width - image.width) // 2, (tile.height - image.height) // 2))
                photo = pil_pixmap(tile, master=self)
                self.thumbnails[iid] = photo
                self.table.item(iid, image=photo)
        if self.thumbnail_jobs:
            self.thumbnail_timer = self.after(40, self.fill_thumbnails)

    def refresh(self, event=None):
        board = RANK_TYPES[self.board.get()]
        self.kind.configure(state="disabled" if board == "hot_search" else "readonly")
        self.load(1, (board, "mods" if board == "hot_search" else RANK_KINDS[self.kind.get()]))

    def load(self, page, criteria=None):
        if not self.signed_in() or page < 1 or (criteria is None and page > self.page and not self.has_next):
            return
        selected = criteria or self.criteria
        if selected is None:
            return
        board, kind = selected

        def display(data):
            self.page, self.criteria = page, selected
            self.clear_entries()
            for index, entry in enumerate(data.get("items", ())):
                name = scalar(first_value(entry, "res_name", "item_name", "content")) or "未命名"
                rank = first_value(entry, "score_rank", "rank") or (page - 1) * self.limit + index + 1
                change = self.rank_change(entry, rank)
                metric = self.rank_metric(entry, board)
                iid = self.table.insert("", "end", image=self.cover_placeholder or "",
                                        values=(rank, name, scalar(entry.get("developer_name")), change, metric),
                                        tags=("alternate",) if index % 2 else ())
                cover = artwork_cover(entry)
                self.rows[iid] = name, scalar(first_value(entry, "iid", "item_id")), board, cover
                if cover:
                    self.thumbnail_jobs[iid] = request_thumbnail(cover, self.thumbnail_size)
            if self.thumbnail_jobs:
                self.thumbnail_timer = self.after(40, self.fill_thumbnails)
            self.has_next = data.get("next_offset") is not None and bool(self.rows)
            self.navigation.set_available(page > 1, self.has_next)
            self.info.configure(text=f"第 {page} 页 · 共 {format_number(data.get('total', 0))} 件作品")

        def failed(error):
            self.info.configure(text=f"榜单读取失败 · {error}")

        self.submit(("rank", "--type", board, "--kind", kind, "--page", str(page), "--limit", str(self.limit)),
                    display, "正在读取作品榜单…", on_error=failed)

    @staticmethod
    def rank_change(entry, rank):
        try:
            previous = int(entry.get("last_rank", 0))
            if previous == -1:
                return "新上榜"
            change = entry.get("rank_change")
            delta = int(change) if change is not None else int(rank) - previous if previous > 0 else 0
        except (TypeError, ValueError):
            return "—"
        return f"↑ {-delta}" if delta < 0 else f"↓ {delta}" if delta > 0 else "—"

    @staticmethod
    def rank_metric(entry, board):
        if board == "hot_search":
            try:
                return f"搜索指数 {100 * float(entry.get('hot_search_value')):.1f}"
            except (TypeError, ValueError):
                return "—"
        if board == "pe_hot":
            rating = entry.get("star_adjusted")
            return f"评分 {format_number(rating)}" if rating is not None else "—"
        name = {"pe_download": "七天下载", "pc_download": "七天下载",
                "pe_sell": "周钻石收入", "pc_like": "七天点赞"}[board]
        value = entry.get("rank_metric_value")
        return f"{name} {format_number(value)}" if value is not None else "—"

    def open_selected(self):
        chosen = self.table.selection()
        if not chosen or chosen[0] not in self.rows:
            return
        name, identifier, board, cover = self.rows[chosen[0]]
        if not identifier.isascii() or not identifier.isdecimal():
            self.info.configure(text="此榜单条目没有作品详情入口")
            return
        platform = "pc" if board.startswith("pc_") else "pe"

        def show(data):
            detail = data.get("detail") or {}
            body = first_value(detail, "description_html", "description", "summary", "brief")
            metadata = [("作品编号", identifier), ("平台", "电脑版" if platform == "pc" else "手机版"),
                        ("开发者", scalar(first_value(detail, "developer", "developer_name", "author"))),
                        ("更新时间", date_text(first_value(detail, "updated_at", "published_at")))]
            images = detail.get("images")
            gallery = images if isinstance(images, list) else ()
            detail_dialog(self, scalar(first_value(detail, "title", "name")) or name, metadata,
                          body if isinstance(body, str) else "", rich=isinstance(body, str) or bool(gallery),
                          cover=artwork_cover(detail) or cover, gallery=gallery)

        self.submit(("store", "detail", "--platform", platform, "--", identifier), show, "正在读取榜单作品…")
