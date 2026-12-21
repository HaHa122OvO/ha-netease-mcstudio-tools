"""菜单的 Qt 窗口、布局、输入事件和状态变量。"""
from itertools import count
import re
from types import SimpleNamespace

from PySide6 import QtCore as C, QtGui as G, QtWidgets as W
from shiboken6 import isValid

Qt = C.Qt
_ids = count(1)
_bindings = {}
_grab = None
_root_widget = None
click_sound = None


def application():
    app = W.QApplication.instance()
    if app is None:
        app = W.QApplication([])
        app.setStyle("Fusion")
        app.setQuitOnLastWindowClosed(False)
    return app


def root_widget():
    return _root_widget if _root_widget is not None and _root_widget.winfo_exists() else None


def pair(value):
    return tuple(value) if isinstance(value, (list, tuple)) else (int(value or 0),) * 2


def qfont(value):
    if isinstance(value, G.QFont):
        return value
    if not isinstance(value, (tuple, list)):
        return G.QFont(str(value))
    family, *spec = value
    result = G.QFont(str(family))
    if spec and isinstance(spec[0], (int, float)):
        size = spec.pop(0)
        if size < 0:
            result.setPixelSize(round(-size))
        elif size:
            result.setPointSizeF(size)
    modifiers = " ".join(map(str, spec)).split()
    result.setBold("bold" in modifiers)
    result.setItalic("italic" in modifiers)
    result.setUnderline("underline" in modifiers)
    return result


def alignment(anchor):
    return ((Qt.AlignLeft if "w" in anchor else Qt.AlignRight if "e" in anchor and anchor != "center" else Qt.AlignHCenter)
            | (Qt.AlignTop if "n" in anchor and anchor != "center" else Qt.AlignBottom if "s" in anchor else Qt.AlignVCenter))


class Font:
    def __init__(self, root=None, font=None, **options):
        self.value = qfont(font or (options.get("family", "Microsoft YaHei UI"), options.get("size", 10),
                                    options.get("weight", "")))

    def metrics(self, key=None):
        m = G.QFontMetrics(self.value)
        values = {"linespace": m.lineSpacing(), "ascent": m.ascent(), "descent": m.descent(), "fixed": int(self.value.fixedPitch())}
        return values[key] if key else values

    def measure(self, text):
        return G.QFontMetrics(self.value).horizontalAdvance(str(text))

    def actual(self, key=None):
        values = {"family": self.value.family(), "size": self.value.pointSize(), "weight": "bold" if self.value.bold() else "normal"}
        return values[key] if key else values

    def configure(self, **options):
        values = self.actual()
        values.update(options)
        self.value = qfont((values["family"], values["size"], values["weight"]))


class Variable:
    convert = str
    default = ""

    def __init__(self, master=None, value=None):
        self.value = self.default if value is None else self.convert(value)
        self.listeners = {}
        self.active = False

    def get(self):
        return self.value

    def set(self, value):
        self.value = self.convert(value)
        if self.active:
            return
        self.active = True
        try:
            for callback in tuple(self.listeners.values()):
                callback("", "", "write")
        finally:
            self.active = False

    def trace_add(self, mode, callback):
        key = str(next(_ids))
        self.listeners[key] = callback
        return key

    def trace_remove(self, mode, identifier):
        self.listeners.pop(identifier, None)


class BooleanVar(Variable):
    convert = staticmethod(lambda value: value not in (False, 0, "", "0", "false", "False"))
    default = False


class DoubleVar(Variable):
    convert = float
    default = 0.0


class IntVar(Variable):
    convert = int
    default = 0


class FlowLayout(W.QLayout):
    """按停靠顺序分配空间，或按权重布局网格。"""

    def __init__(self, parent, kind):
        super().__init__(parent)
        self.kind = kind
        self.entries = []
        self.rows, self.columns = {}, {}
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self.entries.append((item, {}))

    def itemAt(self, index):
        return self.entries[index][0] if 0 <= index < len(self.entries) else None

    def takeAt(self, index):
        return self.entries.pop(index)[0] if 0 <= index < len(self.entries) else None

    def count(self):
        return len(self.entries)

    def put(self, widget, options):
        before = options.pop("before", None)
        after = options.pop("after", None)
        for item, settings in self.entries:
            if item.widget() is widget:
                settings.update(options)
                self.invalidate()
                return
        self.addChildWidget(widget)
        entry = W.QWidgetItem(widget), options
        index = next((index + (1 if after else 0) for index, (item, _) in enumerate(self.entries)
                      if item.widget() is (before or after)), len(self.entries))
        self.entries.insert(index, entry)
        self.invalidate()

    def discard(self, widget):
        self.entries[:] = [(item, opts) for item, opts in self.entries if item.widget() is not widget]
        self.invalidate()

    def cell_data(self):
        for item, opts in self.entries:
            widget = item.widget()
            if not isValid(widget) or getattr(widget, "_removed", False):
                continue
            size = widget.requested_size()
            padx, pady = pair(opts.get("padx", 0)), pair(opts.get("pady", 0))
            w, h = size.width() + sum(padx), size.height() + sum(pady)
            yield widget, opts, (w, h), padx, pady

    def grid_tracks(self, cells):
        cols, rows = {}, {}
        for _, opts, (w, h), _, _ in cells:
            for values, name, size in ((cols, "column", w), (rows, "row", h)):
                start = int(opts.get(name, 0))
                span = int(opts.get(name + "span", 1))
                for index in range(start, start + span):
                    values[index] = max(values.get(index, 0), (size + span - 1) // span)
        for tracks, specs in ((cols, self.columns), (rows, self.rows)):
            groups = {}
            for index, spec in specs.items():
                tracks[index] = max(tracks.get(index, 0), int(spec.get("minsize", 0)))
                if group := spec.get("uniform"):
                    groups.setdefault(group, []).append(index)
            for members in groups.values():
                extent = max(tracks[index] for index in members)
                for index in members:
                    tracks[index] = extent
        return cols, rows

    def sizeHint(self):
        cells = tuple(self.cell_data())
        if self.kind == "grid":
            cols, rows = self.grid_tracks(cells)
            w, h = sum(cols.values()), sum(rows.values())
        else:
            w = h = 0
            for _, opts, (size_w, size_h), _, _ in reversed(cells):
                if opts.get("side") in ("left", "right"):
                    w, h = w + size_w, max(h, size_h)
                else:
                    w, h = max(w, size_w), h + size_h
        m = self.contentsMargins()
        return C.QSize(w + m.left() + m.right(), h + m.top() + m.bottom())

    def minimumSize(self):
        return C.QSize(0, 0)

    @staticmethod
    def position(widget, rect, padx, pady, xfill, yfill, anchor):
        rect = rect.adjusted(padx[0], pady[0], -padx[1], -pady[1])
        size = widget.requested_size()
        w = max(0, rect.width() if xfill else min(size.width(), rect.width()))
        h = max(0, rect.height() if yfill else min(size.height(), rect.height()))
        flags = alignment(anchor)
        x = rect.x() + (rect.width() - w if flags & Qt.AlignRight else 0 if flags & Qt.AlignLeft else (rect.width() - w) // 2)
        y = rect.y() + (rect.height() - h if flags & Qt.AlignBottom else 0 if flags & Qt.AlignTop else (rect.height() - h) // 2)
        widget.setGeometry(x, y, w, h)

    @staticmethod
    def tracks(sizes, specs, extent):
        weight = sum(max(0, int(spec.get("weight", 0))) for spec in specs.values())
        difference = extent - sum(sizes.values())
        last = 0
        consumed = 0
        positions = {}
        for index in range(max(sizes, default=-1) + 1):
            positions[index] = last
            size = sizes.get(index, 0)
            part = int(specs.get(index, {}).get("weight", 0))
            if weight and part:
                before = difference * consumed // weight
                consumed += part
                size += difference * consumed // weight - before
            last += max(0, size)
        positions[len(positions)] = last
        return positions

    def setGeometry(self, rect):
        super().setGeometry(rect)
        rect = self.contentsRect()
        cells = tuple(self.cell_data())
        if self.kind == "grid":
            cols, rows = self.grid_tracks(cells)
            xs = self.tracks(cols, self.columns, rect.width())
            ys = self.tracks(rows, self.rows, rect.height())
            for widget, opts, _, padx, pady in cells:
                i, j = int(opts.get("column", 0)), int(opts.get("row", 0))
                x, y = xs[i], ys[j]
                w, h = xs[i + int(opts.get("columnspan", 1))] - x, ys[j + int(opts.get("rowspan", 1))] - y
                sticky = opts.get("sticky", "")
                self.position(widget, C.QRect(rect.x() + x, rect.y() + y, w, h), padx, pady,
                              "w" in sticky and "e" in sticky, "n" in sticky and "s" in sticky, sticky)
            return
        for index, (widget, opts, size, padx, pady) in enumerate(cells):
            side = opts.get("side", "top")
            horizontal = side in ("left", "right")
            room = rect.width() if horizontal else rect.height()
            length = size[0 if horizontal else 1]
            if opts.get("expand"):
                needed = 0
                expanders = 0
                extra = room
                for _, future, fixed, _, _ in cells[index:]:
                    if (future.get("side") in ("left", "right")) == horizontal:
                        needed += fixed[0 if horizontal else 1]
                        expanders += bool(future.get("expand"))
                    elif expanders:
                        extra = min(extra, (room - needed - fixed[0 if horizontal else 1]) // expanders)
                length += max(0, min(extra, (room - needed) // (expanders or 1)))
            length = max(0, min(length, room))
            parcel = C.QRect(rect)
            if horizontal:
                parcel.setWidth(length)
                if side == "right":
                    parcel.moveRight(rect.right())
                    rect.setWidth(rect.width() - length)
                else:
                    rect.adjust(length, 0, 0, 0)
            else:
                parcel.setHeight(length)
                if side == "bottom":
                    parcel.moveBottom(rect.bottom())
                    rect.setHeight(rect.height() - length)
                else:
                    rect.adjust(0, length, 0, 0)
            fill = opts.get("fill", "none")
            self.position(widget, parcel, padx, pady, fill in ("x", "both"), fill in ("y", "both"), opts.get("anchor", "center"))


def picture(value):
    if isinstance(value, G.QPixmap):
        return value
    if isinstance(value, G.QImage):
        return G.QPixmap.fromImage(value)
    return G.QPixmap()


def pil_pixmap(image, master=None):
    source = image.convert("RGBA")
    w, h = source.size
    return G.QPixmap.fromImage(G.QImage(source.tobytes(), w, h, 4 * w, G.QImage.Format_RGBA8888).copy())


def event_data(widget, event=None):
    local = event.position().toPoint() if event is not None and hasattr(event, "position") else widget.mapFromGlobal(G.QCursor.pos())
    global_point = widget.mapToGlobal(local)
    modifiers = event.modifiers() if event is not None and hasattr(event, "modifiers") else Qt.NoModifier
    return SimpleNamespace(widget=widget, x=local.x(), y=local.y(), x_root=global_point.x(), y_root=global_point.y(),
                           width=W.QWidget.width(widget), height=W.QWidget.height(widget),
                           num=_mouse_ids.get(event.button(), 0) if isinstance(event, G.QMouseEvent) else 0,
                           delta=event.angleDelta().y() if event is not None and hasattr(event, "angleDelta") else 0,
                           state=int(bool(modifiers & Qt.ShiftModifier)) | 4 * int(bool(modifiers & Qt.ControlModifier)),
                           keysym=G.QKeySequence(event.key()).toString() if isinstance(event, G.QKeyEvent) else "",
                           char=event.text() if isinstance(event, G.QKeyEvent) else "", send_event=False)


_event_names = {
    C.QEvent.Resize: ("<Configure>",), C.QEvent.Show: ("<Map>", "<Expose>"),
    C.QEvent.Hide: ("<Unmap>",), C.QEvent.Enter: ("<Enter>",), C.QEvent.Leave: ("<Leave>",),
    C.QEvent.FocusIn: ("<FocusIn>",), C.QEvent.FocusOut: ("<FocusOut>",),
    C.QEvent.Wheel: ("<MouseWheel>",),
}
_mouse_ids = {Qt.LeftButton: 1, Qt.MiddleButton: 2, Qt.RightButton: 3}


class WidgetEvents(C.QObject):
    def __init__(self, widget):
        super().__init__(widget)
        self.widget = widget

    def eventFilter(self, watched, event):
        w, kind = self.widget, event.type()
        if not isValid(w) or w._destroying:
            return False
        if kind == C.QEvent.Close and watched is w and w._closing is not None and not w._destroying:
            event.ignore()
            w._closing()
            return True
        names = _event_names.get(kind, ())
        if kind == C.QEvent.Resize and watched is w:
            w._relayout_overlay()
        if kind in (C.QEvent.MouseButtonPress, C.QEvent.MouseButtonRelease, C.QEvent.MouseButtonDblClick):
            button = _mouse_ids.get(event.button(), 0)
            if kind == C.QEvent.MouseButtonPress:
                names = (f"<ButtonPress-{button}>", f"<Button-{button}>", "<ButtonPress>")
            elif kind == C.QEvent.MouseButtonRelease:
                names = (f"<ButtonRelease-{button}>",)
            else:
                names = (f"<Double-{button}>", f"<Double-Button-{button}>")
        elif kind == C.QEvent.MouseMove:
            names = tuple(f"<B{number}-Motion>" for button, number in _mouse_ids.items() if event.buttons() & button) + ("<Motion>",)
        elif kind in (C.QEvent.KeyPress, C.QEvent.KeyRelease):
            prefix = "<KeyPress>" if kind == C.QEvent.KeyPress else "<KeyRelease>"
            special = {Qt.Key_Enter: "Return", Qt.Key_Return: "Return", Qt.Key_Space: "space",
                       Qt.Key_Backspace: "BackSpace", Qt.Key_Escape: "Escape"}
            key = special.get(event.key(), G.QKeySequence(event.key()).toString())
            if len(key) == 1 and key.isalpha():
                key = key.lower()
            mods = event.modifiers()
            qualifier = ("Control-" if mods & Qt.ControlModifier else "") + ("Shift-" if mods & Qt.ShiftModifier else "")
            names = (f"<{qualifier}{key}>", prefix) if kind == C.QEvent.KeyPress else (prefix,)
            if kind == C.QEvent.KeyPress and mods & Qt.ControlModifier and key in ("c", "x", "v"):
                names += ({"c": "<<Copy>>", "x": "<<Cut>>", "v": "<<Paste>>"}[key],)
        if names:
            data = event_data(w, event)
            if watched is not w and isinstance(watched, W.QWidget) and hasattr(event, "position"):
                point = watched.mapToGlobal(event.position().toPoint())
                position = w.mapFromGlobal(point)
                data.x, data.y, data.x_root, data.y_root = position.x(), position.y(), point.x(), point.y()
            if w.dispatch(names, data) == "break":
                return True
            if kind in (C.QEvent.MouseButtonPress, C.QEvent.MouseButtonRelease) and event.button() == Qt.RightButton:
                return any(w._events.get(name) or _bindings.get((w.control_kind, name)) for name in names)
        return False


class Widget:
    control_kind = "Widget"

    def initialize(self, parent, options):
        self.master = parent
        self.hide()
        self._options = {}
        self._events = {}
        self._timers = {}
        self._flow = None
        self._pos = None
        self._manager = ""
        self._remember = {}
        self._removed = False
        self._propagate = True
        self._closing = None
        self._destroying = False
        self._filter = WidgetEvents(self)
        self.installEventFilter(self._filter)
        self.setMouseTracking(True)
        self.configure(**options)

    def configure(self, cnf=None, **options):
        if isinstance(cnf, str):
            return self.cget(cnf)
        options = (cnf or {}) | options
        self._options.update(options)
        if "font" in options:
            self.setFont(qfont(options["font"]))
        if "style" in options:
            self.setProperty("haStyle", options["style"])
            self.style().unpolish(self)
            self.style().polish(self)
        if "state" in options:
            self.setEnabled(options["state"] != "disabled")
        if "cursor" in options:
            self.setCursor({"hand2": Qt.PointingHandCursor, "xterm": Qt.IBeamCursor, "crosshair": Qt.CrossCursor,
                            "fleur": Qt.SizeAllCursor, "watch": Qt.WaitCursor}.get(options["cursor"], Qt.ArrowCursor))
        if options.get("takefocus") is False:
            self.setFocusPolicy(Qt.NoFocus)
        if self._flow is not None:
            self._configure_margins()
        if "bg" in options or "background" in options or "fg" in options or "foreground" in options or "highlightthickness" in options:
            bits = []
            values = self._options
            for names, css in ((("bg", "background"), "background-color"), (("fg", "foreground"), "color")):
                value = next((values[name] for name in names if values.get(name)), "")
                if value:
                    bits.append(f"{css}:{value}")
            if border := values.get("highlightthickness", 0):
                bits.append(f"border:{int(border)}px solid {values.get('highlightbackground', '#151515')}")
            if bits:
                self.setObjectName(f"ha_widget_{id(self)}")
                self.setStyleSheet(f"#{self.objectName()} {{ {';'.join(bits)} }}")
        self.updateGeometry()
        if self.master is not None and self.master._flow is not None:
            self.master._flow.invalidate()

    def config(self, *args, **options):
        return self.configure(*args, **options)

    def cget(self, key):
        if key == "state":
            return self._options.get(key, "normal")
        return self._options.get(key, self._options.get({"bg": "background", "fg": "foreground"}.get(key, key), ""))

    def __getitem__(self, key):
        return self.cget(key)

    def __setitem__(self, key, value):
        self.configure(**{key: value})

    def _configure_margins(self):
        padding = self._options.get("padding", 0)
        if isinstance(padding, (list, tuple)) and len(padding) == 4:
            margins = tuple(padding)
        else:
            px, py = pair(padding)
            x, y = int(self._options.get("padx", px)), int(self._options.get("pady", py))
            border = int(self._options.get("highlightthickness", 0))
            margins = (x + border, y + border, x + border, y + border)
        self._flow.setContentsMargins(*margins)

    def flow(self, kind):
        if self._flow is None:
            self._flow = FlowLayout(self, kind)
            self._configure_margins()
        elif self._flow.kind != kind and not self._flow.entries:
            self._flow.kind = kind
        return self._flow

    def requested_size(self):
        hint = self.sizeHint()
        width, height = max(0, hint.width()), max(0, hint.height())
        if self._flow is not None and self._propagate:
            size = self._flow.sizeHint()
            width, height = max(width, size.width()), max(height, size.height())
        if self.control_kind in ("Frame", "TFrame", "Canvas", "Toplevel"):
            if self._options.get("width") and (not self._propagate or self._flow is None):
                width = int(self._options["width"])
            if self._options.get("height") and (not self._propagate or self._flow is None):
                height = int(self._options["height"])
        return C.QSize(max(width, self.minimumWidth()), max(height, self.minimumHeight()))

    def pack(self, **options):
        self._arrange("pack", options)

    def pack_configure(self, **options):
        self._arrange("pack", options)

    def grid(self, **options):
        self._arrange("grid", options)

    def _arrange(self, kind, options):
        if self.master is None:
            return
        self._removed = False
        if self._manager != kind:
            self._remember = {}
        self._remember.update(options)
        self._manager = kind
        self.master.flow(kind).put(self, self._remember.copy())
        self.setVisible(True)

    def pack_forget(self):
        if self.master and self.master._flow:
            self.master._flow.discard(self)
        self._manager = ""
        self.hide()

    def grid_remove(self):
        self._removed = True
        self.hide()
        if self.master and self.master._flow:
            self.master._flow.invalidate()

    grid_forget = pack_forget

    def pack_propagate(self, enabled=True):
        self._propagate = bool(enabled)
        self.updateGeometry()

    grid_propagate = pack_propagate

    def columnconfigure(self, index, cnf=None, **options):
        for column in index if isinstance(index, (tuple, list)) else (index,):
            self.flow("grid").columns[int(column)] = (cnf or {}) | options
        self._flow.invalidate()

    def rowconfigure(self, index, cnf=None, **options):
        for row in index if isinstance(index, (tuple, list)) else (index,):
            self.flow("grid").rows[int(row)] = (cnf or {}) | options
        self._flow.invalidate()

    grid_columnconfigure = columnconfigure
    grid_rowconfigure = rowconfigure

    def place(self, **options):
        self._manager = "place"
        self._pos = dict(options)
        self._update_position()
        self.setVisible(True)

    def place_configure(self, **options):
        if self._pos is None:
            self.place(**options)
        else:
            self._pos.update(options)
            self._update_position()

    def place_forget(self):
        self._pos = None
        self._manager = ""
        self.hide()

    def _update_position(self):
        settings, parent = self._pos, self.master
        if settings is None or parent is None:
            return
        pw, ph = parent.width(), parent.height()
        x = round(settings.get("x", 0) + settings.get("relx", 0) * pw)
        y = round(settings.get("y", 0) + settings.get("rely", 0) * ph)
        size = self.requested_size()
        w = round(settings.get("width", 0) + settings.get("relwidth", 0) * pw) if any(
            k in settings for k in ("width", "relwidth")) else size.width()
        h = round(settings.get("height", 0) + settings.get("relheight", 0) * ph) if any(
            k in settings for k in ("height", "relheight")) else size.height()
        anchor = settings.get("anchor", "nw")
        flags = alignment(anchor)
        x -= w if flags & Qt.AlignRight else 0 if flags & Qt.AlignLeft else w // 2
        y -= h if flags & Qt.AlignBottom else 0 if flags & Qt.AlignTop else h // 2
        self.setGeometry(x, y, max(0, w), max(0, h))

    def _relayout_overlay(self):
        for widget in self.winfo_children():
            widget._update_position()

    def bind(self, name, callback=None, add=None):
        if callback is None:
            return self._events.get(name, "")
        key = str(next(_ids))
        if add != "+":
            self._events[name] = {}
        self._events.setdefault(name, {})[key] = callback
        return key

    def unbind(self, name, identifier=None):
        if identifier is None:
            self._events.pop(name, None)
        else:
            self._events.get(name, {}).pop(identifier, None)

    def bind_class(self, kind, name, callback=None, add=None):
        key = kind, name
        if callback is None:
            return _bindings.get(key, "")
        if not callable(callback):
            raise TypeError("Qt event binding requires a callback")
        if add != "+":
            _bindings[key] = []
        _bindings.setdefault(key, []).append(callback)

    def dispatch(self, names, event):
        for name in names:
            callbacks = (*tuple(self._events.get(name, {}).values()), *_bindings.get((self.control_kind, name), ()))
            for callback in callbacks:
                if callback(event) == "break":
                    return "break"
            owner = self.winfo_toplevel()
            if owner is not self and name.startswith("<") and not name.startswith("<<") and name not in _event_names.get(C.QEvent.Resize, ()):
                if name.startswith(("<Control-", "<Escape", "<Return", "<F", "<Up", "<Down", "<Shift-Return")):
                    for callback in tuple(owner._events.get(name, {}).values()):
                        if callback(event) == "break":
                            return "break"
        return None

    def event_generate(self, name, **options):
        event = event_data(self)
        vars(event).update(options)
        if self.dispatch((name,), event) == "break":
            return "break"
        method = {"<<Cut>>": "cut", "<<Copy>>": "copy", "<<Paste>>": "paste"}.get(name)
        if method and hasattr(self, method):
            getattr(self, method)()

    def after(self, delay, callback, *args):
        identifier = str(next(_ids))
        timer = C.QTimer(self)
        timer.setSingleShot(True)
        self._timers[identifier] = timer

        def run():
            self._timers.pop(identifier, None)
            timer.deleteLater()
            if not self._destroying:
                callback(*args)

        timer.timeout.connect(run)
        timer.start(int(delay))
        return identifier

    def after_idle(self, callback, *args):
        return self.after(0, callback, *args)

    def after_cancel(self, identifier):
        if timer := self._timers.pop(identifier, None):
            timer.stop()
            timer.deleteLater()

    def update_idletasks(self):
        if self._flow:
            self._flow.activate()
        application().processEvents(C.QEventLoop.ExcludeUserInputEvents)

    def destroy(self):
        if self._destroying:
            return
        self._destroying = True
        self.dispatch(("<Destroy>",), event_data(self))
        self.removeEventFilter(self._filter)
        for name in tuple(self._timers):
            self.after_cancel(name)
        for child in self.winfo_children():
            child.destroy()
        if self.master and isValid(self.master) and self.master._flow:
            self.master._flow.discard(self)
        if self.grab_current() is self:
            self.grab_release()
        self.hide()
        self.deleteLater()
        if self is _root_widget:
            application().quit()

    def winfo_children(self):
        return [widget for widget in self.children() if isinstance(widget, Widget) and not widget._destroying]

    def _root(self):
        widget = self
        while widget.master is not None:
            widget = widget.master
        return widget

    def winfo_toplevel(self):
        widget = self
        while widget.master is not None and not isinstance(widget, Window):
            widget = widget.master
        return widget

    def winfo_containing(self, x, y):
        widget = application().widgetAt(int(x), int(y))
        while widget is not None and not isinstance(widget, Widget):
            widget = widget.parentWidget()
        return widget

    def winfo_exists(self):
        return bool(isValid(self) and not self._destroying)

    def winfo_ismapped(self):
        return self.isVisible()

    winfo_viewable = winfo_ismapped
    winfo_width = lambda self: self.width()
    winfo_height = lambda self: self.height()
    winfo_reqwidth = lambda self: self.requested_size().width()
    winfo_reqheight = lambda self: self.requested_size().height()
    winfo_rootx = lambda self: self.mapToGlobal(C.QPoint()).x()
    winfo_rooty = lambda self: self.mapToGlobal(C.QPoint()).y()
    winfo_x = lambda self: self.x()
    winfo_y = lambda self: self.y()
    winfo_id = lambda self: int(self.winId())
    winfo_manager = lambda self: self._manager if not self._removed else ""
    winfo_class = lambda self: self.control_kind
    winfo_screenwidth = lambda self: self.screen().geometry().width()
    winfo_screenheight = lambda self: self.screen().geometry().height()

    def winfo_rgb(self, value):
        color = G.QColor(value)
        if not color.isValid():
            raise ValueError(value)
        return tuple(component * 257 for component in color.getRgb()[:3])

    def focus_set(self):
        self.setFocus()

    def focus_force(self):
        self.winfo_toplevel().activateWindow()
        self.setFocus()

    def focus_get(self):
        target = application().focusWidget()
        while target is not None and not isinstance(target, Widget):
            target = target.parentWidget()
        return target

    def lift(self, above=None):
        self.raise_()

    def lower(self, below=None):
        W.QWidget.lower(self)

    def clipboard_clear(self):
        application().clipboard().clear()

    def clipboard_append(self, value):
        clipboard = application().clipboard()
        clipboard.setText(clipboard.text() + str(value))

    def clipboard_get(self):
        return application().clipboard().text()

    def grab_set(self):
        global _grab
        _grab = self
        # 模态窗口内的子控件仍可接收输入。
        if isinstance(self, W.QDialog) and not self.windowFlags() & Qt.Popup == Qt.Popup:
            self.setModal(True)

    grab_set_global = grab_set

    def grab_release(self):
        global _grab
        if _grab is self:
            _grab = None

    def grab_current(self):
        return _grab if _grab is not None and _grab.winfo_exists() else None

    def grab_status(self):
        return "local" if self.grab_current() is self else None

    def wait_window(self, widget=None):
        widget = widget or self
        if widget.winfo_exists():
            loop = C.QEventLoop()
            widget.bind("<Destroy>", lambda _event: loop.quit(), add="+")
            loop.exec()

    def state(self, names=None):
        current = set(("disabled",) if not self.isEnabled() else ())
        if self.cget("state") == "readonly":
            current.add("readonly")
        if isinstance(self, W.QAbstractButton) and self.isChecked():
            current.add("selected")
        if names is None:
            return tuple(current)
        for value in names:
            if value.lstrip("!") == "disabled":
                self.setEnabled(value.startswith("!"))
            elif value.lstrip("!") == "selected" and isinstance(self, W.QAbstractButton):
                self.setChecked(not value.startswith("!"))
        return tuple(current)

    def instate(self, names):
        current = set(self.state())
        return all(name[1:] not in current if name.startswith("!") else name in current for name in names)


class Frame(Widget, W.QFrame):
    control_kind = "Frame"

    def __init__(self, parent=None, **options):
        super().__init__(parent)
        self.initialize(parent, options)


class Window(Widget, W.QDialog):
    control_kind = "Toplevel"

    def __init__(self, parent=None, **options):
        application()
        super().__init__(parent, Qt.Window)
        self.initialize(parent, options)
        self._size_string = "200x120+0+0"

    def title(self, title=None):
        if title is not None:
            self.setWindowTitle(title)
        return self.windowTitle()

    def geometry(self, spec=None):
        if spec is None:
            g = W.QWidget.geometry(self)
            return f"{g.width()}x{g.height()}{g.x():+d}{g.y():+d}"
        match = re.fullmatch(r"(?:(\d+)x(\d+))?(?:([+-]\d+)([+-]\d+))?", spec)
        if not match:
            raise ValueError(spec)
        if match[1]:
            self.resize(int(match[1]), int(match[2]))
        if match[3]:
            self.move(int(match[3]), int(match[4]))
        return spec

    def iconbitmap(self, path):
        self.setWindowIcon(G.QIcon(path))

    def minsize(self, width, height):
        self.setMinimumSize(width, height)

    def maxsize(self, width, height):
        self.setMaximumSize(width, height)

    def resizable(self, width, height):
        if not width:
            self.setFixedWidth(self.width())
        if not height:
            self.setFixedHeight(self.height())

    def protocol(self, event, callback):
        if event == "WM_DELETE_WINDOW":
            self._closing = callback

    def overrideredirect(self, enabled):
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.FramelessWindowHint, enabled)
        if was_visible:
            self.setVisible(True)

    def attributes(self, key, value=None):
        if key == "-alpha":
            if value is not None:
                self.setWindowOpacity(value)
            return self.windowOpacity()
        if key == "-disabled":
            if value is not None:
                self.setEnabled(not value)
            return not self.isEnabled()
        if key == "-topmost" and value is not None:
            visible = self.isVisible()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, value)
            if visible:
                self.setVisible(True)
        if key == "-fullscreen":
            if value is not None:
                self.showFullScreen() if value else self.showNormal()
            return self.isFullScreen()
        if key == "-toolwindow" and value is not None:
            self.setWindowFlag(Qt.Tool, value)

    def wm_frame(self):
        return hex(self.winfo_id())

    def withdraw(self):
        self.hide()

    def deiconify(self):
        self.setVisible(True)

    def iconify(self):
        self.showMinimized()

    def transient(self, parent):
        if parent is not None and not self.isVisible() and self.parentWidget() is not parent:
            self.setParent(parent, self.windowFlags())

    def option_add(self, key, value):
        application().setProperty(key, value)


class Root(Window):
    def __init__(self):
        global _root_widget
        super().__init__()
        _root_widget = self

    def mainloop(self):
        self.setVisible(True)
        return application().exec()
