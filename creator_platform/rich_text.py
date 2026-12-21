"使用 Qt 文本控件编辑简介，以 HTML 保存格式。"
from dataclasses import dataclass, replace
from html import escape
from html.parser import HTMLParser
import re
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import font, themed
from urllib.parse import urlsplit
import webbrowser

from creator_platform.media import ImagePreview, image_url
from creator_platform.layout import FIELD, LINE, MUTED, SURFACE, TEXT, button, label
from bedrock_ui.dialogs import colorchooser, simpledialog


@dataclass(frozen=True)
class Style:
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    size: int = 11
    foreground: str = ""
    background: str = ""
    align: str = "left"
    link: str = ""
    image: tuple = ()


DEFAULT = Style()
BLOCKS = {"p", "div", "blockquote", "ul", "ol", "li", "h1", "h2", "h3", "h4"}
COLOR = re.compile(r"(?:#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?|[A-Za-z]{1,24})$")
IMAGE_FIELDS = {"src", "alt", "width", "height", "data-fp-body", "data-fp-sign"}


def description_image(attrs):
    return image_url(attrs.get("src")) or image_url({"body": attrs.get("data-fp-body")})


def web_url(value):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if value.startswith("//"):
        value = "https:" + value
    try:
        parts = urlsplit(value)
        if parts.scheme in ("http", "https") and parts.hostname and not (parts.username or parts.password):
            return value
    except ValueError:
        pass
    return ""


class DescriptionParser(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.stack = [("", DEFAULT)]
        self.runs = []
        self.pending_break = False
        self.hidden = []
        self.feed(source)
        self.close()

    def append(self, value, style):
        if not value:
            return
        if self.runs and not style.image and self.runs[-1][1] == style:
            self.runs[-1] = self.runs[-1][0] + value, style
        else:
            self.runs.append((value, style))

    def line_break(self):
        if self.runs and not self.runs[-1][0].endswith("\n"):
            self.append("\n", DEFAULT)

    def handle_starttag(self, tag, pairs):
        if tag in {"script", "style", "iframe", "object"}:
            self.hidden.append(tag)
        if self.hidden:
            return
        if tag in BLOCKS:
            self.line_break()
        attrs = dict(pairs)
        style = self.stack[-1][1]
        if tag == "br":
            self.append("\n", DEFAULT)
            return
        if tag == "img":
            if web_url(attrs.get("src")) or description_image(attrs):
                image = tuple((key, value) for key, value in pairs if key in IMAGE_FIELDS and value is not None)
                self.append("〔" + (attrs.get("alt") or "原有图片")[:100] + "〕", replace(style, image=image))
            return
        if tag in {"hr", "input", "meta", "link", "source", "wbr"}:
            return
        flags = {"b": "bold", "strong": "bold", "em": "italic", "i": "italic",
                 "u": "underline", "s": "strike", "del": "strike", "strike": "strike"}
        if tag in flags:
            style = replace(style, **{flags[tag]: True})
        if tag.startswith("h") and tag in BLOCKS:
            style = replace(style, size={"h1": 22, "h2": 18, "h3": 15, "h4": 13}[tag], bold=True)
        if tag == "a":
            style = replace(style, link=web_url(attrs.get("href")))
        for part in (attrs.get("style") or "").split(";"):
            key, _, value = part.partition(":")
            key, value = key.strip().lower(), value.strip().lower()
            if key in {"color", "background-color"}:
                rgb = re.fullmatch(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", value)
                if rgb and all(int(channel) <= 255 for channel in rgb.groups()):
                    value = "#" + "".join(f"{int(channel):02x}" for channel in rgb.groups())
                if COLOR.fullmatch(value):
                    style = replace(style, **{"foreground" if key == "color" else "background": value})
            elif key == "text-align" and value in {"left", "center", "right"}:
                style = replace(style, align=value)
            elif key == "font-size":
                size = re.fullmatch(r"(\d{1,2})(pt|px)", value)
                if size:
                    amount = int(size[1])
                    style = replace(style, size=max(8, min(36, amount if size[2] == "pt" else round(amount * .75))))
            elif key == "font-weight" and value in {"bold", "600", "700", "800", "900"}:
                style = replace(style, bold=True)
            elif key == "font-style" and value == "italic":
                style = replace(style, italic=True)
            elif key == "text-decoration":
                style = replace(style, underline=style.underline or "underline" in value,
                                strike=style.strike or "line-through" in value)
        if attrs.get("align") in {"left", "center", "right"}:
            style = replace(style, align=attrs["align"])
        if tag == "font" and COLOR.fullmatch(attrs.get("color") or ""):
            style = replace(style, foreground=attrs["color"])
        self.stack.append((tag, style))
        self.pending_break = False

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break
        if tag in BLOCKS:
            self.pending_break = True

    def handle_data(self, data):
        if self.hidden or (self.pending_break and not data.strip()):
            return
        if self.pending_break:
            self.line_break()
        self.pending_break = False
        self.append(data, self.stack[-1][1])


def render_runs(runs):
    lines, fragments, alignment = [], [], "left"
    for value, style in runs:
        parts = value.split("\n")
        for index, part in enumerate(parts):
            if index:
                lines.append((alignment, fragments))
                fragments, alignment = [], "left"
            if not part:
                continue
            if not fragments:
                alignment = style.align
            if style.image:
                attrs = " ".join(f'{key}="{escape(val, quote=True)}"' for key, val in style.image)
                fragments.append(f"<img {attrs}>")
                continue
            body = escape(part)
            css = []
            for key, val in (("color", style.foreground), ("background-color", style.background),
                             ("font-size", f"{style.size}pt" if style.size != DEFAULT.size else "")):
                if val:
                    css.append(f"{key}:{val}")
            if css:
                body = f'<span style="{";".join(css)}">{body}</span>'
            for active, tag in ((style.bold, "strong"), (style.italic, "em"),
                                (style.underline, "u"), (style.strike, "s")):
                if active:
                    body = f"<{tag}>{body}</{tag}>"
            if style.link:
                body = f'<a href="{escape(style.link, quote=True)}">{body}</a>'
            fragments.append(body)
    lines.append((alignment, fragments))
    return "".join(
        f'<p style="text-align:{align}">{"".join(parts) or "<br>"}</p>' if align != "left"
        else f'<p>{"".join(parts) or "<br>"}</p>'
        for align, parts in lines
    )


class RichDescription(widgets.Frame):
    def __init__(self, parent, source, add_image=None, *, read_only=False, gallery=()):
        super().__init__(parent, bg=SURFACE)
        self.read_only = read_only
        self.gallery = gallery
        self.previews = []
        self.fonts = {}
        self.styles = {}
        self.tags = {}
        if not read_only:
            toolbar = widgets.Frame(self, bg=SURFACE)
            toolbar.pack(fill="x", pady=(0, 7))
            size = themed.Combobox(toolbar, values=("正文", "小标题", "标题"), width=7,
                                state="readonly", style="Portal.TCombobox")
            size.current(0)
            size.pack(side="left", padx=(0, 6))
            size.bind("<<ComboboxSelected>>", lambda _: self.format(size=(11, 15, 20)[size.current()]))
            for title, key in (("加粗", "bold"), ("斜体", "italic"), ("下划线", "underline"),
                               ("删除线", "strike")):
                button(toolbar, title, lambda name=key: self.toggle(name), quiet=True).pack(side="left")
            align = themed.Combobox(toolbar, values=("左对齐", "居中", "右对齐"), width=7,
                                 state="readonly", style="Portal.TCombobox")
            align.current(0)
            align.pack(side="left", padx=6)
            align.bind("<<ComboboxSelected>>", lambda _: self.format(
                whole_line=True, align=("left", "center", "right")[align.current()]))
            for title, action in (("文字颜色", lambda: self.choose_color("foreground")),
                                  ("背景色", lambda: self.choose_color("background")), ("链接", self.choose_link),
                                  ("插入图片", add_image), ("预览", self.preview)):
                if action is not None:
                    button(toolbar, title, action, quiet=True).pack(side="left")

        body = widgets.Frame(self, bg=SURFACE)
        body.pack(fill="both", expand=True)
        self.text = widgets.Text(body, height=13, bg=FIELD, fg=TEXT, wrap="word", insertbackground=TEXT,
                            exportselection=False, undo=True, highlightthickness=1, highlightbackground=LINE,
                            padx=10, pady=8, font=("Microsoft YaHei UI", 11))
        self.text.pack(side="left", fill="both", expand=True)
        scroll = themed.Scrollbar(body, command=self.text.yview)
        scroll.pack(side="right", fill="y")
        self.text.configure(yscrollcommand=scroll.set)
        self.count = label(self, color=MUTED)
        self.count.pack(anchor="e", pady=(3, 0))
        self.load(source)
        if read_only:
            self.pressed_link = None
            self.text_cursor = self.text.cget("cursor") or "xterm"
            self.text.bind("<Configure>", self.resize_previews)
            self.text.bind("<Motion>", self.hover_link, add="+")
            self.text.bind("<Leave>", lambda _: self.text.configure(cursor=self.text_cursor), add="+")
            self.text.bind("<ButtonPress-1>", self.remember_link_press, add="+")
            self.text.bind("<ButtonRelease-1>", self.open_clicked_link, add="+")
        else:
            self.text.bind("<<Modified>>", self.update_count)
        for key, attr in (("b", "bold"), ("i", "italic"), ("u", "underline")):
            if not read_only:
                self.text.bind("<Control-" + key + ">", lambda _, name=attr: self.toggle(name))
        if read_only:
            self.text.configure(state="disabled")

    def link_at(self, event):
        index = self.text.index(f"@{event.x},{event.y}")
        box = self.text.bbox(index)
        if box is None:
            return ""
        x, y, width, height = box
        if not (x <= event.x < x + width and y <= event.y < y + height):
            return ""
        for tag in self.text.tag_names(index):
            style = self.styles.get(tag)
            if style and style.link:
                return style.link
        return ""

    def hover_link(self, event):
        cursor = "hand2" if self.link_at(event) else self.text_cursor
        if self.text.cget("cursor") != cursor:
            self.text.configure(cursor=cursor)

    def remember_link_press(self, event):
        self.pressed_link = None
        if not event.send_event and (url := self.link_at(event)):
            self.pressed_link = url, event.x, event.y

    def open_clicked_link(self, event):
        pressed, self.pressed_link = self.pressed_link, None
        if not pressed or self.text.tag_ranges("sel"):
            return
        url, x, y = pressed
        if max(abs(event.x - x), abs(event.y - y)) <= 4 and self.link_at(event) == url:
            webbrowser.open_new_tab(url)

    def load(self, source):
        self.original = str(source or "")
        state = str(self.text.cget("state"))
        self.text.configure(state="normal")
        for preview in self.previews:
            preview.destroy()
        self.previews.clear()
        self.text.delete("1.0", "end")
        runs = DescriptionParser(self.original).runs
        used = set()
        for value, style in runs:
            if self.read_only and style.image:
                attrs = dict(style.image)
                url = description_image(attrs)
                if url:
                    used.add(url)
                    self.insert_preview(url, attrs.get("alt") or "正文插图")
                else:
                    self.text.insert("end", "〔这张插图暂时无法预览〕", (self.tag(style),))
            else:
                self.text.insert("end", value, (self.tag(style),))
        if self.read_only:
            photos = tuple(dict.fromkeys(url for entry in self.gallery if (url := image_url(entry)) and url not in used))
            if photos:
                self.text.insert("end", "\n\n作品展示图\n", (self.tag(replace(DEFAULT, bold=True)),))
                for url in photos:
                    self.insert_preview(url, "作品展示图")
        self.original_runs = runs if self.read_only else self.runs()
        self.text.edit_reset()
        self.set_count(self.original_runs)
        self.text.edit_modified(False)
        self.text.configure(state=state)

    def insert_preview(self, url, caption):
        preview = ImagePreview(self.text, width=880, height=700, bg=FIELD, color=MUTED,
                               fallback=caption, fit_height=True)
        preview.configure(width=max(1, min(880, self.text.winfo_width() - 30)), height=42)
        preview.placeholder_height = 42
        preview.bind("<MouseWheel>", self.scroll_picture)
        self.previews.append(preview)
        self.text.window_create("end-1c", window=preview, padx=1, pady=4)
        self.text.insert("end", "\n")
        preview.show(url)

    def resize_previews(self, event):
        width = max(1, min(880, event.width - 30))
        for preview in self.previews:
            if int(preview.cget("width")) != width:
                preview.configure(width=width)

    def scroll_picture(self, event):
        if event.delta:
            self.text.yview_scroll(-3 if event.delta > 0 else 3, "units")
        return "break"

    def update_count(self, event=None):
        if event is not None and not self.text.edit_modified():
            return
        if not self.count.winfo_ismapped() and self.text.cget("state") == "disabled":
            return
        self.set_count(self.runs())
        self.text.edit_modified(False)

    def set_count(self, runs):
        self.count.configure(text=f"{sum(len(text) for text, style in runs if not style.image)} 字")

    def tag(self, style):
        if style in self.tags:
            return self.tags[style]
        name = f"run_{len(self.tags)}"
        font_key = style.size, style.bold, style.italic
        if font_key not in self.fonts:
            self.fonts[font_key] = font.Font(root=self, family="Microsoft YaHei UI", size=style.size,
                                            weight="bold" if style.bold else "normal",
                                            slant="italic" if style.italic else "roman")
        colors = {}
        for key in ("foreground", "background"):
            value = getattr(style, key)
            if value:
                try:
                    self.winfo_rgb(value)
                except widgets.UiError:
                    continue
                colors[key] = value
        if style.link or style.image:
            colors.setdefault("foreground", "#8edacf")
        self.text.tag_configure(name, font=self.fonts[font_key], underline=style.underline or bool(style.link),
                                overstrike=style.strike, justify=style.align, **colors)
        self.text.tag_raise("sel")
        self.tags[style], self.styles[name] = name, style
        return name

    def segments(self, first, last):
        style = DEFAULT
        for name in self.text.tag_names(first):
            if name in self.styles:
                style = self.styles[name]
        for kind, value, index in self.text.dump(first, last, text=True, tag=True):
            if kind == "tagon" and value in self.styles:
                style = self.styles[value]
            elif kind == "tagoff" and value in self.styles and self.styles[value] == style:
                style = DEFAULT
            elif kind == "text":
                yield value, style, index

    def runs(self):
        result = []
        for value, style, _ in self.segments("1.0", "end-1c"):
            if result and result[-1][1] == style:
                result[-1] = result[-1][0] + value, style
            else:
                result.append((value, style))
        return result

    def value(self):
        if self.read_only:
            return self.original
        runs = self.runs()
        if runs == self.original_runs:
            return self.original
        return render_runs(runs) if runs else ""

    def toggle(self, key):
        start = self.text.index("sel.first") if self.text.tag_ranges("sel") else self.text.index("insert")
        current = next((self.styles[tag] for tag in self.text.tag_names(start) if tag in self.styles), DEFAULT)
        return self.format(**{key: not getattr(current, key)})

    def format(self, whole_line=False, **changes):
        if str(self.text.cget("state")) == "disabled":
            return "break"
        selection = self.text.tag_ranges("sel")
        first, last = selection or (self.text.index("insert"), self.text.index("insert"))
        if whole_line or not selection:
            first, last = f"{first} linestart", f"{last} lineend"
        for value, style, index in list(self.segments(first, last)):
            end = f"{index}+{len(value.encode('utf-16-le')) // 2}c"
            if not style.image:
                for name in self.text.tag_names(index):
                    if name in self.styles:
                        self.text.tag_remove(name, index, end)
                self.text.tag_add(self.tag(replace(style, **changes)), index, end)
        self.text.focus_set()
        return "break"

    def choose_color(self, key):
        _, color = colorchooser.askcolor(parent=self.winfo_toplevel())
        if color:
            self.format(**{key: color})

    def choose_link(self):
        value = simpledialog.askstring("设置链接", "输入网页地址，留空移除链接。", parent=self.winfo_toplevel())
        if value is not None and (not value.strip() or web_url(value.strip())):
            self.format(link=value.strip())

    def preview(self):
        from creator_platform.channels import read_panel
        dialog, panel = read_panel(self, "作品介绍预览", size=(780, 520))
        RichDescription(panel, self.value(), read_only=True).pack(fill="both", expand=True)
        button(panel, "关闭", dialog.dismiss).pack(anchor="e", pady=(8, 0))
        dialog.show()
