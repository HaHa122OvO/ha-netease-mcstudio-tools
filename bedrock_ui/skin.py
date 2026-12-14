"用基岩版 JSON UI 贴图绘制桌面控件。"
from functools import lru_cache
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from bedrock_ui.motion import Motion

from PIL import Image, ImageTk


TEXTURE_FOLDER = Path(__file__).resolve().parents[1] / "bedrock_textures"
DEFAULT_SLICE_EDGES = (2, 2, 2, 2)


def slice_edges(size, edge):
    width, height = size
    left, top, right, bottom = edge
    left, top = min(left, (width - 1) // 2), min(top, (height - 1) // 2)
    return left, top, min(right, width - 1 - left), min(bottom, height - 1 - top)


def nine_slice(source, edge, size, sampling=Image.Resampling.NEAREST):
    target = Image.new("RGBA", size)
    sx, sy = source.size
    tx, ty = size
    left, top, right, bottom = edge
    dl, dt, dr, db = slice_edges(size, edge)
    source_x, source_y = (0, left, sx - right, sx), (0, top, sy - bottom, sy)
    target_x, target_y = (0, dl, tx - dr, tx), (0, dt, ty - db, ty)
    for row in range(3):
        for column in range(3):
            width = target_x[column + 1] - target_x[column]
            height = target_y[row + 1] - target_y[row]
            if not width or not height:
                continue
            patch = source.crop((source_x[column], source_y[row], source_x[column + 1], source_y[row + 1]))
            if patch.width and patch.height:
                patch = patch.resize((width, height), sampling)
                target.paste(patch, (target_x[column], target_y[row]))
    return target


class BedrockSkin:
    def __init__(self, root):
        self.root = root
        self.photos = {}
        self.panel_images = lru_cache(maxsize=48)(self.render_panel)
        self.elements = {}

    @lru_cache(maxsize=90)
    def source(self, name):
        path = TEXTURE_FOLDER / f"{name}.png"
        with Image.open(path) as source:
            image = source.convert("RGBA")
        if name in ("text_edit_base", "text_edit_hover"):
            image = image.crop(image.getbbox() or (0, 0, *image.size))
        try:
            metadata = json.loads(path.with_suffix(".json").read_text(encoding="utf-8-sig"))
            edge = metadata.get("nineslice_size", DEFAULT_SLICE_EDGES)
            base = metadata.get("base_size", image.size)
            if isinstance(edge, int):
                edge = (edge,) * 4
            edge = tuple(round(value * image.size[index % 2] / base[index % 2])
                         for index, value in enumerate(edge))
        except (OSError, ValueError, TypeError, ZeroDivisionError, IndexError):
            edge = DEFAULT_SLICE_EDGES
        return image, slice_edges(image.size, edge)

    def scaled(self, name, scale=2):
        image, edge = self.source(name)
        return image.resize((image.width * scale, image.height * scale), Image.Resampling.NEAREST), tuple(
            value * scale for value in edge)

    def image(self, name, scale=2):
        key = (name, scale)
        if key not in self.photos:
            image, _ = self.scaled(name, scale)
            self.photos[key] = ImageTk.PhotoImage(image, master=self.root)
        return self.photos[key]

    def icon(self, name, size=24):
        key = (name, "icon", size)
        if key not in self.photos:
            image, _ = self.source(name)
            factor = size / max(image.size)
            image = image.resize(tuple(max(1, round(value * factor)) for value in image.size),
                                 Image.Resampling.NEAREST)
            self.photos[key] = ImageTk.PhotoImage(image, master=self.root)
        return self.photos[key]

    def render_panel(self, name, width, height):
        image, edge = self.scaled(name)
        return ImageTk.PhotoImage(nine_slice(image, edge, (width, height)), master=self.root)

    def decorate(self, frame, texture):
        backing = tk.Label(frame, borderwidth=0, highlightthickness=0, takefocus=False, bg=frame.cget("bg"))
        backing.place(x=0, y=0, relwidth=1, relheight=1, bordermode="outside")
        backing.lower()

        drawn_size = None

        def redraw(event):
            nonlocal drawn_size
            size = (event.width, event.height)
            if event.widget is not frame or size == drawn_size or min(size) < 2:
                return
            drawn_size = size
            render = self.panel_images if size[0] * size[1] <= 180000 else self.render_panel
            backing.image = render(texture, *size)
            backing.configure(image=backing.image)

        frame.bind("<Configure>", redraw, add="+")
        return backing

    def element(self, style, element, texture, states=(), scale=2, sliced=True, fixed_size=None,
                minimum=None, tile_size=None):
        if element in style.element_names():
            return
        if fixed_size is not None:
            base = self.panel_images(texture, *fixed_size)
            variants = [(state, self.panel_images(name, *fixed_size)) for state, name in states]
            minimum_options = {"width": minimum[0], "height": minimum[1]} if minimum else {}
            style.element_create(element, "image", base, *variants, sticky="", **minimum_options)
            self.elements[element] = (base, variants)
            return
        reference, edges = self.scaled(texture, scale)
        if tile_size is not None:
            # Tk 会平铺贴图中心。预先放大中心区域，
            # 避免逐条重绘只有一个像素宽的中心条带。
            width = max(reference.width, tile_size[0])
            height = max(reference.height, tile_size[1])
            base = self.panel_images(texture, width, height)
            variants = [(state, self.panel_images(name, width, height)) for state, name in states]
            minimum_width, minimum_height = minimum or reference.size
            style.element_create(element, "image", base, *variants, sticky="nswe", border=edges,
                                 width=minimum_width, height=minimum_height)
            self.elements[element] = (base, variants)
            return
        args = []
        for state, name in states:
            if sliced:
                variant, caps = self.scaled(name, scale)
                if variant.size != reference.size:
                    key = (name, scale, reference.size)
                    if key not in self.photos:
                        scaled = nine_slice(variant, caps, reference.size)
                        self.photos[key] = ImageTk.PhotoImage(scaled, master=self.root)
                    args.append((state, self.photos[key]))
                    continue
            args.append((state, self.image(name, scale)))
        options = {"sticky": "nswe" if sliced else ""}
        if sliced:
            options["border"] = edges
        style.element_create(element, "image", self.image(texture, scale), *args, **options)


def skin_for(widget):
    root = widget._root()
    if not hasattr(root, "bedrock_skin"):
        root.bedrock_skin = BedrockSkin(root)
    return root.bedrock_skin


def texture_frame(frame, texture):
    return skin_for(frame).decorate(frame, texture)


def pixel_icon(parent, name, size=22):
    return skin_for(parent).icon(name, size)


def assign_element(style, style_name, current, replacement, *, source=None):
    def replace(nodes):
        return [(replacement if name == current else name,
                 dict(options, children=replace(options["children"])) if "children" in options else options)
                for name, options in nodes]
    style.layout(style_name, replace(style.layout(source or style_name)))


def icon_tooltip(widget, value):
    popup = None
    pending = None

    def show():
        nonlocal popup, pending
        pending = None
        if not widget.winfo_ismapped():
            return
        popup = tk.Toplevel(widget)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        panel = tk.Frame(popup, bg="#25232f", padx=8, pady=5)
        panel.pack()
        texture_frame(panel, "tooltip_default_background")
        tk.Label(panel, text=value, bg="#28252f", fg="#f7f4ff", padx=5, pady=2,
                 font=("Microsoft YaHei UI", 9)).pack()
        popup.geometry(f"+{widget.winfo_rootx() + 10}+{widget.winfo_rooty() + widget.winfo_height() + 6}")
        popup.attributes("-alpha", 0.65)
        popup.deiconify()
        shown = popup
        Motion(shown).play(0.12, lambda progress: shown.attributes("-alpha", 0.65 + 0.35 * progress))

    def hide(_event=None):
        nonlocal popup, pending
        if pending is not None:
            widget.after_cancel(pending)
            pending = None
        if popup is not None:
            popup.destroy()
            popup = None

    def schedule(_event):
        nonlocal pending
        hide()
        pending = widget.after(600, show)

    widget.bind("<Enter>", schedule, add="+")
    for event in ("<Leave>", "<ButtonPress>", "<Destroy>", "<Unmap>"):
        widget.bind(event, hide, add="+")


class PixelMenu:
    "支持键盘导航的像素描边右键菜单。"
    def __init__(self, parent, *, resume_selection=False):
        self.parent = parent
        self.resume_selection = resume_selection
        self.entries = []
        self.window = None

    def add_command(self, label, command=None, state="normal"):
        self.entries.append((label, command, state, None))

    def add_separator(self):
        self.entries.append(None)

    def add_cascade(self, label, menu):
        self.entries.append((label, None, "normal", menu))

    def entryconfigure(self, index, *, command):
        label, _, state, submenu = self.entries[index]
        self.entries[index] = (label, command, state, submenu)

    def tk_popup(self, x, y):
        owner = self.parent.winfo_toplevel()
        previous_grab = owner.grab_current()
        previous_grab_type = previous_grab.grab_status() if previous_grab is not None else None
        previous_focus = self.parent if self.resume_selection else owner.focus_get()
        window = tk.Toplevel(owner)
        self.window = window
        window.withdraw()
        window.overrideredirect(True)
        window.transient(owner)
        panel = tk.Frame(window, bg="#333335", padx=5, pady=5,
                         highlightthickness=2, highlightbackground="#151515")
        panel.pack(fill="both", expand=True)
        skin_for(panel).decorate(panel, "tooltip_default_background")
        backing = panel.winfo_children()[0]
        buttons = []

        def finish(*, restore_text_focus=False):
            if self.window is not window:
                return False
            self.window = None
            if window.grab_status() is not None:
                window.grab_release()
            if (self.resume_selection and restore_text_focus and previous_focus is not None
                    and previous_focus.winfo_exists() and previous_focus.winfo_viewable()):
                # 在销毁弹窗前把键盘焦点交回文本，避免 Windows 将焦点落到其他窗口。
                previous_focus.focus_force()
            window.destroy()
            if previous_grab is not None and previous_grab.winfo_exists() and previous_grab.winfo_viewable():
                if previous_grab_type == "global":
                    previous_grab.grab_set_global()
                elif previous_grab_type == "local":
                    previous_grab.grab_set()
            if previous_focus is not None and previous_focus.winfo_exists() and previous_focus.winfo_viewable():
                previous_focus.focus_set()
            return True

        def invoke(command):
            if finish(restore_text_focus=True) and command is not None:
                command()

        def navigate(delta):
            if not buttons:
                return "break"
            active = window.focus_get()
            index = buttons.index(active) if active in buttons else (-1 if delta > 0 else 0)
            buttons[(index + delta) % len(buttons)].focus_set()
            return "break"

        def display(entries, parent_entries=None):
            for child in panel.winfo_children():
                if child is not backing:
                    child.destroy()
            buttons.clear()
            if parent_entries is not None:
                entries = [("‹ 返回", None, "normal", None), None, *entries]
            for index, entry in enumerate(entries):
                if entry is None:
                    tk.Frame(panel, bg="#727272", height=1).pack(fill="x", pady=3, padx=4)
                    continue
                label, command, state, submenu = entry
                if index == 0 and parent_entries is not None:
                    action = lambda: display(parent_entries)
                elif submenu is not None:
                    action = lambda sub=submenu: display(sub.entries, entries)
                else:
                    action = lambda selected=command: invoke(selected)
                control = tk.Button(panel, text=label + ("  ›" if submenu else ""), command=action,
                                    bg="#333335", fg="#ffffff", activebackground="#595b5d",
                                    activeforeground="#ffffff", disabledforeground="#a0a0a0",
                                    relief="flat", bd=0, highlightthickness=1, highlightbackground="#333335",
                                    highlightcolor="#c4c4c4", anchor="w", padx=10, pady=5,
                                    state=state, font=("Microsoft YaHei UI", 10))
                control.pack(fill="x")
                if state == "normal":
                    buttons.append(control)
                    control.bind("<Return>", lambda _, button=control: button.invoke())
            window.update_idletasks()
            left = min(x, max(0, window.winfo_screenwidth() - window.winfo_reqwidth()))
            top = min(y, max(0, window.winfo_screenheight() - window.winfo_reqheight()))
            window.geometry(f"+{left}+{top}")
            if buttons:
                buttons[0].focus_set()

        def outside(event):
            under_pointer = window.winfo_containing(event.x_root, event.y_root)
            pointed_window = under_pointer.winfo_toplevel() if under_pointer is not None else None
            if pointed_window is not window:
                closed = finish(restore_text_focus=pointed_window is owner)
                # 把关闭菜单时的左键按下交还给原文本控件，拖动可直接开始新选区。
                if closed and self.resume_selection and event.num == 1 and under_pointer is self.parent:
                    under_pointer.event_generate("<ButtonPress-1>", x=event.x_root - under_pointer.winfo_rootx(),
                                                 y=event.y_root - under_pointer.winfo_rooty(), rootx=event.x_root,
                                                 rooty=event.y_root, state=event.state, sendevent=True)
                return "break"

        window.bind("<ButtonPress-1>", outside, add="+")
        window.bind("<ButtonRelease-3>", outside, add="+")
        window.bind("<Escape>", lambda _: finish(restore_text_focus=True))
        window.protocol("WM_DELETE_WINDOW", finish)
        window.bind("<Up>", lambda _: navigate(-1))
        window.bind("<Down>", lambda _: navigate(1))
        display(self.entries)
        window.attributes("-alpha", 0.80)
        window.deiconify()
        window.lift()
        window.update_idletasks()
        if not window.winfo_viewable():
            finish()
            return
        window.grab_set()
        window.focus_force()
        Motion(window).play(0.11, lambda progress: window.attributes("-alpha", 0.80 + 0.20 * progress))
        if buttons:
            buttons[0].focus_set()
