"""作品编辑器中的实体模型预览和网易方块转换。"""

from pathlib import Path
from queue import Empty, Queue
from re import sub
from threading import Thread

from PIL import Image

from bedrock_ui.dialogs import filedialog
from bedrock_ui.qt_api import pil_pixmap, ui as widgets
from bedrock_ui.qt_core import Qt
from bedrock_ui.theme import CARD, FIELD, INK, MUTED
from bedrock_ui.widgets import button, checkbox, dropdown, text_input
from desktop_tools.blockbench.operations import output_lock
from desktop_tools.model_tools import invoke
from desktop_tools.structure_images import image_bytes, save_png
from structure_preview.models import ModelCatalog
from structure_preview.scene import GAME_ROOT, json_file
from .documents import linked
from .editor import EditorDialog


MODEL_ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError, ImportError,
                Image.DecompressionBombError)


def preview_inputs(assets, resource_packs, record, description):
    """解析静态几何和贴图，优先使用当前实体所在的资源包。"""
    from desktop_tools.blockbench.model_renderer import _geometry

    controllers = {}
    for name in description.get("render_controllers", ()):
        if isinstance(name, str) and (path := assets.definition_path("render_controllers", name, record.pack)):
            value = json_file(path).get("render_controllers", {}).get(name)
            if isinstance(value, dict):
                controllers[name] = value
                break
    entity = ModelCatalog(clients={record.identifier: description}, controllers=controllers).describe(record.identifier)
    geometry_name = entity["geometry"]
    path = assets.definition_path("geometry", geometry_name, record.pack) if isinstance(geometry_name, str) else None
    if path is None:
        raise ValueError(f"找不到实体几何 · {geometry_name or '未配置'}")
    geometry = _geometry(json_file(path), geometry_name)
    name = entity["texture"]
    texture = Path(name.replace("\\", "/")) if isinstance(name, str) and name else None
    if not texture or texture.is_absolute() or ".." in texture.parts or ":" in str(texture):
        raise ValueError("实体的纹理路径无效")
    packs = dict.fromkeys((record.pack, *resource_packs, GAME_ROOT / "vanilla_netease",
                           GAME_ROOT / "vanilla", GAME_ROOT / "vanilla_base"))
    suffixes = ("",) if texture.suffix.lower() in {".png", ".tga", ".jpg", ".jpeg"} else (".png", ".tga", ".jpg", ".jpeg")
    for pack in packs:
        for suffix in suffixes:
            path = pack / (str(texture) + suffix)
            if path.is_file() and not linked(path) and path.resolve().is_relative_to(pack.resolve()):
                with Image.open(path) as image:
                    art = image.convert("RGBA")
                return geometry, art, f"{entity['geometry']} · {name}", path
    raise ValueError(f"找不到实体贴图 · {name or '未配置'}")


class EntityModelPreview(EditorDialog):
    """后台准备模型，交互时更新相机。"""

    def __init__(self, owner, record, description, resource_packs):
        super().__init__(owner, f"实体模型预览 · {record.identifier}")
        self.identifier = record.identifier
        self.input_source = owner.assets, resource_packs, record, description
        self.yaw, self.pitch, self.zoom = 28, 14, 1.0
        self.requested = 0
        self.rendering = False
        self.exporting = False
        self.model = self.image = self.pointer = None
        self.results = Queue()
        self.status = widgets.StringVar(self, "正在读取模型和贴图…")
        panel = widgets.Frame(self, bg=CARD, padx=10, pady=8)
        self.panel = panel
        panel.pack(fill="both", expand=True)
        bar = widgets.Frame(panel, bg=CARD)
        bar.pack(fill="x", pady=(0, 5))
        widgets.Label(bar, text="拖动旋转 · 滚轮缩放", bg=CARD, fg=MUTED).pack(side="left")
        self.export_button = button(bar, "导出 PNG…", self.export_png, state="disabled")
        self.export_button.pack(side="right", padx=(5, 0))
        button(bar, "重置视角", self.reset).pack(side="right")
        footer = widgets.Label(panel, textvariable=self.status, bg=CARD, fg=INK, anchor="w", wraplength=630)
        footer.pack(side="bottom", fill="x", pady=(5, 0))
        self.opengl_view = None
        try:
            from .model_viewport import ModelViewport

            self.opengl_view = ModelViewport(panel)
            self.opengl_view.failed.connect(self.use_software, Qt.QueuedConnection)
        except (ImportError, OSError):
            pass
        self.set_canvas(self.opengl_view or self.create_software_canvas())
        self.geometry("800x650")
        self.show()
        self.after_idle(self.start_preview)

    def create_software_canvas(self):
        canvas = widgets.Canvas(self.panel, bg=FIELD, highlightthickness=0)
        canvas.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        canvas.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        return canvas

    def set_canvas(self, canvas):
        self.canvas = canvas
        canvas.pack(fill="both", expand=True)
        canvas.bind("<Configure>", self.paint_image)
        canvas.bind("<ButtonPress-1>", self.begin_drag)
        canvas.bind("<B1-Motion>", self.drag)
        canvas.bind("<ButtonRelease-1>", self.end_drag)
        canvas.bind("<MouseWheel>", self.wheel)

    def start_preview(self):
        if self.canvas is self.opengl_view and not (self.opengl_view.isValid() and self.opengl_view.ready):
            self.use_software()
        elif not self.requested:
            self.request_frame()

    def use_software(self):
        if self.canvas is not self.opengl_view or self.dismissing:
            return
        self.canvas.destroy()
        self.set_canvas(self.create_software_canvas())
        self.request_frame()

    def begin_drag(self, event):
        self.pointer = event.x, event.y
        return "break"

    def drag(self, event):
        if self.pointer is not None:
            x, y = self.pointer
            self.pointer = event.x, event.y
            self.yaw = (self.yaw + (event.x - x) * 0.65) % 360
            self.pitch = max(-85, min(85, self.pitch + (event.y - y) * 0.45))
            self.request_frame()
        return "break"

    def end_drag(self, _event):
        self.pointer = None
        return "break"

    def wheel(self, event):
        self.zoom = max(0.25, min(4.0, self.zoom * 1.15 ** (event.delta / 120)))
        self.paint_image()
        return "break"

    def reset(self):
        self.yaw, self.pitch, self.zoom = 28, 14, 1.0
        self.paint_image()
        self.request_frame()

    def request_frame(self):
        self.requested += 1
        if self.canvas is self.opengl_view and self.opengl_view.mesh is not None:
            self.opengl_view.set_camera(self.yaw, self.pitch, self.zoom)
        elif not self.rendering:
            self.render_frame()

    def render_frame(self):
        self.rendering = True
        revision, yaw, pitch = self.requested, self.yaw, self.pitch
        model, input_source, results = self.model, self.input_source, self.results
        accelerated = self.canvas is self.opengl_view

        def work():
            try:
                from desktop_tools.blockbench.model_renderer import render_model

                loaded = model or preview_inputs(*input_source)
                geometry, texture, _, _ = loaded
                if accelerated:
                    from .model_viewport import preview_mesh
                    frame = preview_mesh(geometry, texture)
                else:
                    frame = render_model(geometry, [texture], yaw=yaw, pitch=pitch, size=384, aa=1, padding=0.1)
                results.put((loaded, frame, ""))
            except MODEL_ERRORS as error:
                results.put((model, None, str(error)))

        Thread(target=work, daemon=True).start()
        self.after(20, self.receive_frame, revision, accelerated)

    def receive_frame(self, revision, accelerated):
        try:
            self.model, frame, error = self.results.get_nowait()
        except Empty:
            self.after(20, self.receive_frame, revision, accelerated)
            return
        self.rendering = False
        if accelerated and self.canvas is not self.opengl_view:
            self.render_frame()
            return
        if frame is not None:
            if not self.exporting:
                self.export_button.configure(state="normal")
            if accelerated:
                self.opengl_view.set_model(frame, self.model[1])
                self.status.set(self.model[2] + " · OpenGL")
                self.paint_image()
                return
            if self.image is None and not self.exporting:
                self.status.set(self.model[2] + " · 软件渲染")
            self.image = pil_pixmap(frame)
            self.paint_image()
        elif revision == self.requested:
            self.status.set(error)
        if revision != self.requested:
            self.render_frame()

    def export_png(self):
        """导出当前朝向的透明 PNG，后台绘制并保存。"""
        if self.model is None or self.exporting:
            return
        stem = sub(r"[^\w.-]+", "_", self.identifier).strip(".") or "实体"
        filename = filedialog.asksaveasfilename(parent=self, title="导出实体模型 PNG",
                                               initialfile=stem + ".png", defaultextension=".png",
                                               filetypes=(("PNG 图片", "*.png"),))
        if not filename:
            return
        target = Path(filename)
        if target.suffix.lower() != ".png":
            self.status.set("导出失败 · 文件名需以 .png 结尾")
            return
        geometry, texture, _, source_texture = self.model
        yaw, pitch = self.yaw, self.pitch
        self.exporting = True
        self.export_button.configure(state="disabled")
        self.status.set("正在导出实体模型 PNG…")
        result = Queue()

        def work():
            try:
                from desktop_tools.blockbench.model_renderer import render_model

                if target.resolve() == source_texture.resolve():
                    raise ValueError("请为输出选择不同于原贴图的文件")
                with output_lock(target):
                    image = render_model(geometry, [texture], yaw=yaw, pitch=pitch, size=1024, accelerate=True)
                    save_png(filename, image_bytes(image), overwrite=True)
            except (*MODEL_ERRORS, MemoryError) as error:
                result.put(f"导出失败 · {error}")
            else:
                result.put(f"已导出 · {filename}")

        Thread(target=work, daemon=True).start()
        self.after(25, self.receive_export, result)

    def receive_export(self, result):
        try:
            status = result.get_nowait()
        except Empty:
            self.after(25, self.receive_export, result)
            return
        self.exporting = False
        self.export_button.configure(state="normal")
        self.status.set(status)

    def paint_image(self, _event=None):
        if self.canvas is self.opengl_view:
            self.opengl_view.set_camera(self.yaw, self.pitch, self.zoom)
            return
        width, height = self.canvas.viewport().width(), self.canvas.viewport().height()
        self.canvas.setSceneRect(0, 0, width, height)
        self.canvas.delete("all")
        if self.image is not None:
            size = max(1, round(min(width, height) * self.zoom))
            pixmap = self.image.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.canvas.create_image(width / 2, height / 2, image=pixmap)


class NeteaseBlockConversion(EditorDialog):
    """选择模型和当前作品的目标资源包，后台执行转换。"""

    def __init__(self, owner, packs):
        super().__init__(owner, "网易方块转换")
        self.project_editor = owner
        root = Path(owner.project.folder).resolve()
        self.packs = {pack.relative_to(root).as_posix(): pack for pack in packs}
        self.source = widgets.StringVar(self)
        self.identifier = widgets.StringVar(self)
        self.status = widgets.StringVar(self)
        self.overwrite = widgets.BooleanVar(self)
        self.textures = ()
        self.texture_hint = widgets.StringVar(self, "使用内嵌或同目录贴图")
        self.results = Queue()
        self.busy = False
        self.close_action = self.close_when_idle
        body = widgets.Frame(self, bg=CARD, padx=12, pady=10)
        body.pack(fill="both", expand=True)
        widgets.Label(body, text="BBModel 模型", bg=CARD, anchor="w").pack(fill="x")
        row = widgets.Frame(body, bg=CARD)
        row.pack(fill="x", pady=(4, 8))
        button(row, "选择模型…", self.choose_source).pack(side="right", padx=(5, 0))
        text_input(row, textvariable=self.source).pack(side="left", fill="x", expand=True)
        widgets.Label(body, text="目标资源包", bg=CARD, anchor="w").pack(fill="x")
        self.pack_picker = dropdown(body, values=tuple(self.packs))
        self.pack_picker.current(0)
        self.pack_picker.pack(fill="x", pady=(4, 8))
        widgets.Label(body, text="方块标识符", bg=CARD, anchor="w").pack(fill="x")
        text_input(body, textvariable=self.identifier).pack(fill="x", pady=(4, 8))
        row = widgets.Frame(body, bg=CARD)
        row.pack(fill="x")
        button(row, "指定贴图…", self.choose_textures).pack(side="left")
        button(row, "清除", self.clear_textures, style="Icon.TButton").pack(side="left", padx=4)
        widgets.Label(row, textvariable=self.texture_hint, bg=CARD, fg=MUTED).pack(side="left")
        checkbox(body, "允许覆盖同名模型和贴图", self.overwrite).pack(anchor="w", pady=4)
        widgets.Label(body, textvariable=self.status, wraplength=500, bg=CARD, fg=INK, anchor="w").pack(fill="x")
        footer = widgets.Frame(body, bg=CARD)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        button(footer, "关闭", self.close_when_idle).pack(side="right")
        self.submit_button = button(footer, "转换", self.convert, style="Action.TButton")
        self.submit_button.pack(side="right", padx=(0, 5))
        self.geometry("570x450")
        self.show()

    def choose_source(self):
        if self.busy:
            return
        filename = filedialog.askopenfilename(parent=self, title="选择 Blockbench 模型",
                                               initialdir=str(self.project_editor.project.folder),
                                               filetypes=(("Blockbench 模型", "*.bbmodel"),))
        if filename:
            self.source.set(filename)
            if not self.identifier.get().strip():
                name = sub(r"[^a-z0-9_]+", "_", Path(filename).stem.lower()).strip("_") or "model"
                self.identifier.set(f"demo:{name}")

    def choose_textures(self):
        if self.busy:
            return
        files = filedialog.askopenfilenames(parent=self, title="按模型顺序选择贴图",
                                           initialdir=str(Path(self.source.get()).parent),
                                           filetypes=(("PNG 贴图", "*.png"),))
        if files:
            self.textures = tuple(files)
            self.texture_hint.set(f"已选 {len(files)} 张贴图")

    def clear_textures(self):
        if not self.busy:
            self.textures = ()
            self.texture_hint.set("使用内嵌或同目录贴图")

    def close_when_idle(self):
        if not self.busy:
            self.dismiss()

    def convert(self):
        if self.busy:
            return
        model = self.source.get().strip()
        identifier = self.identifier.get().strip()
        pack = self.packs.get(self.pack_picker.get())
        if not model or not identifier or pack is None:
            self.status.set("请选择模型和目标资源包，并填写方块标识符")
            return
        args = {"source": model, "output_dir": str(pack), "identifier": identifier, "overwrite": self.overwrite.get()}
        if self.textures:
            args["textures"] = self.textures
        self.busy = True
        self.status.set("正在转换网易方块模型…")
        self.submit_button.configure(state="disabled")
        results = self.results

        def work():
            try:
                results.put((invoke("convert_netease_block", args), ""))
            except MODEL_ERRORS as error:
                results.put((None, str(error)))

        Thread(target=work, daemon=True).start()
        self.after(25, self.receive_conversion)

    def receive_conversion(self):
        try:
            result, error = self.results.get_nowait()
        except Empty:
            self.after(25, self.receive_conversion)
            return
        self.busy = False
        self.submit_button.configure(state="normal")
        if result is None:
            self.status.set(error)
        else:
            self.status.set(f"已导出 {result['identifier']} · {result['cubes']} 个立方体 · {len(result['textures'])} 张贴图")
            self.project_editor.start_scan()
