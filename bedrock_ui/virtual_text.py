"按可见行装载内容的连续文本编辑控件。"
from array import array
from dataclasses import dataclass
from itertools import chain
import re
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import font, themed

from .syntax_text import SyntaxText


@dataclass(frozen=True)
class LineSpan:
    rows: tuple | None
    first: int
    last: int


@dataclass(frozen=True)
class TextBuffer:
    source: str
    starts: array
    spans: tuple
    size: int

    @classmethod
    def open(cls, source):
        starts = array("Q", [0])
        starts.extend(match.end() for match in re.finditer("\n", source))
        count = len(starts)
        return cls(source, starts, (LineSpan(None, 0, count),), count)

    def ranges(self, first, last):
        if first >= last:
            return
        offset = 0
        for span in self.spans:
            end = offset + span.last - span.first
            if end > first and offset < last:
                yield LineSpan(span.rows, span.first + max(0, first - offset),
                               span.first + min(end - offset, last - offset))
            if end >= last:
                break
            offset = end

    def span_text(self, span):
        if span.rows is not None:
            return "\n".join(span.rows[span.first:span.last])
        start = self.starts[span.first]
        end = self.starts[span.last] - 1 if span.last < len(self.starts) else len(self.source)
        return self.source[start:end]

    def text(self, first=0, last=None):
        last = self.size if last is None else last
        return "\n".join(map(self.span_text, self.ranges(first, last))) if first < last else ""

    def replace(self, first, last, rows):
        inserted = (LineSpan(rows, 0, len(rows)),) if rows else ()
        spans = tuple(chain(self.ranges(0, first) if first else (), inserted,
                            self.ranges(last, self.size) if last < self.size else ()))
        return TextBuffer(self.source, self.starts, spans, self.size + len(rows) - last + first)

    def lines(self, first, last, backwards):
        spans = tuple(self.ranges(first, last))
        for span in reversed(spans) if backwards else spans:
            order = (range(span.last - 1, span.first - 1, -1) if backwards else range(span.first, span.last))
            for index in order:
                if span.rows is None:
                    end = self.starts[index + 1] - 1 if index + 1 < len(self.starts) else len(self.source)
                    yield self.source[self.starts[index]:end]
                else:
                    yield span.rows[index]

    def find(self, query, row, column, backwards=False):
        pattern = re.compile(re.escape(query), re.IGNORECASE)
        ranges = ((0, row + 1), (row, self.size)) if backwards else ((row, self.size), (0, row + 1))
        for part, (first, last) in enumerate(ranges):
            indices = range(last - 1, first - 1, -1) if backwards else range(first, last)
            for number, text in zip(indices, self.lines(first, last, backwards)):
                matches = pattern.finditer(text)
                if number == row:
                    # The second pass only checks the part of the starting line skipped by the first.
                    if backwards == bool(part):
                        matches = (item for item in matches if item.start() >= column)
                    else:
                        matches = (item for item in matches if item.start() < column)
                match = None
                for item in matches:
                    match = item
                    if not backwards:
                        break
                if match:
                    return number, text, match.start(), match.end()
        return None


class VirtualText(widgets.Frame):
    "只将当前视口和邻近缓冲行加载到 Qt 文本编辑器。"
    BUFFER_ROWS = 40

    def __init__(self, parent, *, copy_all, on_scroll, **options):
        super().__init__(parent, bg=options.get("bg"))
        self.copy_all, self.on_scroll = copy_all, on_scroll
        self.buffer = None
        self.first = self.last = self.top = 0
        self.materialized = ""
        self.locked = True
        self.updating = self.all_selected = False
        self.recenter_job = None
        self.history, self.future = [], []
        self.editor = SyntaxText(self, wrap="none", undo=True, **options)
        self.line_height = font.Font(font=self.editor.cget("font")).metrics("linespace")
        self.vertical = themed.Scrollbar(self, command=self.scroll)
        horizontal = themed.Scrollbar(self, orient="horizontal", command=self.editor.xview)
        self.editor.configure(yscrollcommand=self.scroll_update, xscrollcommand=horizontal.set, state="disabled")
        self.vertical.pack(side="right", fill="y")
        horizontal.pack(side="bottom", fill="x")
        self.editor.pack(side="left", fill="both", expand=True)
        self.editor.tag_configure("find_match", background="#916b28")
        self.editor.tag_raise("sel")
        self.editor.bind("<MouseWheel>", self.wheel)
        self.editor.bind("<Control-Home>", lambda _e: self.go_edge(False))
        self.editor.bind("<Control-End>", lambda _e: self.go_edge(True))
        self.editor.bind("<Control-a>", self.select_all)
        self.editor.bind("<Control-z>", lambda _e: self.undo())
        self.editor.bind("<Control-y>", lambda _e: self.undo(redo=True))
        self.editor.bind("<<Copy>>", self.copy_selection)
        self.editor.bind("<<Cut>>", self.cut_selection)
        self.editor.bind("<<Paste>>", self.paste_selection)
        self.editor.bind("<KeyPress>", self.replace_selection, add="+")
        self.editor.bind("<ButtonPress-1>", self.release_selection, add="+")
        self.editor.bind("<Configure>", lambda _e: self.schedule_recenter(), add="+")
        self.bind("<Destroy>", self.stop, add="+")

    def open(self, buffer):
        self.buffer = buffer
        self.set_locked(False)
        self.show(0, force=True)

    def set_locked(self, locked):
        self.locked = locked
        self.editor.configure(state="disabled" if locked else "normal")

    def visible_count(self):
        height = self.editor.winfo_height()
        return max(1, (height - 14) // self.line_height) if height > 1 else int(self.editor.cget("height"))

    def sync(self):
        text = self.editor.get("1.0", "end-1c")
        if text != self.materialized:
            previous, current = self.materialized.split("\n"), text.split("\n")
            start = 0
            stop, old_stop = len(current), len(previous)
            while start < min(stop, old_stop) and current[start] == previous[start]:
                start += 1
            while stop > start and old_stop > start and current[stop - 1] == previous[old_stop - 1]:
                stop -= 1
                old_stop -= 1
            self.history.append(self.buffer)
            del self.history[:-100]
            self.future.clear()
            self.buffer = self.buffer.replace(self.first + start, self.first + old_stop, tuple(current[start:stop]))
            self.last = self.first + len(current)
            self.materialized = text
        return self.buffer

    def position(self, mark="insert"):
        row, column = map(int, self.editor.index(mark).split("."))
        return self.first + row - 1, column

    def show(self, top, *, force=False, caret=None):
        if self.buffer is None:
            return
        visible = self.visible_count()
        if not force:
            self.sync()
        total = self.buffer.size
        top = max(0, min(top, total - visible))
        gap = self.BUFFER_ROWS
        if (force or top < self.first or min(total, top + visible) > self.last
                or (self.first > 0 and top - self.first < gap // 3)
                or (self.last < total and self.last - top - visible < gap // 3)):
            position = caret or self.position()
            first = max(0, top - gap)
            last = min(total, top + visible + gap)
            self.updating = True
            try:
                self.editor.configure(state="normal", undo=False)
                self.editor.delete("1.0", "end")
                self.materialized = self.buffer.text(first, last)
                self.editor.insert("1.0", self.materialized)
                self.first, self.last = first, last
                row, col = position
                self.editor.mark_set("insert", f"{row - first + 1}.{col}" if first <= row < last else f"{top - first + 1}.0")
                if self.all_selected:
                    self.editor.tag_add("sel", "1.0", "end-1c")
                self.editor.configure(undo=True)
                self.editor.edit_reset()
                self.editor._cancel()
                self.editor.highlight_source()
                self.set_locked(self.locked)
            finally:
                self.updating = False
        self.top = top
        self.editor.yview(f"{top - self.first + 1}.0")
        self.update_bar()

    def center(self, row, column):
        self.show(row - self.visible_count() // 3, caret=(row, column))
        self.editor.mark_set("insert", f"{row - self.first + 1}.{column}")
        self.editor.see("insert")

    def update_bar(self):
        total = self.buffer.size + self.local_rows() - (self.last - self.first)
        total = max(1, total)
        self.vertical.set(min(self.top, total) / total, min(self.top + self.visible_count(), total) / total)
        self.on_scroll(self.top + 1, total)

    def local_rows(self):
        return int(self.editor.index("end-1c").split(".")[0])

    def scroll_update(self, *_):
        if self.updating or self.buffer is None or not self.editor.winfo_viewable():
            return
        self.top = self.first + int(self.editor.index("@0,0").split(".")[0]) - 1
        self.update_bar()
        visible, gap = self.visible_count(), self.BUFFER_ROWS // 3
        if ((self.first > 0 and self.top - self.first < gap) or
                (self.last < self.buffer.size and self.last - self.top - visible < gap)):
            self.schedule_recenter()

    def schedule_recenter(self):
        if self.recenter_job is None and self.buffer is not None:
            self.recenter_job = self.after_idle(self.recenter)

    def recenter(self):
        self.recenter_job = None
        self.show(self.top)

    def scroll(self, action, amount, units=None):
        if self.buffer is None:
            return
        if action == "moveto":
            self.show(round(float(amount) * self.sync().size))
        else:
            step = self.visible_count() if units == "pages" else 1
            self.show(self.top + int(amount) * step)

    def wheel(self, event):
        if event.delta and self.buffer is not None:
            self.scroll("scroll", -3 if event.delta > 0 else 3)
        return "break"

    def go_edge(self, end):
        if self.buffer is not None:
            row = self.sync().size - 1 if end else 0
            self.center(row, "end" if end else 0)
        return "break"

    def select_all(self, _event=None):
        if self.buffer is not None:
            self.all_selected = True
            self.editor.tag_add("sel", "1.0", "end-1c")
        return "break"

    def release_selection(self, _event=None):
        self.all_selected = False

    def copy_selection(self, _event=None):
        if self.all_selected and not self.locked:
            self.copy_all()
            return "break"

    def cut_selection(self, _event=None):
        if self.all_selected and not self.locked:
            self.copy_all(cut=True)
            return "break"

    def paste_selection(self, _event=None):
        if self.all_selected and not self.locked:
            try:
                text = self.clipboard_get()
            except widgets.UiError:
                return "break"
            self.replace_all(text)
            return "break"

    def replace_selection(self, event):
        if self.all_selected and not self.locked:
            special = {"Return": "\n", "Tab": "\t", "BackSpace": "", "Delete": ""}
            if event.keysym in special or (event.char and event.char.isprintable()):
                self.replace_all(special.get(event.keysym, event.char))
                return "break"

    def replace_all(self, source):
        self.history.append(self.sync())
        self.future.clear()
        self.buffer = TextBuffer.open(source) if not source else self.buffer.replace(
            0, self.buffer.size, tuple(source.split("\n")))
        self.all_selected = False
        self.show(0, force=True, caret=(0, len(source.split("\n", 1)[0])))

    def undo(self, *, redo=False):
        if self.locked or self.buffer is None:
            return "break"
        document = self.editor.document()
        available = document.isRedoAvailable() if redo else document.isUndoAvailable()
        if available:
            if redo:
                self.editor.edit_redo()
            else:
                self.editor.edit_undo()
            return "break"
        self.sync()
        past, other = (self.future, self.history) if redo else (self.history, self.future)
        if past:
            other.append(self.buffer)
            self.buffer = past.pop()
            self.all_selected = False
            self.show(self.top, force=True)
        return "break"

    def stop(self, event):
        if event.widget is self and self.recenter_job is not None:
            self.after_cancel(self.recenter_job)
            self.recenter_job = None
