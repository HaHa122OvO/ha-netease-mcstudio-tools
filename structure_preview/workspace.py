"作品资源包中的结构浏览、方块拾取和视图导出。"
import json
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from bedrock_ui.qt_api import ui as widgets
from bedrock_ui.qt_api import filedialog, themed

from PIL import Image
from bedrock_ui.qt_api import pil_pixmap

from bedrock_ui.collections import ScrollList
from bedrock_ui.dialogs import CenteredDialog, ask_text, messagebox
from bedrock_ui.skin import PixelMenu
from bedrock_ui.syntax_text import SyntaxText
from bedrock_ui.theme import BG, CARD, FIELD, FONT, INK, MUTED
from bedrock_ui.widgets import button, dropdown, slider, text_input
from desktop_tools.project_file_backup import backup_project_file, list_project_file_backups, restore_project_file
from desktop_tools.structure_images import image_bytes, save_png
from desktop_tools.structure_tools import invoke as run_structure_tool
from json_ui_editor.model import safe_files
from mod_editor.documents import _pack_roots

from .nbt import read_structure
from .snbt import BlockEntitySource, StructureSource
from .source_dialog import StructureSourceDialog
from .scene import DIRECTIONS, create_scene
from .render import VIEWS, render_captures
from .viewport import StructureViewport

FACES = ("东", "西", "顶", "底", "南", "北")
SECTIONS = ("完整结构", "掀屋顶 · Y", "切东侧 · X", "切南侧 · Z")
SECTION_AXES = dict(zip(SECTIONS[1:], (1, 0, 2)))


class StructureEditor(widgets.Frame):
    def __init__(self, owner, project, on_close, show_mode):
        super().__init__(owner, bg=BG)
        self.project = project
        self.folder = Path(project.folder)
        self.on_close = on_close
        self.files, self.rows = (), {}
        self.questions = Queue()
        self.export_results = Queue()
        self.exporting = False
        self.generation = 0
        self.pending = None
        self.loading = False
        self.path = self.scene_path = None
        self.nbt_selection = None
        self.status = widgets.StringVar(self, "正在读取结构目录…")
        self.details = widgets.StringVar(self, "点击模型上的方块查看坐标和材质。")
        self.term = widgets.StringVar(self)
        self.build(project.name, show_mode)
        self.timer = self.after(70, self.poll)
        self.bind("<Destroy>", self.stop, add="+")
        self.submit("files", self.scan)

    def build(self, name, show_mode):
        toolbar = widgets.Frame(self, bg=BG, padx=9, pady=6)
        toolbar.pack(fill="x")
        button(toolbar, "‹ 作品库", self.on_close).pack(side="left", padx=(0, 8))
        for label, mode in (("模组配置", "mod"), ("JSON UI", "ui"), ("结构预览", "structure")):
            button(toolbar, label, lambda mode=mode: show_mode(mode),
                   style="CategorySelected.TButton" if mode == "structure" else "Category.TButton").pack(side="left", padx=2)
        widgets.Label(toolbar, text=name, width=1, anchor="w", bg=BG, fg=INK, font=(FONT, 11)).pack(side="left", fill="x", expand=True, padx=8)
        self.export_sheet = button(toolbar, "导出三视图…", lambda: self.export(True), state="disabled")
        self.export_sheet.pack(side="right", padx=2)
        self.export_image = button(toolbar, "导出当前视角…", lambda: self.export(False), state="disabled")
        self.export_image.pack(side="right", padx=2)
        self.source_button = button(toolbar, "编辑源文件…", self.open_structure_source, state="disabled")
        self.source_button.pack(side="right", padx=2)
        self.tools_button = button(toolbar, "结构工具…", self.open_structure_tools, state="disabled")
        self.tools_button.pack(side="right", padx=2)
        work = widgets.PanedWindow(self, bg=BG, bd=0, sashwidth=7)
        work.pack(fill="both", expand=True, padx=7, pady=4)
        navigator = widgets.Frame(work, bg=CARD)
        center = widgets.Frame(work, bg=FIELD)
        peek = widgets.Frame(work, bg=CARD)
        work.add(navigator, minsize=170, width=248, stretch="never")
        work.add(center, minsize=240, width=580, stretch="always")
        work.add(peek, minsize=165, width=252, stretch="never")

        widgets.Label(navigator, text="行为包结构", bg=CARD, fg=INK, font=(FONT, 11, "bold"), padx=7, anchor="w").pack(fill="x", pady=4)
        text_input(navigator, textvariable=self.term, search=True).pack(fill="x", padx=6, pady=4)
        area = widgets.Frame(navigator, bg=CARD)
        area.pack(fill="both", expand=True, padx=6, pady=4)
        self.tree = themed.Treeview(area, show="tree", selectmode="browse")
        bar = themed.Scrollbar(area, command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.selected_file)
        self.term.trace_add("write", lambda *_: self.render_files())
        backups = themed.Frame(navigator)
        backups.pack(fill="x", padx=6, pady=(0, 5))
        self.backup_button = button(backups, "备份文件", self.backup_selected, state="disabled")
        self.backup_button.pack(side="left", fill="x", expand=True, padx=(0, 3))
        self.restore_button = button(backups, "还原备份…", self.show_backups)
        self.restore_button.pack(side="left", fill="x", expand=True)

        controls = widgets.Frame(center, bg=CARD, padx=5, pady=4)
        controls.pack(fill="x")
        button(controls, "重置", lambda: self.viewport.reset(), style="Icon.TButton").pack(side="left", padx=2)
        for title, (yaw, pitch) in VIEWS:
            button(controls, title, lambda yaw=yaw, pitch=pitch: self.viewport.orientation(yaw, pitch),
                   style="Icon.TButton").pack(side="left", padx=2)
        sections = widgets.Frame(center, bg=CARD, padx=5, pady=4)
        sections.pack(fill="x")
        self.section_mode = dropdown(sections, values=SECTIONS, width=15, state="disabled")
        self.section_mode.current(0)
        self.section_mode.pack(side="left", padx=(0, 5))
        self.section_mode.bind("<<ComboboxSelected>>", self.choose_section)
        self.section_controls = widgets.Frame(sections, bg=CARD)
        widgets.Label(self.section_controls, text="剖切深度", bg=CARD, fg=INK, font=(FONT, 9)).pack(side="left", padx=5)
        self.section_depth = slider(self.section_controls, minimum=1, maximum=1,
                                    command=self.update_section, state="disabled")
        self.section_depth.pack(side="left", fill="x", expand=True, padx=4)
        self.section_status = widgets.Label(self.section_controls, text="", bg=CARD, fg=INK, font=(FONT, 9), width=14)
        self.section_status.pack(side="right")
        self.viewport = StructureViewport(center, self.inspect, self.show_failure)
        self.viewport.pack(fill="both", expand=True)
        widgets.Label(center, text="左键拖动旋转 · 右键拖动平移 · 滚轮缩放 · 单击查看方块",
                 bg=FIELD, fg=MUTED, font=(FONT, 9), padx=4).pack(fill="x")
        widgets.Label(peek, text="方块信息", bg=CARD, fg=INK, font=(FONT, 11, "bold"), padx=7, anchor="w").pack(fill="x", pady=5)
        self.detail_label = widgets.Label(peek, textvariable=self.details, bg=CARD, fg=INK, font=(FONT, 10),
                                     anchor="w", justify="left", padx=7, pady=4)
        self.detail_label.pack(fill="x")
        peek.bind("<Configure>", lambda event: self.detail_label.configure(wraplength=max(85, event.width - 16)))
        self.tiles = widgets.Frame(peek, bg=CARD)
        self.tiles.pack(fill="x", padx=5, pady=5)
        self.nbt_button = button(peek, "编辑方块实体 NBT…", self.show_block_nbt, state="disabled")
        self.nbt_button.pack(fill="x", padx=6, pady=(3, 0))
        self.nbt_hint = widgets.Label(peek, bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w", padx=7)
        self.nbt_hint.pack(fill="x", pady=4)
        widgets.Label(self, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w", padx=8).pack(fill="x", pady=3)

    def scan(self):
        records = []
        for pack, side in _pack_roots(self.folder):
            if side == "behavior_packs":
                records.extend((pack, file) for file in safe_files(pack / "structures", {".mcstructure"}))
        return records

    def submit(self, operation, task):
        self.generation += 1
        request = self.generation
        self.loading = True

        def work():
            try:
                self.questions.put((request, operation, task()))
            except MemoryError:
                self.questions.put((request, "error", "可用内存不足，无法处理此结构"))
            except (OSError, ValueError, RuntimeError, TypeError, OverflowError, EOFError) as error:
                self.questions.put((request, "error", str(error)))

        Thread(target=work, daemon=True).start()

    def render_files(self):
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        matching = self.term.get().strip().casefold()
        packs = {}
        for pack, path in self.files:
            relative = path.relative_to(pack / "structures").as_posix()
            if matching and matching not in relative.casefold():
                continue
            if pack not in packs:
                packs[pack] = self.tree.insert("", "end", text=pack.name, open=True)
            row = self.tree.insert(packs[pack], "end", text=relative)
            self.rows[row] = path
            if path == self.path:
                self.tree.selection_set(row)

    def selected_file(self, _event=None):
        rows = self.tree.selection()
        path = self.rows.get(rows[0]) if rows else None
        if path is None or path == self.path:
            return
        self.path = path
        self.pending = path
        self.backup_button.state(("!disabled",))
        self.section_mode.state(("disabled",))
        self.section_controls.pack_forget()
        self.section_depth.state(("disabled",))
        self.source_button.state(("disabled",))
        self.tools_button.state(("disabled",))
        self.inspect(None)
        self.export_image.state(("disabled",))
        self.export_sheet.state(("disabled",))
        self.status.set(f"正在解析 NBT 和方块材质 · {path.name}")
        if not self.loading:
            self.load_pending()

    def load_pending(self):
        path, self.pending = self.pending, None
        folder = self.folder
        self.submit("scene", lambda: create_scene(read_structure(path), folder, render_custom_models=True))

    def poll(self):
        self.poll_export()
        try:
            generation, operation, result = self.questions.get_nowait()
        except Empty:
            pass
        else:
            if generation == self.generation:
                self.loading = False
                if self.pending is not None:
                    self.load_pending()
                elif operation in ("files", "restored_files"):
                    restored = None
                    if operation == "restored_files":
                        self.files, restored = result
                        self.path = None
                        self.term.set("")
                    else:
                        self.files = result
                    self.render_files()
                    if self.rows:
                        row = next((key for key, path in self.rows.items() if path == restored), next(iter(self.rows)))
                        self.tree.selection_set(row)
                        self.tree.see(row)
                    else:
                        self.status.set("作品行为包没有 .mcstructure 文件")
                elif operation == "scene":
                    try:
                        self.viewport.set_scene(result)
                    except (OSError, ValueError) as error:
                        self.show_failure(str(error))
                    else:
                        self.scene_path = self.path
                        self.section_mode.configure(state="readonly")
                        self.section_mode.current(0)
                        self.choose_section()
                        self.source_button.state(("!disabled",))
                        self.tools_button.state(("!disabled",))
                        size = " × ".join(str(part) for part in result.structure.size)
                        missing = len(result.materials.missing)
                        self.status.set(f"{self.path.name} · {size} · {result.count} 个方块" +
                                        (f" · {missing} 种贴图未解析" if missing else ""))
                        self.update_export_buttons()
                elif operation == "backup":
                    self.status.set(f"已备份 · {result['backup_file']}")
                elif operation == "backup_list":
                    self.open_backup_picker(result)
                elif operation == "restore":
                    restored = self.folder / result["path"]
                    if restored == self.path:
                        if result["action"] == "unchanged":
                            self.status.set("当前结构与备份一致")
                        else:
                            self.reload_saved_structure()
                    else:
                        self.status.set(f"正在打开恢复的结构 · {restored.name}")
                        self.submit("restored_files", lambda: (self.scan(), restored))
                elif operation == "source":
                    self.source_button.state(("!disabled",))
                    dialog = StructureSourceDialog(self.winfo_toplevel(), result, self.reload_saved_structure)
                    dialog.show()
                    dialog.editor.focus_set()
                elif operation == "block_entity":
                    if self.nbt_selection:
                        self.nbt_button.state(("!disabled",))
                    dialog = StructureSourceDialog(
                        self.winfo_toplevel(), result, lambda: self.reload_saved_block(result),
                        title="编辑方块实体 NBT", detail=f"{result.path.name} · {result.block_name} · {result.position} · SNBT")
                    dialog.show()
                    dialog.editor.focus_set()
                elif operation == "tool_result":
                    title, source = result
                    self.status.set(f"{title} · 已完成")
                    self.show_tool_result(title, source)
                elif operation == "transform":
                    if result["changed"]:
                        self.reload_saved_structure()
                    else:
                        self.status.set("结构内容没有变化")
                else:
                    if self.path and self.path == self.scene_path:
                        self.source_button.state(("!disabled",))
                        self.tools_button.state(("!disabled",))
                        if self.nbt_selection:
                            self.nbt_button.state(("!disabled",))
                        self.status.set(result)
                    else:
                        self.show_failure(result)
        self.timer = self.after(70, self.poll)

    def choose_section(self, event=None):
        scene = self.viewport.scene
        axis = SECTION_AXES.get(self.section_mode.get())
        if axis is None or scene is None:
            self.section_controls.pack_forget()
            self.section_depth.state(("disabled",))
            self.section_status.configure(text="")
            self.viewport.set_section()
            return
        extent = scene.structure.size[axis]
        self.section_controls.pack(side="left", fill="x", expand=True)
        self.section_depth.configure(from_=0, to=extent)
        self.section_depth.state(("!disabled",))
        value = max(1, extent // 2)
        self.section_depth.set(value)
        self.update_section(value)

    def update_section(self, value):
        axis = SECTION_AXES.get(self.section_mode.get())
        scene = self.viewport.scene
        if axis is None or scene is None:
            return
        level = round(float(value))
        self.section_status.configure(text=f"{'XYZ'[axis]} < {level} / {scene.structure.size[axis]}")
        self.viewport.set_section(axis, level)

    def backup_selected(self):
        if self.path is not None and not self.loading:
            relative = self.path.relative_to(self.folder).as_posix()
            self.status.set(f"正在备份 · {self.path.name}")
            self.submit("backup", lambda: backup_project_file(self.project, relative))

    def show_backups(self):
        if not self.loading:
            self.status.set("正在查找结构文件备份…")
            self.submit("backup_list", lambda: list_project_file_backups(self.project, limit=500, suffix=".mcstructure"))

    def open_backup_picker(self, result):
        versions = {item["id"]: item for item in result["backups"]}
        owner = self.winfo_toplevel()
        if not versions:
            self.status.set("此作品没有可用的结构文件备份")
            return
        dialog = CenteredDialog(owner, "还原结构文件")
        dialog.geometry("660x375")
        dialog.bind("<Escape>", lambda _: dialog.dismiss())
        panel = themed.Frame(dialog, padding=12)
        panel.pack(fill="both", expand=True)
        listing = ScrollList(panel, (("备份时间", 235), ("文件大小", 92), ("结构文件", 274)))
        listing.pack(fill="both", expand=True)
        for backup_id, item in versions.items():
            listing.table.insert("", "end", iid=backup_id, values=(item["created_at"][:19].replace("T", " ") + " UTC",
                                                                  f"{item['size']:,} B", item["path"]))
        listing.table.selection_set(next(iter(versions)))
        footer = themed.Frame(panel)
        footer.pack(fill="x", pady=(8, 0))

        def restore():
            selected = listing.table.selection()
            if not selected:
                return
            backup_id = selected[0]
            name = versions[backup_id]["path"]
            if messagebox.askyesno("还原结构文件", f"还原 {name}？当前文件如有差异会先备份。", parent=dialog):
                dialog.dismiss(lambda: self.submit("restore", lambda: restore_project_file(self.project, backup_id)))

        button(footer, "还原选中的备份", restore, style="Action.TButton").pack(side="right")
        button(footer, "取消", dialog.dismiss).pack(side="right", padx=(0, 6))
        dialog.show()

    def open_structure_source(self):
        if not self.path or self.path != self.scene_path or self.loading:
            return
        path = self.path
        self.source_button.state(("disabled",))
        self.status.set(f"正在格式化结构 NBT · {path.name}")
        self.submit("source", lambda: StructureSource.open(path, wrap_arrays=True))

    def open_structure_tools(self):
        if self.loading or not self.path or self.path != self.scene_path:
            return
        menu = PixelMenu(self.tools_button)
        for label, tool in (("查看结构信息", "get_structure_info"), ("查看方块调色板", "get_structure_palette"),
                            ("校验结构", "validate_structure"), ("查找方块…", "find_structure_blocks")):
            menu.add_command(label, lambda label=label, tool=tool: self.inspect_structure(label, tool))
        menu.add_separator()
        for label, options in (("旋转 90°", {"rotation": 90}), ("旋转 180°", {"rotation": 180}),
                               ("旋转 270°", {"rotation": 270}), ("沿 X 镜像", {"mirror": "x"}),
                               ("沿 Z 镜像", {"mirror": "z"})):
            menu.add_command(label + "…", lambda label=label, options=options: self.transform_structure(label, options))
        menu.popup(self.tools_button.winfo_rootx(), self.tools_button.winfo_rooty() + self.tools_button.winfo_height())

    def inspect_structure(self, title, tool):
        args = {"path": self.path.relative_to(self.folder).as_posix()}
        if tool == "find_structure_blocks":
            name = ask_text(title, "输入方块标识，例如 minecraft:chest", parent=self)
            if not name or not name.strip():
                return
            args.update(filter=name.strip(), limit=120)
        if tool == "validate_structure":
            args["limit"] = 100
        self.status.set(f"正在{title.rstrip('…')} · {self.path.name}")

        def read():
            result = run_structure_tool(self.project, tool, args)
            if len(result.get("palette", ())) > 120:
                result["palette_total"] = len(result["palette"])
                result["palette"] = result["palette"][:120]
            if isinstance(result.get("statistics"), dict):
                result["statistics"].pop("palette", None)
            return title, json.dumps(result, ensure_ascii=False, indent=2)

        self.submit("tool_result", read)

    def transform_structure(self, title, options):
        if not messagebox.askyesno(title, f"对 {self.path.name} 执行{title}？保存前会自动备份。", parent=self):
            return
        path = self.path.relative_to(self.folder).as_posix()
        self.status.set(f"正在备份并{title} · {self.path.name}")

        def transform():
            backup = backup_project_file(self.project, path)
            return run_structure_tool(self.project, "transform_structure",
                                      {"path": path, "revision": backup["revision"], **options})

        self.submit("transform", transform)

    def show_tool_result(self, title, source):
        dialog = CenteredDialog(self.winfo_toplevel(), title)
        dialog.geometry("690x525")
        panel = themed.Frame(dialog, padding=8)
        panel.pack(fill="both", expand=True)
        editor = SyntaxText(panel, language="json", wrap="char", bg=FIELD, fg=INK, font=("Consolas", 10))
        scrollbar = themed.Scrollbar(panel, command=editor.yview)
        editor.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        editor.pack(side="left", fill="both", expand=True)
        editor.insert("1.0", source[:48000] + ("\n… 结果过长，仅显示前 48000 字符" if len(source) > 48000 else ""))
        editor.configure(state="disabled")
        button(dialog, "关闭", dialog.dismiss).pack(anchor="e", padx=8, pady=(0, 8))
        dialog.show()

    def reload_saved_structure(self):
        self.inspect(None)
        self.source_button.state(("disabled",))
        self.tools_button.state(("disabled",))
        self.status.set(f"已保存结构，正在刷新预览 · {self.path.name}")
        if not self.loading:
            self.pending = self.path
            self.load_pending()

    def show_failure(self, message):
        self.status.set(message)
        self.export_image.state(("disabled",))
        self.export_sheet.state(("disabled",))

    def inspect(self, hit):
        for child in self.tiles.winfo_children():
            child.destroy()
        self.nbt_selection = None
        self.nbt_button.state(("disabled",))
        self.nbt_hint.configure(text="")
        if not hit or self.path != self.scene_path:
            self.details.set("点击模型上的方块查看坐标和材质。")
            return
        position, block = hit
        scene = self.viewport.scene
        world = tuple(a + b for a, b in zip(position, scene.structure.origin))
        rows = [block.name, f"局部坐标  {position}", f"原世界坐标  {world}"]
        rows.extend(f"{key} = {value}" for key, value in block.states.items())
        self.details.set("\n".join(rows))
        nbt = scene.structure.block_entity_at(position)
        if nbt is not None:
            self.nbt_selection = position
            self.nbt_button.state(("!disabled",))
        else:
            self.nbt_hint.configure(text="该方块没有保存方块实体数据")
        material = scene.palette_materials[scene.structure.palette.index(block)]
        for slot, (face, texture) in enumerate(zip(FACES, material)):
            if texture is None:
                widgets.Label(self.tiles, text=f"{face} · 缺少贴图", bg=CARD, fg=MUTED, font=(FONT, 9)).grid(
                    row=slot//3, column=slot%3, padx=2, pady=2)
                continue
            icon = scene.materials.images[texture].resize((32, 32), Image.Resampling.NEAREST)
            image = pil_pixmap(icon, master=self)
            tile = widgets.Label(self.tiles, text=face, image=image, compound="top", bg=CARD, fg=INK)
            tile.image = image
            tile.bind("<Enter>", lambda _, texture=texture, face=face: self.status.set(
                f"{face}面 · {scene.materials.labels[texture]}"))
            tile.grid(row=slot//3, column=slot%3, padx=3, pady=4)

    def show_block_nbt(self):
        if self.nbt_selection is None or self.loading or self.path != self.scene_path:
            return
        path, position = self.scene_path, self.nbt_selection
        self.nbt_button.state(("disabled",))
        self.status.set(f"正在读取方块实体 NBT · {position}")
        self.submit("block_entity", lambda: BlockEntitySource.open(path, position, wrap_arrays=True))

    def reload_saved_block(self, document):
        if document.path != self.scene_path or self.path != self.scene_path:
            return
        structure = self.viewport.scene.structure
        index = structure.index(document.position)
        block = structure.block_at(document.position)
        if block is None or block.name != document.block_name:
            self.reload_saved_structure()
            return
        structure.block_entities[str(index)] = document.data
        if self.nbt_selection == document.position:
            self.inspect((document.position, block))
        self.status.set(f"已保存方块实体 NBT · {document.position}")

    def export(self, sheet):
        viewport = self.viewport
        if self.exporting or viewport.scene is None or viewport.broken or self.path != self.scene_path:
            return
        filename = filedialog.asksaveasfilename(parent=self, title="保存结构预览",
                                               initialfile=self.path.stem + ("-三视图.png" if sheet else "-预览.png"),
                                               defaultextension=".png", filetypes=[("PNG 图片", "*.png")])
        if not filename:
            return
        scene, path, results = viewport.scene, self.scene_path, self.export_results
        width, height = viewport.framebuffer_size()
        angles, zoom, pan = (viewport.yaw, viewport.pitch), viewport.zoom, viewport.pan
        section, section_batches = viewport.section, viewport.section_batches
        self.exporting = True
        self.update_export_buttons()
        self.status.set("正在导出三视图…" if sheet else "正在导出当前视角…")

        def work():
            try:
                image = render_captures(scene, width, height, angles, sheet=sheet, zoom=zoom, pan=pan,
                                        section=section, section_batches=section_batches)
                save_png(filename, image_bytes(image), overwrite=True)
            except (OSError, ValueError, MemoryError) as error:
                results.put((path, f"导出失败 · {error}"))
            else:
                results.put((path, f"已导出 · {filename}"))

        Thread(target=work, daemon=True).start()

    def update_export_buttons(self):
        available = (not self.exporting and self.scene_path is not None and self.path == self.scene_path
                     and not self.viewport.broken)
        state = "!disabled" if available else "disabled"
        self.export_image.state((state,))
        self.export_sheet.state((state,))

    def poll_export(self):
        try:
            path, status = self.export_results.get_nowait()
        except Empty:
            return
        self.exporting = False
        self.update_export_buttons()
        if path == self.path:
            self.status.set(status)

    def can_discard(self):
        return True

    def stop(self, event):
        if event.widget is self:
            self.after_cancel(self.timer)
