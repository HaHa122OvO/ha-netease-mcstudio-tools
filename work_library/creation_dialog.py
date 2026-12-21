"作品库新建地图和附加包的表单。"
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import themed
from pathlib import Path

from bedrock_ui.dialogs import CenteredDialog, filedialog
from bedrock_ui.widgets import button, dropdown, text_input
from work_library.project_creation import int_values, work_name


class CreationDialog(CenteredDialog):
    def __init__(self, library):
        super().__init__(library.window, "新建作品")
        self.library = library
        self.geometry("520x475")
        form = themed.Frame(self, padding=16)
        form.pack(fill="both", expand=True)
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)

        def field(label, row, column, widget, span=1):
            themed.Label(form, text=label).grid(row=row, column=column, columnspan=span, sticky="w", padx=4)
            widget.grid(row=row + 1, column=column, columnspan=span, sticky="ew", padx=4, pady=(3, 9))
            return widget

        self.kind = field("作品类型", 0, 0, dropdown(form, values=("地图", "附加包")))
        self.name = field("作品名称", 0, 1, text_input(form))
        self.mode = field("游戏模式", 2, 0, dropdown(form, values=("生存", "创造", "冒险")))
        self.world = field("世界类型", 2, 1, dropdown(form, values=("无限", "超平坦")))
        self.namespace = field("命名空间（可留空）", 4, 0, text_input(form))
        self.seed = field("世界种子（可留空）", 4, 1, text_input(form))
        self.width_input = field("东西区块数", 6, 0, text_input(form))
        self.depth_input = field("南北区块数", 6, 1, text_input(form))
        positions = themed.Frame(form)
        self.spawn = [text_input(positions, width=11) for _ in range(3)]
        for axis, entry in zip("XYZ", self.spawn):
            themed.Label(positions, text=axis).pack(side="left", padx=(2, 4))
            entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        field("出生点（X、Y、Z 全空时使用默认值）", 8, 0, positions, 2)
        self.hint = themed.Label(form, wraplength=460)
        self.hint.grid(row=11, column=0, columnspan=2, sticky="w", padx=4, pady=(4, 0))
        actions = themed.Frame(form)
        actions.grid(row=12, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        button(actions, "取消", self.dismiss).pack(side="right")
        button(actions, "创建并编辑", lambda: self.submit(True), style="Action.TButton").pack(side="right", padx=6)
        button(actions, "仅创建", lambda: self.submit(False)).pack(side="right")

        self.kind.current(1 if library.kind == "附加包" else 0)
        self.mode.current(1)
        self.world.current(0)
        for entry in (self.width_input, self.depth_input):
            entry.insert(0, "20")
        self.name.insert(0, f"空白{self.kind.get()}")
        self.kind.bind("<<ComboboxSelected>>", self.switch_name)
        self.bind("<Escape>", lambda _: self.dismiss())
        self.show()
        self.name.focus_set()

    def switch_name(self, _event):
        if self.name.get() in ("空白地图", "空白附加包", ""):
            self.name.delete(0, "end")
            self.name.insert(0, f"空白{self.kind.get()}")

    def submit(self, edit):
        try:
            name = work_name(self.name.get())
            kind = "map" if self.kind.current() == 0 else "addon"
            counts = int_values([int(self.width_input.get()), int(self.depth_input.get())], 2, 20, "区块数")
            position = [entry.get().strip() for entry in self.spawn]
            spawn = int_values([int(value) for value in position], 3, -2147483648, "出生点") if any(position) else None
        except ValueError as error:
            self.hint.configure(text="区块数和出生点请输入整数" if "invalid literal" in str(error) else str(error))
            return
        options = {"namespace": self.namespace.get().strip(), "game_type": self.mode.current(),
                   "world_type": self.world.current() + 1, "seed": self.seed.get(), "spawn": spawn,
                   "block_counts": counts}
        self.dismiss(lambda: self.library.create_work(kind, name, options, edit))


class ImportProjectDialog(CenteredDialog):
    def __init__(self, library):
        super().__init__(library.window, "本地导入")
        self.library = library
        self.geometry("530x285")
        form = themed.Frame(self, padding=16)
        form.pack(fill="both", expand=True)
        themed.Label(form, text="作品类型").pack(anchor="w")
        self.kind = dropdown(form, values=("地图", "附加包"))
        self.kind.current(0 if library.kind == "地图" else 1)
        self.kind.pack(fill="x", pady=(3, 8))
        themed.Label(form, text="作品名称（留空时沿用来源名称）").pack(anchor="w")
        self.name = text_input(form)
        self.name.pack(fill="x", pady=(3, 8))
        themed.Label(form, text="本地来源").pack(anchor="w")
        row = themed.Frame(form)
        row.pack(fill="x", pady=(3, 8))
        self.path = widgets.StringVar(master=self)
        text_input(row, textvariable=self.path).pack(side="left", fill="x", expand=True)
        button(row, "选文件", self.pick_file).pack(side="left", padx=5)
        button(row, "选文件夹", self.pick_folder).pack(side="left")
        self.hint = themed.Label(form, wraplength=450)
        self.hint.pack(anchor="w")
        button(form, "导入", self.submit, style="Action.TButton").pack(side="right")
        button(form, "取消", self.dismiss).pack(side="right", padx=5)
        self.bind("<Escape>", lambda _: self.dismiss())
        self.show()

    def pick_file(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("基岩版作品", "*.zip *.mcworld *.mcaddon *.mcpack")])
        if path:
            self.path.set(path)

    def pick_folder(self):
        path = filedialog.askdirectory(parent=self)
        if path:
            self.path.set(path)

    def submit(self):
        path = Path(self.path.get().strip())
        if not path.is_absolute() or not path.exists():
            self.hint.configure(text="请选择本机文件或文件夹")
            return
        kind = "map" if self.kind.current() == 0 else "addon"
        name = self.name.get().strip() or None
        self.dismiss(lambda: self.library.import_work(kind, path, name))
