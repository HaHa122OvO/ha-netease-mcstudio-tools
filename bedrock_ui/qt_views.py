"""列表、标签页和画布的 Qt 控件。"""

from bedrock_ui.qt_core import C, G, W, Qt, Widget, _ids, alignment, picture, qfont


class ScrollArea:
    def initialize_scroll(self):
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().installEventFilter(self._filter)
        self.viewport().setMouseTracking(True)
        for axis, bar in (("y", self.verticalScrollBar()), ("x", self.horizontalScrollBar())):
            bar.valueChanged.connect(lambda _, a=axis: self.report_scroll(a))
            bar.rangeChanged.connect(lambda *_args, a=axis: self.report_scroll(a))

    def scrollbar(self, axis):
        return self.horizontalScrollBar() if axis == "x" else self.verticalScrollBar()

    def report_scroll(self, axis):
        callback = self.cget(axis + "scrollcommand")
        if callable(callback):
            callback(*self.scroll_view(axis))

    def scroll_view(self, axis, *args):
        bar = self.scrollbar(axis)
        page = bar.pageStep()
        total = max(1, bar.maximum() + page)
        if not args:
            return (bar.value() / total, min(1.0, (bar.value() + page) / total)) if bar.maximum() else (0.0, 1.0)
        if args[0] == "moveto":
            bar.setValue(round(float(args[1]) * total))
        elif args[0] == "scroll":
            increment = page if args[2] == "pages" else bar.singleStep()
            bar.setValue(bar.value() + int(args[1]) * increment)

    def xview(self, *args):
        return self.scroll_view("x", *args)

    def yview(self, *args):
        return self.scroll_view("y", *args)

    def xview_moveto(self, fraction):
        self.xview("moveto", fraction)

    def yview_moveto(self, fraction):
        self.yview("moveto", fraction)

    def yview_scroll(self, amount, units):
        self.yview("scroll", amount, units)


class FormScrollArea(Widget, ScrollArea, W.QScrollArea):
    """直接承载可编辑控件，表单变化后同步滚动范围。"""

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.initialize(parent, options)
        self.initialize_scroll()
        self.setFrameShape(W.QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.verticalScrollBar().setSingleStep(16)
        self._measure_job = None

    def set_form(self, form):
        self.setWidget(form)
        form.installEventFilter(self)
        self.measure()

    def eventFilter(self, watched, event):
        if watched is self.widget() and event.type() == C.QEvent.LayoutRequest and self._measure_job is None:
            self._measure_job = self.after_idle(self.measure)
        return super().eventFilter(watched, event)

    def measure(self):
        self._measure_job = None
        form = self.widget()
        if form is not None and form.layout() is not None:
            form.setMinimumHeight(form.layout().sizeHint().height())


class Treeview(Widget, ScrollArea, W.QTreeWidget):
    """保留稳定的行标识符，供编辑器和拖动操作引用。"""

    control_kind = "Treeview"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.rows, self.tags, self.headings, self.widths, self.column_options = {}, {}, {}, {}, {}
        self.initialize(parent, options)
        self.initialize_scroll()
        self.setIndentation(16)
        self.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.setUniformRowHeights(True)
        self.header().setSectionsMovable(False)
        self.itemSelectionChanged.connect(lambda: self.event_generate("<<TreeviewSelect>>"))
        for signal, event in ((self.itemExpanded, "<<TreeviewOpen>>"), (self.itemCollapsed, "<<TreeviewClose>>")):
            signal.connect(lambda item, name=event: self.event_generate(name, row=self._id(item)))

    def configure(self, cnf=None, **options):
        if isinstance(cnf, str):
            return self.cget(cnf)
        super().configure(cnf, **options)
        opts = (cnf or {}) | options
        if "columns" in opts or "show" in opts or not self.rows:
            show = self.cget("show") or "tree headings"
            self.tree_column = "tree" in show
            self.names = (("#0",) if self.tree_column else ()) + tuple(self.cget("columns") or ())
            self.setColumnCount(max(1, len(self.names)))
            self.setHeaderHidden("headings" not in show)
            self.setRootIsDecorated(self.tree_column)
        if "selectmode" in opts:
            self.setSelectionMode({"none": W.QAbstractItemView.NoSelection,
                                   "extended": W.QAbstractItemView.ExtendedSelection}.get(opts["selectmode"],
                                                                                         W.QAbstractItemView.SingleSelection))
        if "displaycolumns" in opts:
            displayed = tuple(opts["displaycolumns"])
            for i, name in enumerate(self.names):
                self.setColumnHidden(i, name != "#0" and name not in displayed and "#all" not in displayed)

    def sizeHint(self):
        height = int(self.cget("height") or 10) * self.row_height()
        return C.QSize(sum(self.widths.values()) or 170, height + (self.header().sizeHint().height() if not self.isHeaderHidden() else 0) + 2)

    def row_height(self):
        return {"CheckList.Treeview": 36, "Portal.Treeview": 40, "Paged.Portal.Treeview": 32}.get(self.cget("style"), 29)

    def _col(self, name):
        name = str(name)
        if name in self.names:
            return self.names.index(name)
        return int(name.lstrip("#")) - (not self.tree_column)

    def heading(self, name, option=None, **options):
        values = self.headings.setdefault(name, {})
        values.update(options)
        if "text" in options:
            self.headerItem().setText(self._col(name), options["text"])
        return values.get(option, "") if option else values

    def column(self, name, option=None, **options):
        col = self._col(name)
        values = self.column_options.setdefault(name, {"minwidth": 20, "stretch": True, "anchor": "w"})
        values.update(options)
        if "width" in options:
            self.widths[name] = int(options["width"])
            self.setColumnWidth(col, self.widths[name])
        if "stretch" in options:
            self.header().setStretchLastSection(False)
            self.header().setSectionResizeMode(col, W.QHeaderView.Stretch if options["stretch"] else W.QHeaderView.Interactive)
        values["width"] = self.columnWidth(col)
        return values.get(option, "") if option else dict(values)

    def _item(self, iid):
        return self.rows[str(iid)]

    def _id(self, item):
        return item.data(0, Qt.UserRole) if item and item is not self.invisibleRootItem() else ""

    def _parent(self, iid):
        return self._item(iid) if iid else self.invisibleRootItem()

    def exists(self, iid):
        return str(iid) in self.rows

    def insert(self, parent, index, iid=None, **options):
        iid = str(next(_ids)) if iid is None else str(iid)
        existing = self._parent(parent)
        item = W.QTreeWidgetItem()
        item.setSizeHint(0, C.QSize(0, self.row_height()))
        item.setData(0, Qt.UserRole, iid)
        existing.insertChild(existing.childCount() if index == "end" else int(index), item)
        self.rows[iid] = item
        self.item(iid, **options)
        return iid

    def get_children(self, parent=""):
        item = self._parent(parent)
        return tuple(self._id(item.child(index)) for index in range(item.childCount()))

    def parent(self, iid):
        return self._id(self._item(iid).parent())

    def index(self, iid):
        return self._parent(self.parent(iid)).indexOfChild(self._item(iid))

    def move(self, iid, parent, index):
        item = self._item(iid)
        old, new = self._parent(self.parent(iid)), self._parent(parent)
        old.takeChild(old.indexOfChild(item))
        new.insertChild(new.childCount() if index == "end" else int(index), item)

    def delete(self, *iids):
        with C.QSignalBlocker(self):
            for iid in iids:
                if self.exists(iid):
                    item = self._item(iid)
                    for child in self.get_children(iid):
                        self.delete(child)
                    self._parent(self.parent(iid)).removeChild(item)
                    del self.rows[str(iid)]

    def item(self, iid, option=None, **options):
        item = self._item(iid)
        values = item.data(0, Qt.UserRole + 1) or {"text": "", "values": (), "tags": (), "image": ""}
        values.update(options)
        if options:
            item.setData(0, Qt.UserRole + 1, values)
            if self.tree_column:
                item.setText(0, str(values["text"]))
            for index, value in enumerate(values["values"]):
                item.setText(index + self.tree_column, str(value))
            item.setIcon(0, G.QIcon(values["image"]) if isinstance(values["image"], G.QPixmap) else G.QIcon())
            if "open" in options:
                item.setExpanded(bool(options["open"]))
            if "tags" in options:
                style = {}
                for tag in values["tags"]:
                    style.update(self.tags.get(tag, {}))
                for col in range(self.columnCount()):
                    for name, setter in (("background", item.setBackground), ("foreground", item.setForeground)):
                        setter(col, G.QBrush(G.QColor(style[name])) if style.get(name) else G.QBrush())
                    item.setFont(col, qfont(style["font"]) if style.get("font") else self.font())
        if option == "open":
            return item.isExpanded()
        return values.get(option, "") if option else {**values, "open": item.isExpanded()}

    itemconfigure = item

    def tag_configure(self, name, **options):
        self.tags.setdefault(name, {}).update(options)

    def selection(self):
        return tuple(self._id(item) for item in self.selectedItems())

    def selection_set(self, iids, *others):
        if isinstance(iids, str):
            iids = (iids,)
        iids = tuple(iids) + others
        with C.QSignalBlocker(self):
            self.clearSelection()
            for iid in iids:
                if self.exists(iid):
                    self._item(iid).setSelected(True)
        self.event_generate("<<TreeviewSelect>>")

    def selection_remove(self, *iids):
        for iid in iids:
            if self.exists(iid):
                self._item(iid).setSelected(False)

    def focus(self, iid=None):
        if iid is not None:
            self.setCurrentItem(self._item(iid), 0, C.QItemSelectionModel.NoUpdate)
        return self._id(self.currentItem())

    def see(self, iid):
        item = self._item(iid)
        ancestor = item.parent()
        while ancestor is not None:
            ancestor.setExpanded(True)
            ancestor = ancestor.parent()
        self.scrollToItem(item)

    def identify_row(self, y):
        return self._id(self.itemAt(C.QPoint(1, self._viewport_y(y))))

    def _viewport_y(self, y):
        # 事件来自列表视口，外部传入的位置以列表左上角为起点。
        return int(y) - self.viewport().y()

    def identify_column(self, x):
        col = self.columnAt(int(x) - self.viewport().x())
        if col < 0:
            return ""
        hidden = sum(self.isColumnHidden(previous) for previous in range(col))
        return f"#{col - hidden + (not self.tree_column)}"

    def identify_region(self, x, y):
        if not self.isHeaderHidden() and y < self.viewport().y():
            return "heading"
        if not self.identify_row(y):
            return "nothing"
        return "tree" if self.tree_column and self.identify_column(x) == "#0" else "cell"

    def identify_element(self, x, y):
        if self.identify_region(x, y) != "tree":
            return "text"
        item = self._item(self.identify_row(y))
        rect = self.visualItemRect(item)
        return "Treeitem.indicator" if item.childCount() and x <= rect.left() else "text"

    def bbox(self, iid, column=None):
        rect = self.visualItemRect(self._item(iid))
        if not rect.isValid():
            return ""
        if column is not None:
            col = self._col(column)
            rect.setX(self.columnViewportPosition(col))
            rect.setWidth(self.columnWidth(col))
        rect.translate(self.viewport().pos())
        return rect.getRect()

    def set(self, iid, column=None, value=None):
        values = list(self.item(iid, "values"))
        if column is None:
            return dict(zip(self.cget("columns"), values))
        index = self._col(column) - self.tree_column
        if value is None:
            return values[index] if index < len(values) else ""
        values.extend([""] * (index + 1 - len(values)))
        values[index] = value
        self.item(iid, values=values)


class Notebook(Widget, W.QTabWidget):
    """以页面对象标识标签页。"""

    control_kind = "TNotebook"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.pages = {}
        self.initialize(parent, options)
        self.tabBar().installEventFilter(self._filter)
        self.currentChanged.connect(lambda _: self.event_generate("<<NotebookTabChanged>>"))

    def add(self, child, **options):
        if (index := self.indexOf(child)) >= 0:
            self.setTabVisible(index, True)
            return
        self.pages[str(child)] = child
        self.addTab(child, options.get("text", ""))
        child._manager = "notebook"

    def tabs(self):
        return tuple(str(self.widget(index)) for index in range(self.count()))

    def index(self, tab):
        if tab == "end":
            return self.count()
        if isinstance(tab, int):
            return tab
        if isinstance(tab, W.QWidget):
            return self.indexOf(tab)
        if tab.startswith("@"):
            x, y = map(int, tab[1:].split(","))
            return self.tabBar().tabAt(C.QPoint(x, y))
        page = self.pages.get(str(tab))
        return self.indexOf(page) if page is not None else -1

    def select(self, tab=None):
        if tab is not None:
            self.setCurrentIndex(self.index(tab))
        return str(self.currentWidget()) if self.currentWidget() else ""

    def tab(self, tab, option=None, **options):
        index = self.index(tab)
        if "text" in options:
            self.setTabText(index, options["text"])
        if "state" in options:
            self.setTabEnabled(index, options["state"] != "disabled")
        values = {"text": self.tabText(index), "state": "normal" if self.isTabEnabled(index) else "disabled"}
        return values.get(option, "") if option else values

    def forget(self, tab):
        index = self.index(tab)
        child = self.widget(index)
        self.removeTab(index)
        self.pages.pop(str(child), None)

    def identify(self, x, y):
        bar = self.tabBar()
        index = bar.tabAt(C.QPoint(x, y))
        for side in (W.QTabBar.LeftSide, W.QTabBar.RightSide):
            button = bar.tabButton(index, side)
            if button is not None and button.geometry().contains(x, y):
                return "close"
        return ""


class Listbox(Widget, ScrollArea, W.QListWidget):
    control_kind = "Listbox"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.initialize(parent, options)
        self.initialize_scroll()
        self.itemSelectionChanged.connect(lambda: self.event_generate("<<ListboxSelect>>"))

    def sizeHint(self):
        return C.QSize(int(self.cget("width") or 18) * 8, int(self.cget("height") or 10) * 21 + 2)

    def insert(self, index, *values):
        for offset, value in enumerate(values):
            self.insertItem(self.count() if index == "end" else int(index) + offset, str(value))

    def delete(self, first, last=None):
        last = self.count() - 1 if last == "end" else int(last if last is not None else first)
        for index in range(last, int(first) - 1, -1):
            self.takeItem(index)

    def curselection(self):
        return tuple(sorted(self.row(item) for item in self.selectedItems()))

    def get(self, index):
        return self.item(int(index)).text()

    def nearest(self, y):
        item = self.itemAt(0, y)
        return self.row(item) if item else max(0, self.count() - 1)

    def selection_set(self, index):
        self.setCurrentRow(int(index))

    def selection_clear(self, *_):
        self.clearSelection()

    def see(self, index):
        self.scrollToItem(self.item(int(index)))


class Canvas(Widget, ScrollArea, W.QGraphicsView):
    """用 Qt 图元绘制控件预览，滚动区域可容纳普通控件。"""

    control_kind = "Canvas"

    def __init__(self, parent, **options):
        super().__init__(parent)
        self.graphics = W.QGraphicsScene(self)
        self.setScene(self.graphics)
        self.graphics.setItemIndexMethod(W.QGraphicsScene.NoIndex)
        self.shapes = {}
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setFrameShape(W.QFrame.NoFrame)
        self.initialize(parent, options)
        self.initialize_scroll()

    def sizeHint(self):
        return C.QSize(32, 32)

    def configure(self, cnf=None, **options):
        if isinstance(cnf, str):
            return self.cget(cnf)
        super().configure(cnf, **options)
        opts = (cnf or {}) | options
        if color := opts.get("bg", opts.get("background")):
            self.setBackgroundBrush(G.QColor(color))
        if region := opts.get("scrollregion"):
            l, t, r, b = region
            self.setSceneRect(l, t, max(0, r - l), max(0, b - t))
        if opts.get("yscrollincrement"):
            self.verticalScrollBar().setSingleStep(opts["yscrollincrement"])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.cget("scrollregion"):
            self.setSceneRect(0, 0, self.viewport().width(), self.viewport().height())
        self.report_scroll("y")
        self.report_scroll("x")

    def _record(self, item, options, point=None):
        identifier = next(_ids)
        tags = options.get("tags", ())
        self.shapes[identifier] = (item, (tags,) if isinstance(tags, str) else tuple(tags))
        item.setData(0, identifier)
        if options.get("state") == "hidden":
            item.hide()
        if point is not None:
            self._position(item, point, options.get("anchor", "center"))
        return identifier

    def _position(self, item, point, anchor):
        rect = item.boundingRect()
        flags = alignment(anchor)
        item.setData(1, (point, anchor))
        item.setPos(point[0] - (0 if flags & Qt.AlignLeft else rect.width() if flags & Qt.AlignRight else rect.width() / 2),
                    point[1] - (0 if flags & Qt.AlignTop else rect.height() if flags & Qt.AlignBottom else rect.height() / 2))

    def _pen(self, fill, options):
        if not fill:
            return G.QPen(Qt.NoPen)
        pen = G.QPen(G.QColor(fill))
        pen.setWidthF(float(options.get("width", 1)))
        if options.get("dash"):
            pen.setStyle(Qt.DashLine)
        return pen

    def create_rectangle(self, x1, y1, x2, y2, **options):
        item = self.graphics.addRect(x1, y1, x2 - x1, y2 - y1, self._pen(options.get("outline", ""), options),
                                     G.QBrush(G.QColor(options["fill"])) if options.get("fill") else G.QBrush())
        return self._record(item, options)

    def create_line(self, *coordinates, **options):
        path = G.QPainterPath(C.QPointF(*coordinates[:2]))
        for x, y in zip(coordinates[2::2], coordinates[3::2]):
            path.lineTo(x, y)
        return self._record(self.graphics.addPath(path, self._pen(options.get("fill", "black"), options)), options)

    def create_text(self, x, y, **options):
        item = self.graphics.addText(str(options.get("text", "")), qfont(options["font"]) if "font" in options else self.font())
        item.document().setDocumentMargin(0)
        item.setDefaultTextColor(G.QColor(options.get("fill", "black")))
        if options.get("width"):
            item.setTextWidth(options["width"])
        return self._record(item, options, (x, y))

    def create_image(self, x, y, **options):
        item = self.graphics.addPixmap(picture(options.get("image")))
        return self._record(item, options, (x, y))

    def create_window(self, x, y, window, **options):
        window.setParent(None)
        window._manager = "canvas"
        item = self.graphics.addWidget(window)
        window.setVisible(True)
        return self._record(item, options, (x, y))

    def _items(self, tag):
        if tag == "current":
            point = self.viewport().mapFromGlobal(G.QCursor.pos())
            item = self.itemAt(point)
            return [item] if item is not None and item.data(0) in self.shapes else []
        return [item for identifier, (item, tags) in self.shapes.items() if tag == "all" or tag == identifier or tag in tags]

    def tags_at(self, x, y):
        point = C.QPoint(int(x), int(y)) - self.viewport().pos()
        item = self.itemAt(point)
        if item is None:
            return ()
        entry = self.shapes.get(item.data(0))
        return entry[1] if entry is not None else ()

    def itemconfigure(self, tag, **options):
        for item in self._items(tag):
            if isinstance(item, W.QGraphicsProxyWidget):
                widget = item.widget()
                width = options.get("width", max(widget.width(), widget.winfo_reqwidth()))
                height = options.get("height", widget.winfo_reqheight())
                item.resize(width, height)
                widget.setMinimumWidth(width)
            if "state" in options:
                item.setVisible(options["state"] != "hidden")
            if "image" in options and isinstance(item, W.QGraphicsPixmapItem):
                item.setPixmap(picture(options["image"]))
                if point := item.data(1):
                    self._position(item, *point)
            if "fill" in options and isinstance(item, W.QGraphicsRectItem):
                item.setBrush(G.QColor(options["fill"]))
            if "text" in options and isinstance(item, W.QGraphicsTextItem):
                item.setPlainText(str(options["text"]))

    def coords(self, tag, *values):
        for item in self._items(tag):
            if values and isinstance(item, W.QGraphicsRectItem):
                x1, y1, x2, y2 = values
                item.setRect(x1, y1, x2 - x1, y2 - y1)
            elif values:
                self._position(item, values, item.data(1)[1])

    itemconfig = itemconfigure

    def bbox(self, tag):
        combined = C.QRectF()
        for item in self._items(tag):
            combined = combined.united(item.sceneBoundingRect())
        return round(combined.left()), round(combined.top()), round(combined.right()), round(combined.bottom())

    def gettags(self, tag):
        items = self._items(tag)
        return self.shapes[items[0].data(0)][1] if items else ()

    def delete(self, *tags):
        for tag in tags:
            for item in self._items(tag):
                self.shapes.pop(item.data(0), None)
                self.graphics.removeItem(item)

    def move(self, tag, x, y):
        for item in self._items(tag):
            item.moveBy(x, y)

    def canvasx(self, x):
        return self.mapToScene(int(x), 0).x()

    def canvasy(self, y):
        return self.mapToScene(0, int(y)).y()

