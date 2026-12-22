"在 Qt 画布上绘制可选择和拖动的 JSON UI 控件。"
from functools import lru_cache
from math import ceil, cos, radians, sin
from bedrock_ui.qt_api import ui as widgets

from PIL import Image, ImageChops, ImageDraw, ImageOps
from bedrock_ui.qt_api import pil_pixmap

from bedrock_ui.skin import TEXTURE_FOLDER, nine_slice, slice_edges
from mod_editor.documents import linked, parse_jsonc, read_source

from .layout import ANCHORS, font_size, intersects, length, line_height, numeric, preview_font, vector, visual_text, wrap_text

NEAREST = Image.Resampling.NEAREST
SWITCH_TEXTURES = {"toggle_off", "toggle_on", "toggle_off_hover", "toggle_on_hover"}
EDIT_BOX_TEXTURES = {"edit_box_indent", "edit_box_indent_hover", "edit_box_indent_locked"}
CONTAINERS = {"screen", "panel", "stack_panel", "input_panel", "scroll_view", "collection_panel", "factory"}


@lru_cache(maxsize=24)
def load_image(path, modified):
    with Image.open(path) as source:
        if source.width * source.height > 4194304:
            raise ValueError("预览贴图尺寸过大")
        return source.convert("RGBA")


def rgb(value, default=(1, 1, 1)):
    channels = value if isinstance(value, (list, tuple)) and len(value) >= 3 else default
    return tuple(round(255 * max(0, min(1, numeric(channel, 1)))) for channel in channels[:3])


@lru_cache(maxsize=64)
def texture_metadata(path, modified):
    try:
        data, _ = parse_jsonc(read_source(path))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


SLICE_EDGES = ("nine_slice_left", "nine_slice_top", "nine_slice_right", "nine_slice_bottom")


def legacy_nine_slice(props):
    mode = props.get("is_new_nine_slice")
    return mode is True or (mode is None and "nineslice_size" not in props and
                            any(key in props for key in (*SLICE_EDGES, "nine_slice_buttom")))


def borders(props, meta):
    if legacy_nine_slice(props):
        parts = [props.get(key, 0) for key in SLICE_EDGES]
        parts[-1] = props.get("nine_slice_bottom", props.get("nine_slice_buttom", 0))
    else:
        border = props.get("nineslice_size", props.get("nine_slice", meta.get("nineslice_size", 0)))
        parts = border if isinstance(border, (list, tuple)) else [border]
        if len(parts) == 2:
            parts = list(parts) * 2
        elif len(parts) == 1:
            parts = list(parts) * 4
    if len(parts) < 4:
        return (0, 0, 0, 0)
    return tuple(max(0, numeric(part)) for part in parts[:4])


def tinted(image, color, opacity):
    tint = rgb(color)
    if tint != (255, 255, 255):
        colors = ImageChops.multiply(image.convert("RGB"), Image.new("RGB", image.size, tint))
        colors.putalpha(image.getchannel("A"))
        image = colors
    if isinstance(color, (list, tuple)) and len(color) == 4:
        opacity *= max(0, min(1, numeric(color[3], 1)))
    if opacity < 1:
        image.putalpha(image.getchannel("A").point(lambda value: int(value * opacity)))
    return image


def image_region(source, props, meta, size, scale):
    bw, bh = vector(props.get("base_size", meta.get("base_size")), source.size)
    base = max(1, numeric(bw, source.width)), max(1, numeric(bh, source.height))
    pixel_scale = source.width / base[0], source.height / base[1]
    offset = vector(props.get("uv"), (0, 0))
    remaining = tuple(max(0, base[i] - numeric(offset[i])) for i in range(2))
    uv_size = vector(props.get("uv_size"), remaining)
    # 生成器以零值保留该轴上从 UV 到图片边缘的范围。
    extent = tuple(numeric(uv_size[i]) or remaining[i] for i in range(2))
    if "uv" in props or "uv_size" in props:
        left, top = (round(numeric(offset[i]) * pixel_scale[i]) for i in range(2))
        right, bottom = (round((numeric(offset[i]) + extent[i]) * pixel_scale[i])
                         for i in range(2))
        if (right - left) * (bottom - top) > 4194304 or not (right > left and bottom > top):
            return None
        source = source.crop((left, top, right, bottom))
    sampling = Image.Resampling.BILINEAR if props.get("bilinear") else NEAREST
    edges = borders(props, meta)
    if any(edges):
        src_edges = slice_edges(source.size, tuple(round(value * pixel_scale[i % 2]) for i, value in enumerate(edges)))
        scaled_size = tuple(max(1, round(source.size[i] * scale / pixel_scale[i])) for i in range(2))
        if scaled_size[0] * scaled_size[1] <= 4000000:
            source = source.resize(scaled_size, sampling)
            src_edges = slice_edges(source.size, tuple(round(value * scale) for value in edges))
        return nine_slice(source, src_edges, size, sampling)
    tiled = props.get("tiled", meta.get("tiled", False))
    if tiled in (True, "x", "y", "xy"):
        factor = vector(props.get("tiled_scale"), (1, 1))
        tile_size = tuple(max(1, round(source.size[i] * scale * numeric(factor[i], 1) / pixel_scale[i]))
                          if tiled is True or "xy"[i] in tiled else size[i] for i in range(2))
        w, h = size
        if tile_size[0] * tile_size[1] <= 4000000 and ((w + tile_size[0] - 1) // tile_size[0]) * (
                (h + tile_size[1] - 1) // tile_size[1]) <= 20000:
            tile = source.resize(tile_size, sampling)
            image = Image.new("RGBA", size)
            for x in range(0, w, tile.width):
                for y in range(0, h, tile.height):
                    image.paste(tile, (x, y))
            return image
    if props.get("keep_ratio") and props.get("fill"):
        return ImageOps.fit(source, size, method=sampling)
    return source.resize(size, sampling)


def image_crop(size, direction, ratio):
    if not isinstance(direction, str):
        return None
    width, height = size
    x, y = round(width * ratio), round(height * ratio)
    if direction == "center":
        return x // 2, y // 2, width - (x + 1) // 2, height - (y + 1) // 2
    return {"left": (x, 0, width, height), "right": (0, 0, width - x, height),
            "up": (0, y, width, height), "down": (0, 0, width, height - y)}.get(direction)


def rotated_image(image, x, y, pivot, angle, resample):
    px, py = pivot
    cx, cy = x + image.width / 2 - px, y + image.height / 2 - py
    theta = radians(angle)
    horizontal, vertical = cos(theta), sin(theta)
    width = ceil(image.width * abs(horizontal) + image.height * abs(vertical))
    height = ceil(image.width * abs(vertical) + image.height * abs(horizontal))
    if width * height > 10000000:
        return None
    new_cx = px + cx * horizontal - cy * vertical
    new_cy = py + cx * vertical + cy * horizontal
    turned = image.rotate(-angle, resample=resample, expand=True)
    return turned, new_cx - turned.width / 2, new_cy - turned.height / 2


class ControlPainter:
    def point(self, x, y):
        return self.origin[0] + x * self.scale, self.origin[1] + y * self.scale

    def paint_controls(self, frames, viewport):
        for frame in frames:
            x, y, fw, fh = frame.rect
            bounds = self.control_bounds(frame, (*self.point(x, y), *self.point(x + fw, y + fh)))
            clip = frame.clip
            if clip:
                clip = (*self.point(*clip[:2]), *self.point(*clip[2:]))
            area = intersects(clip, viewport)
            if frame.node.kind != "image" or numeric(frame.properties.get("rotate_angle")) % 360 == 0:
                area = intersects(area, bounds)
            if area[0] >= area[2] or area[1] >= area[3] or frame.properties["_alpha"] <= 0:
                continue
            self.draw_control(frame, bounds, area)

    def control_bounds(self, frame, bounds):
        return bounds

    def texture(self, props, bounds, crop, fallback=None):
        path = self.assets.texture(props.get("texture"), self.owner) if self.assets else None
        if path is None and fallback:
            path = TEXTURE_FOLDER / f"{fallback}.png"
        if path is None:
            return False
        left, top, right, bottom = bounds
        w, h = max(1, round(right - left)), max(1, round(bottom - top))
        angle = numeric(props.get("rotate_angle")) % 360
        px, py = vector(props.get("rotate_pivot"), (0.5, 0.5))
        pivot = left + numeric(px, 0.5) * (right - left), top + numeric(py, 0.5) * (bottom - top)
        if w * h > 6000000:
            return False
        try:
            source = load_image(path, path.stat().st_mtime_ns)
            meta_path = path.with_suffix(".json")
            meta = texture_metadata(meta_path, meta_path.stat().st_mtime_ns) if meta_path.is_file() and not linked(meta_path) else {}
            if fallback and not meta and fallback.startswith("normal_"):
                meta = {"nineslice_size": 2}
            if (path.parent.name == "ui" and path.stem in EDIT_BOX_TEXTURES
                    and not legacy_nine_slice(props) and not any(borders(props, meta))):
                # 编辑器模板里的零值沿用原版输入框贴图的九宫边距。
                props = props | {"nineslice_size": meta.get("nineslice_size", 2)}
            if path.parent.name == "ui" and path.stem in SWITCH_TEXTURES and "keep_ratio" not in props:
                props = props | {"keep_ratio": True}
            if (props.get("keep_ratio") and not props.get("fill") and not any(borders(props, meta))
                    and props.get("tiled", meta.get("tiled", False)) not in (True, "x", "y", "xy")):
                uv_w, uv_h = vector(props.get("uv_size"), source.size)
                u, v = vector(props.get("uv"), (0, 0))
                uv_w = max(1, numeric(uv_w) or source.width - numeric(u))
                uv_h = max(1, numeric(uv_h) or source.height - numeric(v))
                factor = min(w / uv_w, h / uv_h)
                w, h = max(1, round(uv_w * factor)), max(1, round(uv_h * factor))
                left, top = (left + right - w) / 2, (top + bottom - h) / 2
            image = image_region(source, props, meta, (w, h), self.scale)
            if image is not None:
                if image is source:
                    image = image.copy()
                image = tinted(image, props.get("color"), props["_alpha"])
                if props.get("grayscale") is True:
                    gray = ImageOps.grayscale(image).convert("RGBA")
                    gray.putalpha(image.getchannel("A"))
                    image = gray
                ratio = max(0, min(1, numeric(props.get("clip_ratio"))))
                clipped = image_crop(image.size, props.get("clip_direction"), ratio) if ratio else None
                if clipped is not None:
                    if clipped[0] >= clipped[2] or clipped[1] >= clipped[3]:
                        return True
                    image = image.crop(clipped)
                    left, top = left + clipped[0], top + clipped[1]
                if angle:
                    sampling = Image.Resampling.BILINEAR if props.get("bilinear") else NEAREST
                    turned = rotated_image(image, left, top, pivot, angle, sampling)
                    if turned is None:
                        return True
                    image, left, top = turned
                self.draw_clipped_image(image, left, top, crop)
        except (OSError, ValueError, Image.DecompressionBombError):
            return False
        return True

    def draw_clipped_image(self, image, x, y, crop):
        cl, ct, cr, cb = intersects(crop, (x, y, x + image.width, y + image.height))
        if cl < cr and ct < cb:
            tile = image.crop((round(cl - x), round(ct - y), round(cr - x), round(cb - y)))
            if tile.width and tile.height:
                self.image(cl, ct, tile)

    def draw_item(self, props, bounds, area):
        from .items import item_properties
        key = item_properties(props)
        art = self.assets.item_art.icon(*key) if key and self.assets else None
        if art is None:
            return
        left, top, right, bottom = bounds
        side = min(512, max(1, round(min(right - left, bottom - top))))
        image = ImageOps.contain(art, (side, side), NEAREST)
        if image is art:
            image = image.copy()
        image = tinted(image, props.get("color"), props["_alpha"])
        self.draw_clipped_image(image, (left + right - image.width) / 2,
                                (top + bottom - image.height) / 2, area)

    def draw_control(self, frame, bounds, area):
        props, kind = frame.properties, frame.node.kind
        if kind == "custom" and props.get("renderer") == "inventory_item_renderer":
            self.draw_item(props, bounds, area)
            return
        if kind == "image" and "keep_ratio" not in props:
            props = props | {"keep_ratio": True}
        if self.texture(props, bounds, area):
            return
        if kind in CONTAINERS or (kind in ("image", "custom", "grid", "selection_wheel", "scrollbar_box", "scroll_track")):
            return
        if kind == "button" and not props["_has_state_art"]:
            skin = {"hover": "normal_hover", "pressed": "normal_pressed", "locked": "disabledButton"}
            self.texture(props, bounds, area, skin.get(props["_state"], "normal_normal"))
        elif kind == "edit_box" and not props["_has_state_art"]:
            self.texture(props, bounds, area, "text_edit_base")
        elif kind == "toggle" and not props["_has_state_art"]:
            texture = "toggle_on" if props["_toggle_checked"] else "toggle_off"
            if props["_state"] in ("hover", "pressed"):
                texture += "_hover"
            self.texture(props | {"keep_ratio": True}, bounds, area, texture)
        elif kind == "slider" and not props["_has_state_art"]:
            self.texture(props, bounds, area, "slider_button_default")
        content = visual_text(props.get("text"))
        if not content and kind == "edit_box" and not props["_has_state_art"]:
            content = visual_text(props.get("placeholder_text", props.get("$place_holder_text")))
        if content:
            self.draw_text(content, props, bounds, area)

    def draw_text(self, content, props, bounds, area):
        left, top, right, bottom = bounds
        width, height = max(1, round(right - left)), max(1, round(bottom - top))
        if width * height > 4000000:
            return
        font = preview_font(round(font_size(props) * self.scale))
        line = max(1, round(line_height(props) * self.scale))
        wrap = props.get("enable_wrapping", props.get("wrap", True))
        rows = wrap_text(content, width, font.getlength, wrap)
        color = rgb(props.get("color"))
        alpha = props["_alpha"]
        if isinstance(props.get("color"), list) and len(props["color"]) == 4:
            alpha *= max(0, min(1, numeric(props["color"][3], 1)))
        alignment = props.get("text_alignment", props.get("align"))
        if alignment not in ("left", "center", "right"):
            anchor = ANCHORS.get(str(props.get("anchor_from", props.get("anchor_to"))), ANCHORS["center"])
            alignment = ("left", "center", "right")[int(anchor[0] * 2)]
        raster = Image.new("RGBA", (width, height))
        draw = ImageDraw.Draw(raster)
        baseline = max(0, (height - len(rows) * line) / 2) + line / 2
        for row in rows[:max(1, height // line + 1)]:
            xpos = {"left": 0, "center": width / 2, "right": width}[alignment]
            anchor = {"left": "lm", "center": "mm", "right": "rm"}[alignment]
            if props.get("shadow"):
                shade = max(1, round(self.scale))
                draw.text((xpos + shade, baseline + shade), row, font=font, anchor=anchor,
                          fill=(0, 0, 0, round(255 * alpha)))
            draw.text((xpos, baseline), row, font=font, anchor=anchor, fill=(*color, round(255 * alpha)))
            baseline += line
        self.draw_clipped_image(raster, left, top, area)

def render_preview(frames, assets, owner, dimensions, scale, background=None):
    width, height = dimensions
    painter = ImagePainter(Image.new("RGBA", (width * scale, height * scale), background),
                           assets, owner, scale, frames)
    painter.paint_controls(frames, (0, 0, *painter.target.size))
    return painter.target


def model_request(frame):
    value = frame.properties.get("offline_model")
    return value if isinstance(value, dict) else None


@lru_cache(maxsize=16)
def model_thumbnail(source, identifier, texture, source_revision, texture_revision, yaw, pitch, size):
    """按几何、贴图版本和视角缓存纸娃娃 PNG 使用的透明缩略图。"""
    from desktop_tools.blockbench.model_renderer import render_model
    from desktop_tools.entity_images import load_preview_asset

    geometry, image = load_preview_asset(source, identifier, texture)
    return render_model(geometry, [image], yaw=yaw, pitch=pitch, size=size, padding=.015,
                        aa=1, trim=True, accelerate=True)


class ImagePainter(ControlPainter):
    def __init__(self, target, assets, owner, scale, frames=()):
        self.target, self.assets, self.owner = target, assets, owner
        self.scale, self.origin = scale, (0, 0)
        self.model_packs = ()
        self.model_assets = self.entities = None
        self.model_sources = {}
        identifiers = {name for frame in frames if (options := model_request(frame))
                       and isinstance(name := options.get("entity_identifier") or options.get("identifier"), str)}
        if identifiers or any(model_request(frame) for frame in frames):
            from desktop_tools.entity_images import index_preview_assets

            packs = tuple(dict.fromkeys((owner, *reversed(assets.packs))))
            if any(name.startswith("minecraft:") for name in identifiers):
                packs = tuple(dict.fromkeys((*packs, *reversed(assets.vanilla))))
            self.model_packs = packs
            self.model_assets, self.entities = index_preview_assets(assets.root, packs, identifiers)

    def control_bounds(self, frame, bounds):
        props = frame.properties
        if not model_request(frame) or props.get("enable_scissor_test") is not False:
            return bounds
        x, y, right, bottom = bounds
        height = frame.parent_size[1] * self.scale
        if props.get("anchor_from") == props.get("anchor_to") == "top_left" and height > (bottom - y) * 1.5:
            offset = length(vector(props.get("offset"), (0, 0))[1], frame.parent_size, 1) * self.scale
            top = y - offset
            start, end = (.24, .74) if props.get("offline_header") else (.115, .76)
            return x, top + height * start, right, top + height * end
        return bounds

    def draw_control(self, frame, bounds, area):
        options = model_request(frame)
        if not options or self.model_assets is None:
            return super().draw_control(frame, bounds, area)

        from desktop_tools.entity_images import resolve_preview_asset
        from mod_editor.documents import Configuration

        name = options.get("entity_identifier") or options.get("identifier") or ""
        try:
            geometry, texture = options.get("geometry"), options.get("texture")
            key = name, geometry, texture
            if key not in self.model_sources:
                matches = self.entities.get(name, ())
                if matches:
                    record, description = matches[0]
                elif isinstance(geometry, str) and isinstance(texture, str):
                    record = Configuration(self.owner / "manifest.json", self.owner, self.assets.root, "实体", "资源", name)
                    description = {}
                else:
                    raise ValueError("找不到实体的客户端配置")
                source, model, skin, _ = resolve_preview_asset(
                    self.model_assets, self.model_packs, record, description, geometry_name=geometry, texture_name=texture)
                self.model_sources[key] = source, model, skin, source.stat().st_mtime_ns, skin.stat().st_mtime_ns
            x, y, right, bottom = bounds
            fits = tuple(max(1, min(4096, round(value))) for value in (right - x, bottom - y))
            pixels = max(fits)
            tier = 256 if pixels <= 220 else 512 if pixels <= 460 else 1024
            yaw = numeric(options.get("init_rot_y"), 180) - 180
            pitch = numeric(options.get("init_rot_x")) + 10
            image = model_thumbnail(*self.model_sources[key], yaw, pitch, tier)
            image = ImageOps.contain(image, fits, Image.Resampling.LANCZOS)
            if frame.properties["_alpha"] < 1:
                image = tinted(image.copy(), None, frame.properties["_alpha"])
            self.draw_clipped_image(image, (x + right - image.width) / 2, (y + bottom - image.height) / 2, area)
        except (OSError, ValueError, TypeError, KeyError, IndexError, ArithmeticError, Image.DecompressionBombError) as error:
            warning = f"纸娃娃实体 {name}：{error}"
            if warning not in self.assets.warnings:
                self.assets.warnings.append(warning)

    def image(self, x, y, source):
        self.target.alpha_composite(source, (round(x), round(y)))


class Preview(widgets.Canvas, ControlPainter):
    def __init__(self, parent, select, transform):
        super().__init__(parent, background="#161b20", highlightthickness=0, width=440, height=290)
        self.select, self.transform = select, transform
        self.dimensions = (427, 240)
        self.zoom, self.pan = 1, (0, 0)
        self.scale, self.origin = 1, (0, 0)
        self.frames, self.images = [], []
        self.assets = self.owner = self.selected = self.background_image = None
        self.drag = None
        self.bind("<Configure>", lambda event: self.paint())
        self.bind("<MouseWheel>", self.on_zoom)
        self.bind("<ButtonPress-1>", self.press)
        self.bind("<B1-Motion>", self.drag_control)
        self.bind("<ButtonRelease-1>", self.release)
        self.bind("<ButtonPress-2>", self.start_pan)
        self.bind("<B2-Motion>", self.pan_canvas)

    def show(self, frames, assets, owner, selected, dimensions):
        self.frames, self.assets, self.owner, self.selected = frames, assets, owner, selected
        self.dimensions = dimensions
        self.paint()

    def reset_view(self):
        self.zoom, self.pan = 1, (0, 0)
        self.paint()

    def start_pan(self, event):
        self.pan_origin = event.x - self.pan[0], event.y - self.pan[1]

    def pan_canvas(self, event):
        self.pan = event.x - self.pan_origin[0], event.y - self.pan_origin[1]
        self.paint()

    def on_zoom(self, event):
        self.zoom = min(4, max(0.3, self.zoom * (1.15 if event.delta > 0 else 1 / 1.15)))
        self.paint()

    def image(self, x, y, source):
        photo = pil_pixmap(source, master=self)
        self.images.append(photo)
        self.create_image(x, y, anchor="nw", image=photo)

    def paint(self):
        self.delete("all")
        self.images.clear()
        w, h = self.dimensions
        width, height = max(50, self.winfo_width()), max(50, self.winfo_height())
        self.scale = max(0.08, min((width - 28) / w, (height - 28) / h)) * self.zoom
        self.origin = ((width - w * self.scale) / 2 + self.pan[0], (height - h * self.scale) / 2 + self.pan[1])
        left, top = self.origin
        right, bottom = self.point(w, h)
        self.create_rectangle(left, top, right, bottom, fill="#29343c", outline="#73818c")
        if self.background_image is not None:
            target = min(1800, max(1, round(right-left))), min(1200, max(1, round(bottom-top)))
            self.image(left, top, self.background_image.resize(target))
        else:
            for x in (w / 4, w / 2, w * 3 / 4):
                cx, _ = self.point(x, 0)
                self.create_line(cx, top, cx, bottom, fill="#3d4a53", dash=(2, 5))
            for y in (h / 4, h / 2, h * 3 / 4):
                _, cy = self.point(0, y)
                self.create_line(left, cy, right, cy, fill="#3d4a53", dash=(2, 5))
        self.paint_controls(self.frames, (left, top, right, bottom))
        frame = next((frame for frame in self.frames if frame.node is self.selected), None)
        if frame:
            x, y, fw, fh = frame.rect
            lx, ty = self.point(x, y)
            rx, by = self.point(x + fw, y + fh)
            self.create_rectangle(lx, ty, rx, by, outline="#87efca", width=2, tags=("selection",))
            if frame.node.path and frame.node.kind != "screen":
                self.create_rectangle(rx - 5, by - 5, rx + 5, by + 5, fill="#87efca",
                                      outline="#101816", tags=("selection", "resize"))

    def press(self, event):
        x, y = self.canvasx(event.x), self.canvasy(event.y)
        resizing = "resize" in self.tags_at(event.x, event.y)
        selected = next((frame for frame in self.frames if frame.node is self.selected), None)
        frame = selected if resizing else next((item for item in reversed(self.frames) if item.node.path and self.hit(item, x, y)), None)
        if frame is None:
            return
        self.select(frame.node)
        if frame.node.path and frame.node.kind != "screen":
            self.drag = frame.node.path, x, y, resizing

    def hit(self, frame, x, y):
        left, top, width, height = frame.rect
        bounds = intersects(frame.clip, (left, top, left + width, top + height))
        x, y = (x - self.origin[0]) / self.scale, (y - self.origin[1]) / self.scale
        return frame.properties["_alpha"] > 0 and bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]

    def drag_control(self, event):
        if not self.drag:
            return
        _, x, y, resize = self.drag
        self.paint()
        if not resize:
            self.move_outline(self.canvasx(event.x) - x, self.canvasy(event.y) - y)
        else:
            frame = next((item for item in self.frames if item.node is self.selected), None)
            if frame:
                lx, ty = self.point(*frame.rect[:2])
                self.create_rectangle(lx, ty, self.canvasx(event.x), self.canvasy(event.y),
                                      outline="#87efca", dash=(4, 4))

    def move_outline(self, x, y):
        super().move("selection", x, y)

    def release(self, event):
        if self.drag is None:
            return
        path, x, y, resize = self.drag
        self.drag = None
        dx, dy = (self.canvasx(event.x) - x) / self.scale, (self.canvasy(event.y) - y) / self.scale
        if abs(dx) > 1 or abs(dy) > 1:
            self.transform(path, dx, dy, resize)
        else:
            self.paint()
