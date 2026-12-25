"从结构方块索引和资源包生成带材质的可见面。"
from array import array
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import product
from math import cos, floor, radians, sin
from pathlib import Path

from PIL import Image, ImageChops

from json_ui_editor.model import GAME_ROOT, safe_files
from mod_editor.documents import _pack_roots, linked, parse_jsonc, read_source

DIRECTIONS = ("east", "west", "up", "down", "south", "north")
NORMALS = ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
SHADES = (0.78, 0.78, 1.0, 0.60, 0.88, 0.88)
CUBE = (0, 0, 0, 1, 1, 1)
EMPTY = {"air", "cave_air", "void_air", "structure_void", "light_block", "barrier"}
COLORS = ("white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray", "light_gray",
          "cyan", "purple", "blue", "brown", "green", "red", "black")
MAX_FACES = 650_000


def json_file(path):
    if linked(path) or not path.is_file():
        return {}
    try:
        value, _ = parse_jsonc(read_source(path))
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def file_stamp(path):
    if not path.is_file() or linked(path):
        return None
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def atlas(pack):
    return read_atlas(pack, file_stamp(pack/"blocks.json"), file_stamp(pack/"textures"/"terrain_texture.json"))


@lru_cache(maxsize=12)
def read_atlas(pack, block_revision, texture_revision):
    table = json_file(pack / "textures" / "terrain_texture.json").get("texture_data")
    blocks = json_file(pack / "blocks.json")
    return table if isinstance(table, dict) else {}, blocks


def texture_name(item, index=0):
    if isinstance(item, dict):
        return texture_name(item.get("textures", item.get("path")), index)
    if isinstance(item, list) and item:
        return texture_name(item[min(max(0, index), len(item) - 1)])
    return item if isinstance(item, str) else ""


@lru_cache(maxsize=384)
def load_tile(path, tint, revision):
    with Image.open(path) as loaded:
        if loaded.width * loaded.height > 4_194_304:
            raise ValueError("方块材质贴图过大")
        image = loaded.convert("RGBA")
    if path.stem.startswith(("water_", "lava_", "fire_")) and image.height > image.width:
        image = image.crop((0, 0, image.width, image.width))
    image.thumbnail((128, 128), Image.Resampling.NEAREST)
    if tint:
        shaded = ImageChops.multiply(image.convert("RGB"), Image.new("RGB", image.size, tint))
        shaded.putalpha(image.getchannel("A"))
        image = shaded
    return image


def vanilla_packs():
    """查找 MCStudio 已安装版本的原版资源包，优先使用现有默认资源。"""
    names = ("vanilla_netease", "vanilla", "vanilla_base")

    def packs(root):
        return tuple(pack for name in names if (pack := root / name).is_dir() and not linked(pack))

    game = GAME_ROOT.parents[2]
    configured = packs(GAME_ROOT)
    if configured or not game.is_dir():
        return configured

    def version(path):
        return tuple(int(part) for part in path.name.split(".") if part.isdecimal())

    for folder in sorted(game.iterdir(), key=version, reverse=True):
        if folder.is_dir() and version(folder):
            installed = packs(folder / "data" / "resource_packs")
            if installed:
                return installed
    return ()


def resolve_texture_dir(value):
    """显式贴图目录作为资源包索引未命中时的补充。"""
    if value is None:
        return None
    folder = Path(value).expanduser()
    if linked(folder) or not folder.is_dir():
        raise ValueError("贴图目录不存在或为目录链接")
    return folder.resolve()


class Materials:
    def __init__(self, resource_packs, behavior_packs, *, texture_dir=None, icon_dir=None):
        self.extra_texture_dirs = tuple(resolve_texture_dir(path) for path in (texture_dir, icon_dir) if path is not None)
        self.packs = tuple(dict.fromkeys((*resource_packs, *vanilla_packs())))
        self.atlas = {pack: atlas(pack) for pack in self.packs}
        self.custom = {}
        for pack in (*resource_packs, *behavior_packs):
            files = (*safe_files(pack / "blocks", {".json"}), *safe_files(pack / "netease_blocks", {".json"}))
            for path in files:
                block = json_file(path).get("minecraft:block")
                if isinstance(block, dict):
                    desc, comps = block.get("description", {}), block.get("components", {})
                    if isinstance(desc, dict) and isinstance(comps, dict) and isinstance(desc.get("identifier"), str):
                        materials = comps.get("minecraft:material_instances", {})
                        if isinstance(materials, dict):
                            self.custom[desc["identifier"]] = materials
        self.images = {}
        self.labels = {}
        self.missing = set()
        self.resolve = lru_cache(maxsize=4000)(self.resolve)
        self.texture_path = lru_cache(maxsize=2048)(self.texture_path)

    def block_faces(self, block):
        namespace, _, name = block.name.partition(":")
        ids = (block.name, name) if namespace == "minecraft" else (block.name,)
        custom = self.custom.get(block.name)
        anchors = next((row.get("textures") for _, table in self.atlas.values()
                        for key in ids if isinstance(row := table.get(key), dict) and row.get("textures")), None)
        state_color = block.states.get("color", "")
        state_color = "light_gray" if state_color == "silver" else state_color
        index = COLORS.index(state_color) if state_color in COLORS else 0
        if anchors is None and namespace == "minecraft":
            if name == "grass_block":
                anchors = {"up": "grass_top", "down": "grass_bottom", "side": "grass_side"}
            elif name.endswith(("_wool", "_concrete", "_carpet", "_stained_glass")):
                suffix = next(suffix for suffix in ("stained_glass", "concrete", "carpet", "wool") if name.endswith(suffix))
                color = name.removesuffix("_" + suffix)
                group = "wool" if suffix == "carpet" else suffix
                if color in COLORS:
                    anchors, index = group, COLORS.index(color)
        faces = []
        for side in DIRECTIONS:
            texture_side = side
            if isinstance(block.states.get("pillar_axis"), str):
                axis = {"x": ("east", "west"), "z": ("north", "south"), "y": ("up", "down")}
                if side in axis.get(block.states["pillar_axis"], ()) and side not in axis["y"]:
                    texture_side = "up"
                elif block.states["pillar_axis"] in ("x", "z") and side in axis["y"]:
                    texture_side = "side"
            if custom:
                setting = custom.get(texture_side, custom.get("*", {}))
                key = setting.get("texture") if isinstance(setting, dict) else None
            elif isinstance(anchors, dict):
                key = anchors.get(texture_side, anchors.get("side", anchors.get("*")))
            else:
                key = anchors
            tint = (118, 166, 72) if "leaves" in name else (139, 190, 91) if key == "grass_top" else None
            key = texture_name(key, index)
            candidates = (key, block.name, name, f"textures/blocks/{name}")
            if name.endswith(("_stairs", "_slab", "_fence", "_wall")):
                stem = name.rsplit("_", 1)[0]
                candidates += (stem, f"wood_{stem}", f"planks_{stem}")
            faces.append(self.resolve(candidates, index, tint, block.name))
        return faces

    def resolve(self, keys, index, tint, block_id):
        for key in keys:
            if not isinstance(key, str) or not key:
                continue
            choices = []
            if key.startswith("textures/"):
                choices.append(key)
            for table, _ in self.atlas.values():
                if value := texture_name(table.get(key), index):
                    choices.append(value)
            for value in choices:
                path = self.texture_path(value)
                if path is None:
                    continue
                material = (path.as_posix(), tint)
                if material not in self.images:
                    try:
                        self.images[material] = load_tile(path, tint, file_stamp(path))
                    except (OSError, ValueError, Image.DecompressionBombError):
                        continue
                    self.labels[material] = path.relative_to(next(pack for pack in self.packs if path.is_relative_to(pack))).as_posix()
                return material
        for directory in self.extra_texture_dirs:
            for key in keys:
                if not isinstance(key, str) or not key:
                    continue
                relative = Path(key).with_suffix(".png")
                if relative.is_absolute() or ".." in relative.parts or ":" in key:
                    continue
                if relative.parts[0] == "textures":
                    relative = Path(*relative.parts[1:])
                for path in (directory / relative, directory / relative.name):
                    if path.is_file() and not linked(path) and path.resolve().is_relative_to(directory):
                        material = (path.as_posix(), tint)
                        if material not in self.images:
                            self.images[material] = load_tile(path, tint, file_stamp(path))
                            self.labels[material] = path.relative_to(directory).as_posix()
                        return material
        self.missing.add(block_id)
        return None

    def texture_path(self, name):
        relative = Path(name.replace("\\", "/"))
        if relative.is_absolute() or ".." in relative.parts or ":" in name:
            return None
        if relative.parts and relative.parts[0] != "textures":
            relative = Path("textures") / relative
        extensions = ("",) if relative.suffix else (".png", ".tga", ".jpg", ".jpeg")
        for pack in self.packs:
            for extension in extensions:
                path = pack / (str(relative) + extension)
                if path.is_file() and not linked(path) and path.resolve().is_relative_to(pack):
                    return path
        return None


def shape(block):
    name = block.name.partition(":")[2]
    states = block.states
    if name in EMPTY:
        return ()
    if name.endswith("_double_slab") or name.startswith("double_"):
        return (CUBE,)
    if name.endswith("_slab") or name in ("stone_slab", "wooden_slab"):
        upper = states.get("minecraft:vertical_half") == "top" or states.get("top_slot_bit", 0)
        return ((0, 0.5 if upper else 0, 0, 1, 1 if upper else 0.5, 1),)
    if name.endswith("_stairs"):
        direction = states.get("weirdo_direction", 0)
        direction = direction if type(direction) is int else 0
        upper = states.get("upside_down_bit", 0)
        low, high = (0, 0.5) if upper else (0.5, 1)
        half = ((0.5, 0, 1, 1), (0, 0, 0.5, 1), (0, 0.5, 1, 1), (0, 0, 1, 0.5))[direction % 4]
        x, z, xx, zz = half
        return ((0, 0.5 if upper else 0, 0, 1, 1 if upper else 0.5, 1), (x, low, z, xx, high, zz))
    if name.endswith("_carpet"):
        return ((0, 0, 0, 1, 0.0625, 1),)
    if name in ("lantern", "soul_lantern", "torch", "soul_torch", "redstone_torch", "lightning_rod", "skull"):
        width, height = (0.38, 0.55) if "lantern" in name or name == "skull" else (0.16, 0.65)
        base = 1 - height if states.get("hanging") else 0
        low, high = (1 - width) / 2, (1 + width) / 2
        return ((low, base, low, high, base + height, high),)
    if name.endswith("_button"):
        return ((0.31, 0, 0.37, 0.69, 0.125, 0.63),)
    if name == "redstone_wire":
        return ((0.08, 0.005, 0.08, 0.92, 0.017, 0.92),)
    if name.endswith("_wall") or name == "border_block":
        stem = (0.31, 0, 0.31, 0.69, 1, 0.69)
        arms = {"north": (0.34, 0, 0, 0.66, 0.86, 0.5), "south": (0.34, 0, 0.5, 0.66, 0.86, 1),
                "east": (0.5, 0, 0.34, 1, 0.86, 0.66), "west": (0, 0, 0.34, 0.5, 0.86, 0.66)}
        return (stem, *(box for side, box in arms.items() if states.get(f"wall_connection_type_{side}", "none") != "none"))
    if name.endswith("_pane"):
        return ((0.44, 0, 0, 0.56, 1, 1), (0, 0, 0.44, 1, 1, 0.56))
    if name == "ladder" or name.endswith("_wall_sign") or name == "wall_sign":
        return ((0.05, 0.02, 0.02, 0.95, 0.98, 0.10),)
    return (CUBE,)


def face_vertices(box, side):
    x, y, z, xx, yy, zz = box
    return (
        ((xx, y, z), (xx, yy, z), (xx, yy, zz), (xx, y, zz)),
        ((x, y, zz), (x, yy, zz), (x, yy, z), (x, y, z)),
        ((x, yy, z), (x, yy, zz), (xx, yy, zz), (xx, yy, z)),
        ((x, y, zz), (x, y, z), (xx, y, z), (xx, y, zz)),
        ((xx, y, zz), (xx, yy, zz), (x, yy, zz), (x, y, zz)),
        ((x, y, z), (x, yy, z), (xx, yy, z), (xx, y, z)),
    )[side]


def uv_of(point, side):
    x, y, z = point
    return ((z, 1-y), (1-z, 1-y), (x, z), (x, 1-z), (1-x, 1-y), (x, 1-y))[side]


@dataclass
class Scene:
    structure: object
    batches: dict
    materials: Materials
    palette_materials: list
    bounds: tuple
    count: int
    indices: array
    opaque: tuple
    warnings: tuple = ()
    modeled: frozenset = frozenset()


class SceneAssets:
    """在同一份预览资源中复用材质索引和静态模型。"""

    def __init__(self, folder, texture_dir=None, icon_dir=None):
        self.folder = folder
        packs = tuple(_pack_roots(folder))
        self.materials = Materials([path for path, side in packs if side == "resource_packs"],
                                   [path for path, side in packs if side == "behavior_packs"],
                                   texture_dir=texture_dir, icon_dir=icon_dir)
        self.models = None

    def static_models(self, animation_time, texture_overrides):
        from .models import StaticModels, project_models

        if self.models is None:
            self.models = StaticModels(project_models(self.folder), self.materials, animation_time, texture_overrides)
        return self.models


def create_scene(structure, project_folder, *, render_custom_models=False, entities=(), animation_time=0,
                 texture_overrides=None, ambient_occlusion=False, texture_dir=None, icon_dir=None, block_light=None,
                 assets=None, chunk_interior=False):
    assets = assets or SceneAssets(project_folder, texture_dir, icon_dir)
    materials = assets.materials
    models = None
    if (render_custom_models and any(not item.name.startswith("minecraft:") for item in structure.palette)) or entities:
        models = assets.static_models(animation_time, texture_overrides)
    geometry = [models.block(item) if models and render_custom_models and not item.name.startswith("minecraft:") else ()
                for item in structure.palette]
    boxes = [shape(item) for item in structure.palette]
    cubes = [item == (CUBE,) for item in boxes]
    face_layouts = {
        layout: tuple(
            tuple((*uv_of(point, side), *point)
                  for box in layout for point in face_vertices(box, side))
            for side in range(6)
        )
        for layout in set(boxes)
    }
    modeled = frozenset(index for index, model in enumerate(geometry) if model)
    faces = []
    for index, item in enumerate(structure.palette):
        model = geometry[index]
        if model:
            by_side = {side: material for material, side, _vertices in model}
            faces.append(tuple(by_side.get(side, model[0][0]) for side in range(6)))
        else:
            faces.append(materials.block_faces(item) if boxes[index] else ())
    opaque = [cube and not any(word in block.name for word in (
        "glass", "leaves", "ice", "water", "slime", "honey"))
        for block, cube in zip(structure.palette, cubes)]
    opaque = [flag and not model for flag,model in zip(opaque,geometry)]
    ids = array("i", structure.primary)
    minimum, maximum = list(structure.size), [0, 0, 0]
    batches = defaultdict(lambda: array("f"))
    for i, index in enumerate(ids):
        if index < 0 or not (boxes[index] or index in modeled):
            alternate = structure.secondary[i] if structure.secondary else -1
            ids[i] = alternate if alternate >= 0 and (boxes[alternate] or alternate in modeled) else -1
    face_count = 0
    sx, sy, sz = structure.size
    stride = sy * sz
    count = len(ids) - ids.count(-1)
    if opaque and (len(ids) >= 32768 or chunk_interior) and min(structure.size) >= 3:
        import numpy as np

        grid = np.frombuffer(ids, dtype=np.int32).reshape(structure.size)
        solid = (grid >= 0) & np.asarray(opaque, dtype=bool)[grid]
        covered = np.zeros(grid.shape, dtype=bool)
        covered[1:-1, 1:-1, 1:-1] = (
            solid[1:-1, 1:-1, 1:-1]
            & solid[2:, 1:-1, 1:-1] & solid[:-2, 1:-1, 1:-1]
            & solid[1:-1, 2:, 1:-1] & solid[1:-1, :-2, 1:-1]
            & solid[1:-1, 1:-1, 2:] & solid[1:-1, 1:-1, :-2]
        )
        visible_mask = (grid >= 0) & ~covered
        if chunk_interior:
            # 邻区留一圈供遮挡判断，边界方块仍由所属区块绘制。
            visible_mask[[0, -1], :, :] = False
            visible_mask[:, :, [0, -1]] = False
        visible = map(int, np.flatnonzero(visible_mask.ravel()))
    else:
        visible = (i for i, index in enumerate(ids) if index >= 0)
    for i in visible:
        index = ids[i]
        x, y, z = position = structure.coordinate(i)
        for axis, coord in enumerate(position):
            if coord < minimum[axis]:
                minimum[axis] = coord
            if coord + 1 > maximum[axis]:
                maximum[axis] = coord + 1
        brightness = int(block_light[i]) if block_light is not None else 16
        shade_group = 30 * (16 - brightness)
        if geometry[index]:
            for material, side, vertices in geometry[index]:
                for u,v,x,y,z in vertices:
                    vertex = (x+position[0],y+position[1],z+position[2])
                    batches[(material,side + shade_group)].extend((u,v,*vertex))
                    for axis,coord in enumerate(vertex):
                        minimum[axis] = min(minimum[axis],coord)
                        maximum[axis] = max(maximum[axis],coord)
                face_count += 1
            if face_count > MAX_FACES:
                raise ValueError("结构可见面超过预览上限，请分段查看")
            continue
        neighbors = (ids[i+stride] if x+1 < sx else -1, ids[i-stride] if x else -1,
                     ids[i+sz] if y+1 < sy else -1, ids[i-sz] if y else -1,
                     ids[i+1] if z+1 < sz else -1, ids[i-1] if z else -1)
        layouts = face_layouts[boxes[index]]
        for side, adjacent in enumerate(neighbors):
            if adjacent >= 0 and cubes[index] and (opaque[adjacent] or index == adjacent):
                continue
            occlusion = 0
            if ambient_occlusion:
                normal = NORMALS[side]
                for direction in NORMALS:
                    if dot(normal,direction):
                        continue
                    sample = structure.index(tuple(a+b+c for a,b,c in zip(position,normal,direction)))
                    occlusion += int(sample >= 0 and ids[sample] >= 0 and opaque[ids[sample]])
            group = batches[(faces[index][side], side + 6 * occlusion + shade_group)]
            for u, v, px, py, pz in layouts[side]:
                group.extend((u, v, x+px, y+py, z+pz))
            face_count += len(boxes[index])
            if face_count > MAX_FACES:
                raise ValueError("结构可见面超过预览上限，请分段查看")
    if entities and models:
        for entry in entities:
            name = entry.get("identifier", entry.get("id"))
            pos = entry.get("Pos")
            if not isinstance(name,str) or not hasattr(pos,"values") or len(pos.values)!=3:
                continue
            position = tuple(a-b for a,b in zip(pos.values,structure.origin))
            if not all(0 <= p < n for p,n in zip(position,structure.size)):
                continue
            rotation = entry.get("Rotation")
            yaw = rotation.values[0] if hasattr(rotation,"values") and rotation.values else 0
            for material,side,vertices in models.entity(name,yaw):
                for u,v,x,y,z in vertices:
                    vertex = (x+position[0]-0.5,y+position[1],z+position[2]-0.5)
                    batches[(material,side)].extend((u,v,*vertex))
                    for axis,coord in enumerate(vertex):
                        minimum[axis] = min(minimum[axis],coord)
                        maximum[axis] = max(maximum[axis],coord)
                face_count += 1
                if face_count > MAX_FACES:
                    raise ValueError("结构可见面超过预览上限，请分段查看")
    if not face_count:
        minimum,maximum = (0,0,0), structure.size
    return Scene(structure, dict(batches), materials, faces, (tuple(minimum), tuple(maximum)), count, ids,
                 tuple(opaque), tuple(sorted(models.warnings)) if models else (), modeled)



def section_faces(scene, axis, coordinate):
    "为切层边界补上原先被相邻方块挡住的纹理。"
    structure = scene.structure
    if not 0 < coordinate < structure.size[axis]:
        return {}
    side = (0, 2, 4)[axis]
    ranges = [(coordinate - 1,) if i == axis else range(n) for i, n in enumerate(structure.size)]
    batches = defaultdict(lambda: array("f"))
    for position in product(*ranges):
        current = scene.indices[structure.index(position)]
        if current < 0 or current in scene.modeled or shape(structure.palette[current]) != (CUBE,):
            continue
        adjacent = tuple(value + (i == axis) for i, value in enumerate(position))
        neighbor = scene.indices[structure.index(adjacent)]
        if neighbor < 0 or not (scene.opaque[neighbor] or current == neighbor):
            continue
        batch = batches[(scene.palette_materials[current][side], side)]
        for point in face_vertices(CUBE, side):
            batch.extend((*uv_of(point, side), *(a + b for a, b in zip(position, point))))
    return dict(batches)


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def camera_axes(yaw, pitch):
    yaw, pitch = radians(yaw), radians(pitch)
    right = cos(yaw), 0.0, -sin(yaw)
    up = -sin(yaw)*sin(pitch), cos(pitch), -cos(yaw)*sin(pitch)
    toward = sin(yaw)*cos(pitch), sin(pitch), cos(yaw)*cos(pitch)
    return right, up, toward


def ray_interval(origin, direction, minimum, maximum):
    lo, hi = -float("inf"), float("inf")
    for start, ray, low, high in zip(origin, direction, minimum, maximum):
        if abs(ray) < 1e-9:
            if not low <= start < high:
                return None
            continue
        near, far = sorted(((low - start)/ray, (high - start)/ray))
        lo, hi = max(lo, near), min(hi, far)
    return (lo, hi) if lo < hi else None


def pick_block(structure, origin, direction, section=None):
    upper = list(structure.size)
    if section is not None:
        axis, coordinate = section
        upper[axis] = min(upper[axis], coordinate)
    hit = ray_interval(origin, direction, (0, 0, 0), upper)
    if hit is None:
        return None
    near, far = hit
    start = max(near, 0) + 1e-7
    cell = [floor(a + b * start) for a, b in zip(origin, direction)]
    plus = [1 if part > 0 else -1 for part in direction]
    delta = [abs(1 / part) if abs(part) > 1e-9 else float("inf") for part in direction]
    limits = [(coord + int(step > 0) - start_pos) / ray if abs(ray) > 1e-9 else float("inf")
              for coord, step, start_pos, ray in zip(cell, plus, origin, direction)]
    while start < far - 1e-8 and structure.index(cell) >= 0:
        if block := structure.block_at(cell):
            for box in shape(block):
                interval = ray_interval(origin, direction, tuple(cell[i] + box[i] for i in range(3)),
                                        tuple(cell[i] + box[i+3] for i in range(3)))
                if interval is not None and interval[1] > max(near, 0):
                    return tuple(cell), block
        axis = min(range(3), key=limits.__getitem__)
        start = limits[axis]
        cell[axis] += plus[axis]
        limits[axis] += delta[axis]
    return None
