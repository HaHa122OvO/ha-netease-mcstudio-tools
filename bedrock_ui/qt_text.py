"""支持虚拟滚动、语法高亮和富文本的 Qt 文本编辑器。"""

import operator
import re
from collections import defaultdict

from bedrock_ui.qt_core import C, G, W, Qt, Widget, alignment, qfont
from bedrock_ui.qt_views import ScrollArea


def text_units(value):
    """Qt 光标用 UTF-16 单元计数。"""
    return len(value.encode("utf-16-le")) // 2


class TextHighlighter(G.QSyntaxHighlighter):
    """把已解析的标记交给 Qt 文字布局绘制。"""

    def __init__(self, document):
        super().__init__(document)
        self.spans = {}

    def highlightBlock(self, _text):
        for start, length, style in self.spans.get(self.currentBlock().blockNumber(), ()):
            self.setFormat(start, length, style)


class TextApi(Widget, ScrollArea):
    """为 Qt 的普通文本和富文本控件提供相同的编辑接口。"""

    control_kind = "Text"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.tag_styles = {}
        self.ranges = {}
        self.marks = {}
        self.embedded = []
        self.highlight_pending = False
        self.highlighter = TextHighlighter(self.document())
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.initialize(parent, options)
        self.initialize_scroll()
        self.document().contentsChange.connect(self.track_ranges)
        self.document().modificationChanged.connect(lambda _: self.event_generate("<<Modified>>"))
        self.verticalScrollBar().valueChanged.connect(self.place_embedded)
        self.horizontalScrollBar().valueChanged.connect(self.place_embedded)

    def configure(self, cnf=None, **options):
        if isinstance(cnf, str):
            return self.cget(cnf)
        super().configure(cnf, **options)
        opts = (cnf or {}) | options
        self.setEnabled(True)
        if "state" in opts:
            self.setReadOnly(opts["state"] in ("disabled", "readonly"))
        if "undo" in opts:
            self.setUndoRedoEnabled(bool(opts["undo"]))
        if "wrap" in opts:
            self.setLineWrapMode(self.LineWrapMode.NoWrap if opts["wrap"] == "none" else self.LineWrapMode.WidgetWidth)
            self.setWordWrapMode(G.QTextOption.WrapAnywhere if opts["wrap"] == "char" else G.QTextOption.WrapAtWordBoundaryOrAnywhere)
        if "padx" in opts or "pady" in opts:
            self.document().setDocumentMargin(max(int(self.cget("padx") or 0), int(self.cget("pady") or 0)))
        palette = self.palette()
        for role, keys in ((G.QPalette.Base, ("bg", "background")), (G.QPalette.Text, ("fg", "foreground")),
                           (G.QPalette.Highlight, ("selectbackground",)), (G.QPalette.HighlightedText, ("selectforeground",))):
            for key in keys:
                if key in opts and G.QColor(opts[key]).isValid():
                    palette.setColor(role, G.QColor(opts[key]))
                    break
        self.setPalette(palette)

    def sizeHint(self):
        metrics = self.fontMetrics()
        return C.QSize(metrics.horizontalAdvance("0") * int(self.cget("width") or 40) + 12,
                       metrics.lineSpacing() * int(self.cget("height") or 12) + 12)

    def end(self):
        return self.document().characterCount() - 1

    def position(self, index):
        """把坐标、标记和行列位置转换为文档偏移。"""
        value = str(index).strip()
        if match := re.fullmatch(r"(.+?)\s*([+-])\s*(\d+)\s*(?:c|chars?|characters?)", value):
            base, sign, count = match.groups()
            return max(0, min(self.end() + 1, self.position(base) + int(count) * (1 if sign == "+" else -1)))
        if match := re.fullmatch(r"(.+?)\s+(linestart|lineend)", value):
            block = self.document().findBlock(min(self.end(), self.position(match[1])))
            return block.position() + (block.length() - 1 if match[2] == "lineend" else 0)
        if value.startswith("@"):
            x, y = map(int, value[1:].split(","))
            return self.cursorForPosition(C.QPoint(x, y)).position()
        if value == "end":
            return self.end() + 1
        if value == "insert":
            return self.textCursor().position()
        if value in ("sel.first", "sel.last"):
            cursor = self.textCursor()
            return cursor.selectionStart() if value.endswith("first") else cursor.selectionEnd()
        if value in self.marks:
            return self.marks[value].position()
        if match := re.fullmatch(r"(\d+)\.(\d+|end)", value):
            block = self.document().findBlockByNumber(max(0, int(match[1]) - 1))
            if not block.isValid():
                return self.end()
            length = block.length() - 1
            return block.position() + (length if match[2] == "end" else min(length, int(match[2])))
        raise ValueError(f"无法识别文本位置 {value!r}")

    def location(self, position):
        if position > self.end():
            return f"{self.document().blockCount() + 1}.0"
        block = self.document().findBlock(position)
        return f"{block.blockNumber() + 1}.{position - block.position()}"

    def index(self, index):
        return self.location(self.position(index))

    def cursor_at(self, start, stop=None):
        cursor = G.QTextCursor(self.document())
        cursor.setPosition(min(self.end(), start))
        if stop is not None:
            cursor.setPosition(min(self.end(), stop), G.QTextCursor.KeepAnchor)
        return cursor

    def get(self, start, stop=None):
        first = self.position(start)
        last = self.position(stop) if stop is not None else first + 1
        if first >= last:
            return ""
        text = self.cursor_at(first, last).selectedText().replace("\u2029", "\n").replace("\u2028", "\n")
        return text + ("\n" if last > self.end() and first <= self.end() else "")

    def _format(self, tag):
        options = self.tag_styles[tag]
        style = G.QTextCharFormat()
        for key, setter in (("foreground", style.setForeground), ("background", style.setBackground)):
            if options.get(key):
                setter(G.QColor(options[key]))
        if font := options.get("font"):
            style.setFont(font.value if hasattr(font, "value") else qfont(font))
        if "underline" in options:
            style.setFontUnderline(options["underline"])
        if "overstrike" in options:
            style.setFontStrikeOut(options["overstrike"])
        return style

    def insert(self, index, value, tags=()):
        pos = min(self.end(), self.position(index))
        cursor = self.cursor_at(pos)
        value = str(value)
        cursor.insertText(value, G.QTextCharFormat())
        if isinstance(tags, str):
            tags = (tags,)
        for tag in tags:
            self.add_range(tag, pos, pos + text_units(value))

    def delete(self, start, stop=None):
        begin = self.position(start)
        end = self.position(stop) if stop is not None else begin + 1
        if end > begin:
            self.cursor_at(begin, end).removeSelectedText()

    def replace(self, start, stop, value):
        """在一个撤销步骤中替换选定范围。"""
        cursor = self.cursor_at(self.position(start), self.position(stop))
        cursor.beginEditBlock()
        try:
            cursor.insertText(str(value), G.QTextCharFormat())
        finally:
            cursor.endEditBlock()

    def bbox(self, index):
        """返回视口中实际可见的字符矩形。"""
        cursor = self.cursor_at(self.position(index))
        rect = self.cursorRect(cursor)
        if not rect.intersects(self.viewport().rect()):
            return None
        cursor.movePosition(G.QTextCursor.NextCharacter)
        following = self.cursorRect(cursor)
        width = following.x() - rect.x() if following.y() == rect.y() else 0
        return rect.x(), rect.y(), max(rect.width(), width), rect.height()

    def mark_set(self, name, index):
        cursor = self.cursor_at(self.position(index))
        if name == "insert":
            self.setTextCursor(cursor)
        else:
            self.marks[name] = cursor

    def compare(self, first, op, second):
        compare = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
                   "==": operator.eq, "!=": operator.ne}
        return compare[op](self.position(first), self.position(second))

    def search(self, pattern, index, stopindex=None, nocase=False, backwards=False, regexp=False, **options):
        flags = G.QTextDocument.FindFlag(0)
        if not nocase:
            flags |= G.QTextDocument.FindCaseSensitively
        if backwards:
            flags |= G.QTextDocument.FindBackward
        needle = C.QRegularExpression(pattern) if regexp else pattern
        cursor = self.document().find(needle, min(self.end(), self.position(index)), flags)
        if cursor.isNull():
            return ""
        if stopindex is not None and not self.compare(self.location(cursor.selectionStart()), ">" if backwards else "<", stopindex):
            return ""
        if count := options.get("count"):
            count.set(cursor.selectionEnd() - cursor.selectionStart())
        return self.location(cursor.selectionStart())

    def yview(self, *args):
        if len(args) == 1 and "." in str(args[0]):
            cursor = self.cursor_at(self.position(args[0]))
            rect = self.cursorRect(cursor)
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + rect.top() - round(self.document().documentMargin()))
        else:
            return super().yview(*args)

    def see(self, index):
        rect = self.cursorRect(self.cursor_at(self.position(index)))
        if rect.top() < 0 or rect.bottom() > self.viewport().height():
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() + rect.top() - self.viewport().height() // 3)
        if rect.left() < 0 or rect.right() > self.viewport().width():
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + rect.left() - self.viewport().width() // 3)

    def edit_reset(self):
        self.document().clearUndoRedoStacks()

    def edit_modified(self, value=None):
        if value is not None:
            self.document().setModified(bool(value))
        return self.document().isModified()

    def edit_separator(self):
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.endEditBlock()

    def edit_undo(self):
        self.undo()

    def edit_redo(self):
        self.redo()

    def tag_configure(self, tag, **options):
        self.tag_styles.setdefault(tag, {}).update(options)

    def tag_raise(self, tag):
        if tag in self.ranges:
            self.ranges[tag] = self.ranges.pop(tag)

    def add_range(self, tag, start, end):
        if end <= start:
            return
        self.ranges.setdefault(tag, []).append((start, end))
        self.schedule_highlight()

    def tag_add(self, tag, first, last, *indices):
        start, end = self.position(first), self.position(last)
        if tag == "sel":
            self.setTextCursor(self.cursor_at(start, end))
        else:
            self.add_range(tag, start, end)
            for a, b in zip(indices[::2], indices[1::2]):
                self.add_range(tag, self.position(a), self.position(b))

    def tag_remove(self, tag, first, last):
        if tag == "sel":
            cursor = self.textCursor()
            cursor.clearSelection()
            self.setTextCursor(cursor)
            return
        start, end = self.position(first), self.position(last)
        if tag in self.ranges:
            kept = []
            for a, b in self.ranges[tag]:
                if a < start:
                    kept.append((a, min(b, start)))
                if end < b:
                    kept.append((max(a, end), b))
            self.ranges[tag] = kept
            self.schedule_highlight()

    def tag_ranges(self, tag):
        if tag == "sel":
            cursor = self.textCursor()
            ranges = [(cursor.selectionStart(), cursor.selectionEnd())] if cursor.hasSelection() else []
        else:
            ranges = self.ranges.get(tag, ())
        return tuple(self.location(point) for span in ranges for point in span)

    def tag_names(self, index=None):
        if index is None:
            return tuple(self.tag_styles)
        pos = self.position(index)
        return tuple(tag for tag, spans in self.ranges.items() if any(a <= pos < b for a, b in spans))

    def dump(self, first, last, **options):
        start, end = self.position(first), min(self.end(), self.position(last))
        events = []
        for name, spans in self.ranges.items():
            for a, b in spans:
                if start < a < end:
                    events.append((a, "tagon", name))
                if start < b < end:
                    events.append((b, "tagoff", name))
        pos = start
        for index, kind, name in sorted(events):
            if index > pos:
                yield "text", self.get(self.location(pos), self.location(index)), self.location(pos)
            yield kind, name, self.location(index)
            pos = index
        if pos < end:
            yield "text", self.get(self.location(pos), self.location(end)), self.location(pos)

    def track_ranges(self, point, removed, added, *, repaint=True):
        if not self.ranges or not (removed or added):
            return
        end = point + removed
        delta = added - removed
        for name, spans in self.ranges.items():
            adjusted = []
            for a, b in spans:
                if b <= point:
                    adjusted.append((a, b))
                elif a >= end:
                    adjusted.append((a + delta, b + delta))
                elif a < point or b > end:
                    adjusted.append((min(a, point), b + delta if b > end else point + added))
            self.ranges[name] = adjusted
        if repaint:
            self.schedule_highlight()

    def schedule_highlight(self):
        if not self.highlight_pending:
            self.highlight_pending = True
            self.after_idle(self.paint_highlights)

    def paint_highlights(self):
        self.highlight_pending = False
        by_line = defaultdict(list)
        for tag, spans in self.ranges.items():
            if tag not in self.tag_styles:
                continue
            char_format = self._format(tag)
            for start, end in spans:
                block = self.document().findBlock(start)
                while block.isValid() and block.position() < end:
                    left = max(start, block.position())
                    right = min(end, block.position() + block.length() - 1)
                    if right > left:
                        by_line[block.blockNumber()].append((left - block.position(), right - left, char_format))
                    block = block.next()
        previous = self.highlighter.spans
        self.highlighter.spans = by_line
        for line in previous.keys() | by_line.keys():
            block = self.document().findBlockByNumber(line)
            if block.isValid():
                self.highlighter.rehighlightBlock(block)

    def window_create(self, index, window, **options):
        pos = self.cursor_at(self.position(index))
        image_format = G.QTextImageFormat()
        url = C.QUrl(f"inline:{id(window)}")
        transparent = G.QImage(1, 1, G.QImage.Format_ARGB32)
        transparent.fill(Qt.transparent)
        self.document().addResource(G.QTextDocument.ImageResource, url, transparent)
        image_format.setName(url.toString())
        image_format.setWidth(window.winfo_reqwidth())
        image_format.setHeight(window.winfo_reqheight() + 2 * options.get("pady", 0))
        pos.insertImage(image_format)
        mark = self.cursor_at(pos.position() - 1)
        window.setParent(self.viewport())
        self.embedded.append((mark, window, options))
        window.bind("<Destroy>", lambda _: self.remove_embedded(window), add="+")
        window.bind("<Configure>", lambda _: self.after_idle(self.place_embedded), add="+")
        self.place_embedded()

    def remove_embedded(self, window):
        self.embedded = [item for item in self.embedded if item[1] is not window]

    def place_embedded(self, *_):
        for mark, window, options in self.embedded:
            pad_x, pad_y = options.get("padx", 0), options.get("pady", 0)
            rect = self.cursorRect(mark)
            width, height = window.winfo_reqwidth(), window.winfo_reqheight()
            fmt = mark.charFormat().toImageFormat()
            if fmt.isValid() and (fmt.height() != height + 2 * pad_y or fmt.width() != width):
                cursor = G.QTextCursor(mark)
                cursor.movePosition(G.QTextCursor.NextCharacter, G.QTextCursor.KeepAnchor)
                fmt.setWidth(width)
                fmt.setHeight(height + 2 * pad_y)
                cursor.setCharFormat(fmt)
            window.setGeometry(rect.left() + pad_x, rect.top() + pad_y, width, height)
            window.setVisible(self.viewport().rect().intersects(window.geometry()))


class Text(TextApi, W.QTextEdit):
    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.setAcceptRichText(False)


class PlainText(TextApi, W.QPlainTextEdit):
    """适合内容不断追加、无需富文本排版的文本视图。"""

