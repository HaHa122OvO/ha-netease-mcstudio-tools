"""菜单使用的 Qt 按钮、输入控件和分隔面板。"""
from math import ceil

from . import qt_core as core
from .qt_core import C, G, W, Qt, Frame, Widget, alignment, pair, picture


def bind_variable(widget, key, callback):
    var = widget.cget(key)
    previous = getattr(widget, "_var_" + key, None)
    if previous:
        previous[0].trace_remove("write", previous[1])
    if not hasattr(var, "trace_add"):
        return

    def changed(*_):
        if widget.winfo_exists():
            blocker = C.QSignalBlocker(widget)
            callback(var.get())
            del blocker

    token = var.trace_add("write", changed)
    setattr(widget, "_var_" + key, (var, token))
    changed()


class ThemedFrame(Frame):
    """使用统一的面板底色，避免父窗口贴图透过内容区。"""

    control_kind = "TFrame"

    def __init__(self, parent, **options):
        options.setdefault("bg", "#313233")
        super().__init__(parent, **options)


class Label(Widget, W.QLabel):
    control_kind = "Label"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self._image = G.QPixmap()
        self._label = ""
        self.initialize(parent, options)
        self.setTextFormat(Qt.PlainText)

    def configure(self, cnf=None, **options):
        super().configure(cnf, **options)
        opts = (cnf or {}) | options
        if "anchor" in opts or "justify" in opts:
            anchor = self.cget("anchor") or {"left": "w", "right": "e"}.get(self.cget("justify"), "center")
            self.setAlignment(alignment(anchor))
        if "wraplength" in opts:
            self.setWordWrap(bool(opts["wraplength"]))
        if "padx" in opts or "pady" in opts:
            x, y = int(self.cget("padx") or 0), int(self.cget("pady") or 0)
            self.setContentsMargins(x, y, x, y)
        if "image" in opts:
            self._image = picture(opts["image"])
        if "text" in opts:
            self._label = str(opts["text"])
        if "textvariable" in opts:
            bind_variable(self, "textvariable", self.assign_label)
        else:
            self.apply_label()

    def assign_label(self, value):
        self._label = str(value)
        self.apply_label()

    def apply_label(self):
        if self._image.isNull() or self._label:
            self.setText(self._label)
        else:
            self.setPixmap(self._image)
        self.update()

    def sizeHint(self):
        size = super().sizeHint()
        if self._label and (wrap := int(self.cget("wraplength") or 0)):
            margins = self.contentsMargins()
            measured = self.fontMetrics().boundingRect(C.QRect(0, 0, wrap, 100000),
                                                       Qt.TextWordWrap | Qt.TextWrapAnywhere, self._label)
            size = C.QSize(min(wrap, measured.width()) + margins.left() + margins.right(),
                           measured.height() + margins.top() + margins.bottom())
        if not self._image.isNull() and self._label:
            if self.cget("compound") in ("top", "bottom"):
                size.setHeight(size.height() + self._image.height() + 3)
                size.setWidth(max(size.width(), self._image.width()))
            else:
                size.setWidth(size.width() + self._image.width() + 5)
                size.setHeight(max(size.height(), self._image.height()))
        if self.cget("width"):
            size.setWidth(max(size.width(), int(self.cget("width")) * self.fontMetrics().averageCharWidth()))
        return size

    def paintEvent(self, event):
        if self._image.isNull() or not self._label:
            return super().paintEvent(event)
        painter = G.QPainter(self)
        painter.setPen(self.palette().color(G.QPalette.WindowText))
        painter.setFont(self.font())
        box = self.contentsRect()
        image, label = self._image, self._label
        if self.cget("compound") in ("top", "bottom"):
            top = box.top() + max(0, (box.height() - image.height() - self.fontMetrics().height() - 3) // 2)
            painter.drawPixmap(box.center().x() - image.width() // 2, top, image)
            text = C.QRect(box.left(), top + image.height() + 3, box.width(), self.fontMetrics().height())
            painter.drawText(text, Qt.AlignHCenter | Qt.AlignVCenter, label)
        else:
            width = self.fontMetrics().horizontalAdvance(label)
            left = box.left()
            if not self.alignment() & Qt.AlignLeft:
                left += max(0, (box.width() - image.width() - width - 5) // 2)
            painter.drawPixmap(left, box.center().y() - image.height() // 2, image)
            text = C.QRect(left + image.width() + 5, box.top(), width + 2, box.height())
            painter.drawText(text, Qt.AlignLeft | Qt.AlignVCenter, label)
        painter.end()


class ButtonApi(Widget):
    def configure(self, cnf=None, **options):
        super().configure(cnf, **options)
        opts = (cnf or {}) | options
        if "text" in opts:
            self.setText(str(opts["text"]))
        if "textvariable" in opts:
            bind_variable(self, "textvariable", lambda value: self.setText(str(value)))
        if "image" in opts:
            pixmap = picture(opts["image"])
            self.setIcon(G.QIcon(pixmap))
            if not pixmap.isNull():
                self.setIconSize(pixmap.size())
        if "variable" in opts:
            bind_variable(self, "variable", self.update_checked)

    def update_checked(self, value):
        self.setChecked(value == self.cget("value") if self.control_kind.endswith("Radiobutton") else bool(value))

    def clicked_action(self, checked=False):
        if core.click_sound:
            core.click_sound()
        var = self.cget("variable")
        if hasattr(var, "set"):
            var.set(self.cget("value") if self.control_kind.endswith("Radiobutton") else checked)
        if callback := self.cget("command"):
            return callback()

    def invoke(self):
        if self.isEnabled():
            return self.click()


class Button(ButtonApi, W.QPushButton):
    control_kind = "TButton"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.setAutoDefault(False)
        self.initialize(parent, options)
        self.clicked.connect(self.clicked_action)
        self.setProperty("haStyle", self.cget("style") or "TButton")

    def sizeHint(self):
        size = super().sizeHint()
        style = self.cget("style")
        if width := self.cget("width"):
            size.setWidth(int(width) * self.fontMetrics().averageCharWidth() + 17)
        elif style != "Icon.TButton":
            size.setWidth(max(116, size.width()))
        size.setHeight(max(size.height(), 44 if style in ("Nav.TButton", "NavSelected.TButton")
                           else 33 if style == "Icon.TButton" else 39))
        return size


class Checkbutton(ButtonApi, W.QCheckBox):
    control_kind = "TCheckbutton"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.initialize(parent, options)
        self.clicked.connect(self.clicked_action)


class Radiobutton(ButtonApi, W.QRadioButton):
    control_kind = "TRadiobutton"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.setAutoExclusive(False)
        self.initialize(parent, options)
        self.clicked.connect(self.clicked_action)


class Entry(Widget, W.QLineEdit):
    control_kind = "TEntry"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.initialize(parent, options)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.textEdited.connect(self.changed)
        self.search_action = None
        if self.cget("style") == "Search.TEntry":
            from .skin import TEXTURE_FOLDER

            image = G.QIcon(str(TEXTURE_FOLDER / "magnifying_glass.png"))
            self.search_action = self.addAction(image, W.QLineEdit.LeadingPosition)

    def configure(self, cnf=None, **options):
        super().configure(cnf, **options)
        opts = (cnf or {}) | options
        if "textvariable" in opts:
            bind_variable(self, "textvariable", lambda value: self.setText(str(value)))
        if "state" in opts:
            self.setReadOnly(opts["state"] == "readonly")
        if "show" in opts:
            self.setEchoMode(W.QLineEdit.Password if opts["show"] else W.QLineEdit.Normal)

    def changed(self, value):
        if var := self.cget("textvariable"):
            if var.get() != value:
                var.set(value)

    def index(self, index):
        if index == "insert":
            return self.cursorPosition()
        if index == "end":
            return len(self.text())
        if index == "sel.first":
            return max(0, self.selectionStart())
        if index == "sel.last":
            return max(0, self.selectionStart()) + len(self.selectedText())
        return int(index)

    def get(self):
        return self.text()

    def insert(self, index, text):
        value, index = self.text(), self.index(index)
        self.setText(value[:index] + str(text) + value[index:])
        self.setCursorPosition(index + len(str(text)))
        self.changed(self.text())

    def delete(self, start, end=None):
        value, first = self.text(), self.index(start)
        index = first + 1 if end is None else self.index(end)
        self.setText(value[:first] + value[index:])
        self.changed(self.text())

    def selection_range(self, start, end):
        start, end = self.index(start), self.index(end)
        self.setSelection(start, max(0, end - start))

    select_range = selection_range
    selection_clear = W.QLineEdit.deselect
    selection_present = W.QLineEdit.hasSelectedText
    icursor = W.QLineEdit.setCursorPosition
    selected_text = W.QLineEdit.selectedText

    def sizeHint(self):
        size = super().sizeHint()
        if width := self.cget("width"):
            size.setWidth(int(width) * self.fontMetrics().averageCharWidth() + 20)
        size.setHeight(max(size.height(), 35))
        return size


class Combobox(Widget, W.QComboBox):
    control_kind = "TCombobox"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        view = W.QListView(self)
        view.setObjectName("ha_dropdown_options")
        view.setItemDelegate(W.QStyledItemDelegate(view))
        self.setView(view)
        self.setMaxVisibleItems(int(options.get("height", 10)))
        popup = view.parentWidget()
        popup.setObjectName("ha_dropdown_popup")
        self.initialize(parent, options)
        self.activated.connect(lambda _index: self.event_generate("<<ComboboxSelected>>"))
        self.currentTextChanged.connect(self.changed)

    def showPopup(self):
        if prepare := self.cget("postcommand"):
            prepare()
        super().showPopup()

    def configure(self, cnf=None, **options):
        super().configure(cnf, **options)
        opts = (cnf or {}) | options
        if "state" in opts:
            if opts["state"] != "disabled":
                self.setEditable(opts["state"] != "readonly")
            self.setEnabled(opts["state"] != "disabled")
            if self.lineEdit():
                self.lineEdit().installEventFilter(self._filter)
        elif not getattr(self, "_initialized_combo", False):
            self.setEditable(True)
        self._initialized_combo = True
        if "values" in opts:
            variable = self.cget("textvariable")
            former = str(variable.get()) if hasattr(variable, "get") else self.get()
            blocker = C.QSignalBlocker(self)
            self.clear()
            self.addItems([str(value) for value in opts["values"]])
            self.display_value(former)
            del blocker
        if "textvariable" in opts:
            bind_variable(self, "textvariable", self.display_value)
        if "width" in opts:
            self.setMinimumContentsLength(int(opts["width"]))

    def selected_text(self):
        return self.lineEdit().selectedText() if self.lineEdit() else ""

    def changed(self, value):
        if var := self.cget("textvariable"):
            if var.get() != value:
                var.set(value)

    def current(self, index=None):
        if index is not None:
            self.setCurrentIndex(int(index))
        return self.currentIndex()

    def sizeHint(self):
        size = super().sizeHint()
        if width := self.cget("width"):
            size.setWidth(int(width) * self.fontMetrics().averageCharWidth() + 34)
        size.setHeight(max(size.height(), 39))
        return size

    def get(self):
        return self.currentText() if self.currentIndex() >= 0 or self.isEditable() else self.placeholderText()

    def set(self, value):
        self.display_value(value)
        var = self.cget("textvariable")
        if hasattr(var, "get") and var.get() != str(value):
            var.set(value)

    def display_value(self, value):
        self.setPlaceholderText("" if self.findText(str(value)) >= 0 else str(value))
        index = self.findText(str(value))
        if index >= 0:
            self.setCurrentIndex(index)
        elif self.isEditable():
            self.setEditText(str(value))
        else:
            self.setCurrentIndex(-1)

    def selection_present(self):
        return bool(self.selected_text())

    def selection_clear(self):
        if self.lineEdit() is not None:
            self.lineEdit().deselect()

    def selection_range(self, start, end):
        if self.lineEdit() is not None:
            self.lineEdit().setSelection(int(start), len(self.currentText()) if end == "end" else int(end) - int(start))


class Spinbox(Entry):
    """带步进按钮的输入框，保留表达式和小数。"""
    control_kind = "TSpinbox"
    button_width = 20

    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.up_button = self.step_button(W.QStyle.SP_ArrowUp, 1, "增大")
        self.down_button = self.step_button(W.QStyle.SP_ArrowDown, -1, "减小")
        self.setTextMargins(0, 0, self.button_width, 0)
        self.bind("<Up>", lambda _e: self.step(1))
        self.bind("<Down>", lambda _e: self.step(-1))

    def step_button(self, icon, direction, tooltip):
        button = W.QToolButton(self)
        button.setProperty("haSpinStep", True)
        button.setIcon(self.style().standardIcon(icon))
        button.setIconSize(C.QSize(10, 8))
        button.setFocusPolicy(Qt.NoFocus)
        button.setCursor(Qt.ArrowCursor)
        button.setAutoRepeat(True)
        button.setToolTip(tooltip)
        button.clicked.connect(lambda: self.step(direction))
        return button

    def resizeEvent(self, event):
        super().resizeEvent(event)
        area = self.contentsRect().adjusted(3, 3, -3, -3)
        half = area.height() // 2
        x = area.right() + 1 - self.button_width
        self.up_button.setGeometry(x, area.y(), self.button_width, half)
        self.down_button.setGeometry(x, area.y() + half, self.button_width, area.height() - half)

    def sizeHint(self):
        size = super().sizeHint()
        if self.cget("width"):
            size.setWidth(size.width() + self.button_width)
        return size

    def step(self, direction):
        try:
            low, high = float(self.cget("from_")), float(self.cget("to"))
            increment = float(self.cget("increment") or 1)
            value = max(low, min(high, float(self.get() or 0) + direction * increment))
        except ValueError:
            return "break"
        fmt = self.cget("format")
        self.setText(fmt % value if fmt else f"{value:g}")
        self.changed(self.get())
        if callback := self.cget("command"):
            callback()
        return "break"

    def set(self, value):
        self.setText(str(value))
        self.changed(self.get())


def orient(value):
    return Qt.Vertical if str(value).lower() == "vertical" else Qt.Horizontal


class Scrollbar(Widget, W.QScrollBar):
    control_kind = "TScrollbar"
    limit = 100000

    def __init__(self, parent, **options):
        super().__init__(orient(options.get("orient", "vertical")), parent)
        self.initialize(parent, options)
        self.valueChanged.connect(self.moved)
        self.setRange(0, self.limit)

    def set(self, start, end):
        start, end = float(start), float(end)
        blocker = C.QSignalBlocker(self)
        size = round((end - start) * self.limit)
        self.setPageStep(size)
        self.setRange(0, max(0, self.limit - size))
        self.setValue(round(start * self.limit))
        del blocker

    def moved(self, position):
        if callback := self.cget("command"):
            callback("moveto", position / self.limit)


class _SliderStyle(W.QProxyStyle):
    """按下滑轨时定位到鼠标，并接续 Qt 的拖动。"""

    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == W.QStyle.SH_Slider_AbsoluteSetButtons:
            return Qt.LeftButton.value
        return super().styleHint(hint, option, widget, returnData)


class Scale(Widget, W.QSlider):
    """用原版滑轨和滑块贴图绘制，沿用 Qt 的命中区域和交互。"""

    control_kind = "TScale"
    factor = 1000

    def __init__(self, parent, **options):
        super().__init__(orient(options.get("orient")), parent)
        self.initialize(parent, options)
        self._slider_style = _SliderStyle("Fusion")
        self._slider_style.setParent(self)
        self.setStyle(self._slider_style)
        self.setAttribute(Qt.WA_Hover)
        if self.orientation() == Qt.Horizontal:
            self.setMinimumHeight(34)
        else:
            self.setMinimumWidth(34)
        self.valueChanged.connect(self.changed)

    def paintEvent(self, _event):
        from .skin import skin_for

        option = W.QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        groove = style.subControlRect(W.QStyle.CC_Slider, option, W.QStyle.SC_SliderGroove, self)
        handle = style.subControlRect(W.QStyle.CC_Slider, option, W.QStyle.SC_SliderHandle, self)
        enabled = self.isEnabled()
        hover = enabled and (self.underMouse() or self.isSliderDown() or self.hasFocus())
        suffix = "_hover" if hover else ""
        thumb = "slider_button_locked" if not enabled else "slider_button_hover" if hover else "slider_button_default"
        skin = skin_for(self)
        painter = G.QPainter(self)
        painter.fillRect(groove, G.QColor("white" if hover else "black"))
        track = groove.adjusted(2, 2, -2, -2)
        if track.isValid():
            painter.drawPixmap(track.topLeft(), skin.panel_images("slider_background" + suffix, track.width(), track.height()))
            progress = C.QRect(track)
            if self.orientation() == Qt.Horizontal:
                (progress.setLeft if option.upsideDown else progress.setRight)(handle.center().x())
            else:
                (progress.setTop if option.upsideDown else progress.setBottom)(handle.center().y())
            painter.save()
            painter.setClipRect(progress.intersected(track))
            painter.drawPixmap(track.topLeft(), skin.panel_images("slider_progress" + suffix, track.width(), track.height()))
            painter.restore()
        if handle.isValid():
            painter.drawPixmap(handle.topLeft(), skin.panel_images(thumb, handle.width(), handle.height()))
        painter.end()

    def configure(self, cnf=None, **options):
        super().configure(cnf, **options)
        opts = (cnf or {}) | options
        if "from_" in opts or "to" in opts:
            self.setRange(round(float(self._options.get("from_", 0)) * self.factor),
                          round(float(self._options.get("to", 100)) * self.factor))
        if "variable" in opts:
            bind_variable(self, "variable", self.set)

    def changed(self, value):
        if var := self.cget("variable"):
            if var.get() != value / self.factor:
                var.set(value / self.factor)
        if callback := self.cget("command"):
            callback(str(value / self.factor))

    def get(self):
        return self.value() / self.factor

    def set(self, value):
        self.setValue(round(float(value) * self.factor))


class Progressbar(Widget, W.QProgressBar):
    control_kind = "TProgressbar"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.initialize(parent, options)
        self.setTextVisible(False)
        self.setMinimumHeight(17)

    def configure(self, cnf=None, **options):
        super().configure(cnf, **options)
        opts = (cnf or {}) | options
        if "maximum" in opts or "mode" in opts:
            self.setRange(0, int(self._options.get("maximum", 100)))
        if "value" in opts:
            self.setValue(round(float(opts["value"])))
        if "length" in opts:
            self.setMinimumWidth(int(opts["length"]))

    def start(self, delay=50):
        self.setRange(0, 0)

    def stop(self):
        self.setRange(0, int(self._options.get("maximum", 100)))
        self.reset()

    def step(self, amount=1):
        self.setValue(self.value() + int(amount))


class Separator(Frame):
    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.setFrameShape(W.QFrame.VLine if options.get("orient") == "vertical" else W.QFrame.HLine)
        self.setFrameShadow(W.QFrame.Sunken)


class LabelFrame(Widget, W.QGroupBox):
    control_kind = "TLabelframe"

    def __init__(self, parent, **options):
        super().__init__(str(options.get("text", "")), parent)
        self.initialize(parent, options)

    def _configure_margins(self):
        super()._configure_margins()
        margins = self._flow.contentsMargins()
        self._flow.setContentsMargins(margins.left(), margins.top() + self.fontMetrics().height(),
                                      margins.right(), margins.bottom())


class PanedWindow(Widget, W.QSplitter):
    control_kind = "Panedwindow"

    def __init__(self, parent, **options):
        super().__init__(orient(options.get("orient")), parent)
        self._initial_sizes = []
        self.initialize(parent, options)
        self.setHandleWidth(int(options.get("sashwidth", 6)))
        self.setChildrenCollapsible(False)

    def add(self, child, **options):
        self.addWidget(child)
        i = self.indexOf(child)
        width = int(options.get("width", child.winfo_reqwidth()))
        height = int(options.get("height", child.winfo_reqheight()))
        if "minsize" in options:
            if self.orientation() == Qt.Horizontal:
                child.setMinimumWidth(int(options["minsize"]))
            else:
                child.setMinimumHeight(int(options["minsize"]))
        self._initial_sizes.append(width if self.orientation() == Qt.Horizontal else height)
        self.setStretchFactor(i, int(options.get("weight", options.get("stretch") != "never")))
        self.setSizes(self._initial_sizes)
        child.setVisible(True)

    def sash_coord(self, index):
        point = self.handle(index + 1).pos()
        return point.x(), point.y()

    def sash_place(self, index, x, y):
        self.moveSplitter(x if self.orientation() == Qt.Horizontal else y, index + 1)

    def sashpos(self, index, position=None):
        if position is not None:
            self.moveSplitter(int(position), index + 1)
        return self.sash_coord(index)[self.orientation() == Qt.Vertical]
