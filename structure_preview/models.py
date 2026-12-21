"""Resolve static Bedrock block and client-entity geometry from project packs."""
from dataclasses import dataclass, field
from functools import lru_cache
from math import cos, isfinite, radians, sin
from pathlib import Path
import re

from mod_editor.documents import _pack_roots
from json_ui_editor.model import safe_files

from .scene import DIRECTIONS, face_vertices, json_file


@dataclass
class ModelCatalog:
    blocks: dict = field(default_factory=dict)
    registry: dict = field(default_factory=dict)
    clients: dict = field(default_factory=dict)
    geometries: dict = field(default_factory=dict)
    controllers: dict = field(default_factory=dict)
    animations: dict = field(default_factory=dict)
    materials: dict = field(default_factory=dict)

    def describe(self, name):
        block = self.blocks.get(name, {})
        registry = self.registry.get(name, {})
        client = registry.get("client_entity")
        client_name = client.get("identifier", name) if isinstance(client, dict) else name
        desc = self.clients.get(client_name, {})
        components = block.get("components", {})
        geometry = components.get("minecraft:geometry")
        if isinstance(geometry, dict):
            geometry = geometry.get("identifier")
        textures = desc.get("textures", {})
        geometries = desc.get("geometry", {})
        controller_names = desc.get("render_controllers", [])
        controller = next((self.controllers[key] for key in controller_names
                           if isinstance(key, str) and key in self.controllers), {})
        if isinstance(controller.get("geometry"), str) and controller["geometry"].lower().startswith("geometry."):
            geometry = geometries.get(controller["geometry"].split(".", 1)[1], geometry)
        if not geometry and geometries:
            geometry = geometries.get("default", next(iter(geometries.values())))
        selected_texture = next((value for value in controller.get("textures", []) if isinstance(value, str)
                                 and value.lower().startswith("texture.")), "")
        texture = textures.get(selected_texture.split(".")[-1], textures.get("default", next(iter(textures.values()), "")))
        keys = ("netease:aabb", "minecraft:collision_box", "netease:face_directional", "minecraft:transformation",
                "minecraft:material_instances", "minecraft:light_emission", "minecraft:geometry",
                "minecraft:block_light_emission", "netease:solid")
        return {
            "block": name, "registered": name in self.blocks or name in self.registry,
            "geometry": geometry, "geometry_definition": self.geometries.get(geometry),
            "client_entity": client_name if desc else None, "texture": texture, "textures": textures,
            "materials": desc.get("materials", {}), "render_controllers": controller_names,
            "animations": desc.get("animations", {}), "registry": registry,
            "properties": {key: components[key] for key in keys if key in components},
            "states": block.get("description", {}).get("states", block.get("description", {}).get("properties", {})),
            "variants": block.get("permutations", []),
        }


def project_models(folder):
    catalog = ModelCatalog()
    for pack, side in _pack_roots(Path(folder)):
        if side == "behavior_packs":
            for group in ("blocks", "netease_blocks"):
                for path in safe_files(pack / group, {".json"}):
                    value = json_file(path).get("minecraft:block", {})
                    name = value.get("description", {}).get("identifier")
                    if isinstance(name, str):
                        catalog.blocks.setdefault(name, value)
            continue
        for name, item in json_file(pack / "blocks.json").items():
            if isinstance(item, dict):
                catalog.registry.setdefault(name, item)
        for path in safe_files(pack / "entity", {".json"}):
            desc = json_file(path).get("minecraft:client_entity", {}).get("description", {})
            name = desc.get("identifier")
            if isinstance(name, str):
                catalog.clients.setdefault(name, desc)
        for path in safe_files(pack / "models", {".json"}):
            content = json_file(path)
            for model in content.get("minecraft:geometry", []):
                name = model.get("description", {}).get("identifier")
                if isinstance(name, str):
                    catalog.geometries.setdefault(name, model)
            for name, model in content.items():
                if name.startswith("geometry.") and isinstance(model, dict):
                    catalog.geometries.setdefault(name, model)
        for directory, field_name, result in (
            ("render_controllers", "render_controllers", catalog.controllers),
            ("animations", "animations", catalog.animations), ("materials", "materials", catalog.materials),
        ):
            for path in safe_files(pack / directory, {".json", ".material"}):
                for name, value in json_file(path).get(field_name, {}).items():
                    result.setdefault(name, value)
    return catalog


STATE_TEST = re.compile(r"(?:q|query)\.(?:block_state|block_property)\(['\"]([^'\"]+)['\"]\)\s*(==|!=)\s*(.+)")


def match_states(condition, states):
    if condition in ("1","true"):
        return True
    if condition in ("0","false"):
        return False
    if not isinstance(condition,str):
        return None
    if " || " in condition:
        parts = [match_states(item,states) for item in condition.split(" || ")]
        return True if True in parts else None if None in parts else False
    if " && " in condition:
        parts = [match_states(item,states) for item in condition.split(" && ")]
        return False if False in parts else None if None in parts else True
    match = STATE_TEST.fullmatch(condition.strip())
    if not match:
        return None
    name,operation,expected = match.groups()
    expected=expected.strip()
    if len(expected)>=2 and expected[0]==expected[-1] and expected[0] in ("'",'"'):
        value=expected[1:-1]
    elif expected in ("true","false"):
        value=expected=="true"
    else:
        try:
            value=int(expected)
        except ValueError:
            return None
    return (states.get(name)==value) == (operation=="==")


def numeric_vector(value, default=(0, 0, 0)):
    if isinstance(value, (list, tuple)) and len(value) == 3 and all(
        type(v) in (float, int) and isfinite(v) for v in value
    ):
        return tuple(value)
    return default


@lru_cache(maxsize=512)
def rotation_terms(rotation):
    return tuple((cos(angle), sin(angle)) for angle in map(radians, rotation))


def rotate(point, pivot, rotation):
    x, y, z = (a-b for a,b in zip(point, pivot))
    (a, b), (c, d), (e, f) = rotation_terms(rotation)
    y, z = y*a-z*b, y*b+z*a
    x, z = x*c+z*d, -x*d+z*c
    x, y = x*e-y*f, x*f+y*e
    return tuple(a+b for a,b in zip((x,y,z),pivot))


def sample(value, time, default):
    if not isinstance(value, dict):
        if type(value) in (int, float):
            return (value,) * 3 if isfinite(value) else default
        return numeric_vector(value, default)
    keys = []
    for key, raw in value.items():
        try:
            tick = float(key)
        except ValueError:
            continue
        if isinstance(raw, dict):
            raw = raw.get("post", raw.get("pre"))
        keys.append((tick, numeric_vector(raw, default)))
    if not keys:
        return default
    keys.sort()
    before = next(((t,v) for t,v in reversed(keys) if t <= time), keys[0])
    after = next(((t,v) for t,v in keys if t > time), keys[-1])
    if after[0] == before[0]:
        return before[1]
    fraction = (time-before[0])/(after[0]-before[0])
    return tuple(a+(b-a)*fraction for a,b in zip(before[1],after[1]))


def uv_rects(value, size, mirror):
    if isinstance(value, dict):
        return {side: (*coordinates["uv"], *coordinates.get("uv_size", (
            size[1] if side in ("up","down") else size[0], size[2]
        ))) for side, coordinates in value.items() if isinstance(coordinates, dict) and "uv" in coordinates}
    u,v = value if isinstance(value,(list,tuple)) and len(value)==2 else (0,0)
    w,h,d = size
    positions = {
        "west": (0,d,d,h), "north": (d,d,w,h), "east": (d+w,d,d,h), "south": (2*d+w,d,w,h),
        "up": (d,0,w,d), "down": (d+w,0,w,d),
    }
    result = {side: (u+a,v+b,c,e) for side,(a,b,c,e) in positions.items()}
    if mirror:
        result["east"], result["west"] = result["west"], result["east"]
        result = {side:(a+c,b,-c,d) for side,(a,b,c,d) in result.items()}
    return result


class StaticModels:
    def __init__(self, catalog, materials, time=0, texture_overrides=None):
        self.catalog = catalog
        self.materials = materials
        self.time = time
        self.overrides = texture_overrides or {}
        self.warnings = set()

    def block(self, block):
        info = self.catalog.describe(block.name)
        for permutation in info["variants"]:
            active = match_states(permutation.get("condition"),block.states)
            if active is None:
                self.warnings.add(f"{block.name} 含动态 Molang 条件，采用可解析的静态组件")
            elif active:
                components=permutation.get("components",{})
                info["properties"].update(components)
                if geometry:=components.get("minecraft:geometry"):
                    name=geometry.get("identifier") if isinstance(geometry,dict) else geometry
                    info["geometry"]=name
                    info["geometry_definition"]=self.catalog.geometries.get(name)
        if not info["geometry_definition"]:
            if info["geometry"] or info["client_entity"]:
                self.warnings.add(f"{block.name} 缺少静态几何定义")
            return ()
        components = info["properties"]
        light = components.get("minecraft:light_emission", components.get("minecraft:block_light_emission", 0))
        transform = components.get("minecraft:transformation", {})
        if not isinstance(transform, dict):
            transform = {}
        return self.geometry(info, block.states, transform=transform, emissive=bool(light))

    def entity(self, name, yaw):
        client = self.catalog.clients.get(name)
        if client is None:
            self.warnings.add(f"{name} 缺少实体模型")
            return ()
        return self.geometry(self.catalog.describe(name), {}, yaw=yaw)

    def geometry(self, info, states, transform=None, emissive=False, yaw=None):
        model = info["geometry_definition"]
        if not isinstance(model, dict):
            return ()
        name = info["block"]
        if any(not isinstance(item, str) for item in info["render_controllers"]):
            self.warnings.add(f"{name} 的条件变种预览使用可解析的静态材质")
        texture = self.overrides.get(name, info["texture"])
        if not texture:
            instances = info["properties"].get("minecraft:material_instances", {})
            default = instances.get("*", {}) if isinstance(instances, dict) else {}
            texture = default.get("texture") if isinstance(default, dict) else None
        texture = texture or info["registry"].get("textures")
        material = self.materials.resolve((texture,), 0, None, name)
        if material is None:
            return ()
        if emissive:
            glowing = (material[0], material[1], "emissive")
            self.materials.images[glowing] = self.materials.images[material]
            self.materials.labels[glowing] = self.materials.labels[material]
            material = glowing
        desc = model.get("description", {})
        width = desc.get("texture_width", model.get("texturewidth", 64)) or 64
        height = desc.get("texture_height", model.get("textureheight", 64)) or 64
        bones = {item["name"]:item for item in model.get("bones", []) if isinstance(item,dict) and "name" in item}
        anims = [self.catalog.animations[key] for key in info["animations"].values() if isinstance(key,str)
                 and key in self.catalog.animations]
        transform = transform or {}
        scale = numeric_vector(transform.get("scale"), (1,1,1))
        shift = numeric_vector(transform.get("translation"))
        turn = numeric_vector(transform.get("rotation"))
        if yaw is None:
            direction = states.get("minecraft:cardinal_direction", states.get("cardinal_direction"))
            yaw = {"south":0,"west":90,"north":180,"east":270}.get(direction)
            if yaw is None:
                value = states.get("direction", states.get("facing_direction"))
                yaw = ((int(value)*90) % 360 if type(value) is int else 0)
        turn_with_yaw = (turn[0], turn[1]+yaw, turn[2])
        poses = {}
        # 骨骼和动画姿势对本次渲染的全部顶点相同，只计算一次。
        for member, holder in bones.items():
            pivot = numeric_vector(holder.get("pivot"))
            rotation = numeric_vector(holder.get("rotation"))
            translation = (0,0,0)
            scaling = (1,1,1)
            for animation in anims:
                channel = animation.get("bones", {}).get(member,{})
                rotation = tuple(a+b for a,b in zip(rotation,sample(channel.get("rotation"),self.time,(0,0,0))))
                translation = tuple(a+b for a,b in zip(translation,sample(channel.get("position"),self.time,(0,0,0))))
                scaling = tuple(a*b for a,b in zip(scaling,sample(channel.get("scale"),self.time,(1,1,1))))
            poses[member] = pivot, rotation, translation, scaling
        faces = []
        for bone_name, bone in bones.items():
            parents = []
            current = bone_name
            while current in bones and current not in parents:
                parents.append(current)
                current = bones[current].get("parent")
            chain = [poses[member] for member in parents]
            for cube in bone.get("cubes", []):
                x,y,z = numeric_vector(cube.get("origin"))
                w,h,d = numeric_vector(cube.get("size"))
                inflation = cube.get("inflate", bone.get("inflate",0))
                if not isinstance(inflation,(float,int)) or not isfinite(inflation):
                    inflation = 0
                bounds = (x-inflation,y-inflation,z-inflation,x+w+inflation,y+h+inflation,z+d+inflation)
                coords = uv_rects(cube.get("uv"), (w,h,d), cube.get("mirror",bone.get("mirror",False)))
                cube_pivot = numeric_vector(cube.get("pivot"), poses[bone_name][0])
                cube_rotation = numeric_vector(cube.get("rotation"))
                transformed = {}
                for side,key in enumerate(DIRECTIONS):
                    if key not in coords:
                        continue
                    u,v,du,dv = coords[key]
                    if not du or not dv:
                        continue
                    vertices = []
                    uv = ((u,v+dv),(u,v),(u+du,v),(u+du,v+dv)) if side not in (2,3) else (
                        (u,v),(u,v+dv),(u+du,v+dv),(u+du,v))
                    for (s,t), vertex in zip(uv,face_vertices(bounds,side)):
                        if vertex not in transformed:
                            point = rotate(vertex, cube_pivot, cube_rotation)
                            for pivot, rotation, translation, scaling in chain:
                                point = tuple((p-a)*b+a for p,a,b in zip(point,pivot,scaling))
                                point = tuple(a+b for a,b in zip(rotate(point,pivot,rotation),translation))
                            point = tuple(a*b/16 for a,b in zip(point,scale))
                            point = rotate(point,(0,0,0),turn_with_yaw)
                            transformed[vertex] = tuple(a+b+c for a,b,c in zip(point,shift,(0.5,0,0.5)))
                        vertices.append((s/width,t/height,*transformed[vertex]))
                    faces.append((material,side,vertices))
        return tuple(faces)
