"""Python 3.9+，依赖 Pillow。将静态方块模型导出到独立的网易资源包目录。

python bbmodel_to_netease_block.py chair.bbmodel out --identifier demo:chair
可导入 convert_bbmodel(source, output_dir, identifier="demo:chair")，返回可序列化的结果。
仅处理方块几何。保留原点，不自动把大型模型缩到一格。外部贴图按顺序用 --texture 指定。
"""
import argparse
import base64
import io
import json
import re
from pathlib import Path

from PIL import Image


def _vec(v, signs=(1, 1, 1)):
    x, y, z = v
    return [round(float(a) * b, 6) for a, b in zip((x, y, z), signs)]


def _box_uv(size, offset, mirror=False):
    """把 Box UV 展成与 Blockbench 逐面模式一致的四个端点。"""
    x, y, z = (int(n + 1e-6) for n in size)
    u, v = offset
    rects = {
        "east": (0, z, z, y), "north": (z, z, x, y),
        "west": (z+x, z, z, y), "south": (2*z+x, z, x, y),
        "up": (z+x, z, -x, -z), "down": (z+2*x, 0, -x, z)
    }
    if mirror:
        rects["west"], rects["east"] = rects["east"], rects["west"]
    for side, (a, b, w, h) in rects.items():
        if mirror:
            a, w = a+w, -w
        yield side, [u+a, v+b, u+a+w, v+b+h]


def _image(tex, supplied, directory):
    if supplied is not None:
        source = supplied
    elif (tex.get("source") or "").startswith("data:image/"):
        source = io.BytesIO(base64.b64decode(tex["source"].split(",", 1)[1], validate=True))
    else:
        # 不跟随模型中保存的绝对路径。默认只查找模型旁的同名图片。
        name = Path(tex.get("name") or "texture.png").name
        if not name.lower().endswith(".png"):
            name += ".png"
        source = directory / name
        if not source.is_file() or source.resolve().parent != directory.resolve():
            raise ValueError(f"找不到内嵌或同目录贴图 {name}，请指定 --texture")
    with Image.open(source) as im:
        return im.convert("RGBA")


def load_bbmodel(source, identifier="demo:model", textures=None, *, offset=None, use_ao=False):
    """读取 BBModel 4/5，返回 (网易模型字典, RGBA 图片列表)，不写盘。"""
    if not re.fullmatch(r"[a-z0-9_]+:[a-z0-9_]+", identifier):
        raise ValueError("identifier 请使用 namespace:name，只用小写字母、数字、下划线")
    source = Path(source)
    model = json.loads(source.read_bytes())
    meta = model.get("meta", {})
    java = meta.get("model_format") == "java_block"
    if offset is None:
        offset = (-8, 0, -8) if java else (0, 0, 0)

    def point(v):
        return _vec([v[i] + offset[i] for i in range(3)], (-1, 1, 1))

    def rotate(v):
        return _vec(v, (-1, -1, 1))

    texs = model.get("textures") or [{}]
    if isinstance(textures, (str, Path)):
        textures = [textures]
    if textures is not None and len(textures) != len(texs):
        raise ValueError(f"模型需要 {len(texs)} 张贴图，请按工程顺序提供")
    images = [_image(t, textures[i] if textures else None, source.parent) for i, t in enumerate(texs)]
    aliases = {str(t[k]): i for i, t in enumerate(texs) for k in ("id", "uuid") if k in t}
    res = model.get("resolution", {})
    factors = []
    for im, t in zip(images, texs):
        w = t.get("uv_width") or res.get("width") or (16 if java else im.width)
        h = t.get("uv_height") or res.get("height") or (16 if java else im.height)
        factors.append((im.width / w, im.height / h))

    def face_data(cube, size):
        faces = cube.get("faces", {})
        box = cube.get("box_uv", meta.get("box_uv", False))
        if box:
            rects = _box_uv(size, cube.get("uv_offset", [0, 0]), cube.get("mirror_uv", False))
        else:
            rects = ((side, face.get("uv")) for side, face in faces.items())
        result = {}
        for side, rect in rects:
            face = faces.get(side, {})
            ref = face.get("texture", 0)
            if ref is None or ref is False or ref == -1 or not face.get("enabled", True):
                continue
            if isinstance(ref, str):
                key = ref.lstrip("#")
                ref = aliases.get(key, int(key) if key.isdigit() else -1)
            if not isinstance(ref, int) or not 0 <= ref < len(texs):
                raise ValueError(f"{cube.get('name')} 的 {side} 面引用了未知贴图 {ref}")
            if not rect or len(rect) != 4:
                raise ValueError(f"{cube.get('name')} 的 {side} 面缺少 UV")
            u, v, r, b = rect
            if side in ("up", "down"):
                u, v, r, b = r, b, u, v
            sx, sy = factors[ref]

            def pixels(a, b):
                values = [round(a*sx, 6), round(b*sy, 6)]
                return [int(n) if n.is_integer() else n for n in values]

            data = {"uv": pixels(u, v), "uv_size": pixels(r-u, b-v)}
            if ref:
                data["texture"] = ref
            rot = (0 if box else face.get("rotation", 0)) % 360
            if rot not in (0, 90, 180, 270):
                raise ValueError(f"不支持的 UV 转角 {rot}")
            if rot:
                data["rot"] = int(rot)
            result[side] = data
        return result

    def make_cube(e):
        low, high = e["from"], e["to"]
        size = _vec([high[i]-low[i] for i in range(3)])
        if min(size) < 0:
            raise ValueError(f"{e.get('name')} 存在负尺寸，请在 Blockbench 修正")
        pad = float(e.get("inflate", 0))
        actual = _vec([n+2*pad for n in size])
        if min(actual) < 0:
            raise ValueError("inflate 导致尺寸小于零")
        origin = point([high[0]+pad, low[1]-pad, low[2]-pad])
        cube = {"origin": origin, "size": actual, "uv": face_data(e, size)}
        if any(e.get("rotation", [])):
            cube["pivot"] = point(e.get("origin", [0, 0, 0]))
            cube["rotation"] = rotate(e["rotation"])
        return cube

    elements = {e["uuid"]: e for e in model["elements"]}
    groups = {g["uuid"]: g for g in model.get("groups", [])}
    bones, names, seen = [], set(), set()

    def new_bone(group, parent):
        base = group.get("name") or "root"
        name, idx = base, 1
        while name in names:
            name = f"{base}_{idx}"
            idx += 1
        names.add(name)
        bone = {"name": name, "pivot": point(group.get("origin", [0, 0, 0])), "cubes": []}
        if parent:
            bone["parent"] = parent["name"]
        if any(group.get("rotation", [])):
            bone["rotation"] = rotate(group["rotation"])
        bones.append(bone)
        return bone

    root = None

    def walk(nodes, parent=None, enabled=True):
        nonlocal root
        for node in nodes:
            uid = node if isinstance(node, str) else node["uuid"]
            if uid in seen:
                raise ValueError(f"重复或循环引用 {uid}")
            seen.add(uid)
            if uid in elements:
                e = elements[uid]
                if not enabled or e.get("export") is False or e.get("type") in ("locator", "null_object", "camera"):
                    continue
                if e.get("type", "cube") != "cube":
                    raise ValueError(f"仅支持方块几何，发现 {e.get('type')} 类型 {e.get('name')}")
                c = make_cube(e)
                if not c["uv"]:
                    continue
                if parent is None and root is None:
                    root = new_bone({}, None)
                (parent or root)["cubes"].append(c)
            else:
                if isinstance(node, str) and uid not in groups:
                    raise ValueError(f"大纲引用了不存在的对象 {uid}")
                group = dict(groups.get(uid, {}))
                if isinstance(node, dict):
                    group.update(node)
                active = enabled and group.get("export", True)
                bone = new_bone(group, parent) if active else None
                walk(group.get("children", []), bone, active)

    walk(model.get("outliner", []))
    walk([uid for uid in elements if uid not in seen])
    if not any(b["cubes"] for b in bones):
        raise ValueError("没有可导出的立方体")
    desc = {
        "identifier": identifier, "use_ao": bool(use_ao),
        "textures": [identifier if i == 0 else f"{identifier}_{i}" for i in range(len(images))],
        "textures_descriptions": [{"width": im.width, "length": im.height} for im in images]
    }
    geometry = {"description": desc, "bones": bones}
    return {"format_version": "1.13.0", "netease:block_geometry": geometry}, images


def convert_bbmodel(source, output_dir, identifier="demo:model", textures=None, *,
                    offset=None, use_ao=False, overwrite=False):
    """导出模型、PNG、terrain_texture.json 和 blocks.json。默认禁止覆盖同名资源。"""
    doc, images = load_bbmodel(source, identifier, textures, offset=offset, use_ao=use_ao)
    geo = doc["netease:block_geometry"]
    for im in images:
        if max(im.size) > 64:
            raise ValueError(f"网易方块单张贴图上限为 64×64，实际为 {im.size}，请先在工程内拆分贴图")
    out = Path(output_dir)
    stem = identifier.replace(":", "_")
    model = out / "models" / "netease_block" / (stem + ".json")
    terrain = out / "textures" / "terrain_texture.json"
    blocks = out / "blocks.json"
    atlas = json.loads(terrain.read_bytes()) if terrain.exists() else {
        "resource_pack_name": identifier.split(":")[0], "texture_name": "atlas.terrain", "texture_data": {}}
    entries = atlas.setdefault("texture_data", {})
    mapping = json.loads(blocks.read_bytes()) if blocks.exists() else {"format_version": [1, 1, 0]}
    if not overwrite and (model.exists() or identifier in mapping):
        raise FileExistsError(f"方块或模型已存在 {identifier}")
    block = mapping.setdefault(identifier, {})
    block["netease_model"] = identifier
    block.setdefault("textures", geo["description"]["textures"][0])
    files = []
    for key in geo["description"]["textures"]:
        path = "textures/blocks/" + key.replace(":", "_")
        png = out / (path + ".png")
        if not overwrite and (key in entries or png.exists()):
            raise FileExistsError(f"贴图已存在 {key}")
        entries[key] = {"textures": path}
        files.append(png)
    payload = [(p, json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
               for p, obj in ((model, doc), (terrain, atlas), (blocks, mapping))]
    for path, im in zip(files, images):
        path.parent.mkdir(parents=True, exist_ok=True)
        im.save(path, "PNG")
    for path, content in payload:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return {"model": str(model), "textures": list(map(str, files)), "terrain": str(terrain),
            "blocks": str(blocks), "identifier": identifier, "bones": len(geo["bones"]),
            "cubes": sum(len(b["cubes"]) for b in geo["bones"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("output_dir")
    parser.add_argument("--identifier", required=True, help="方块标识符，如 demo:chair")
    parser.add_argument("--texture", dest="textures", action="append", help="覆盖贴图，可重复指定")
    parser.add_argument("--offset", type=float, nargs=3, help="镜像前的 XYZ 平移，Java 方块默认 -8 0 -8")
    parser.add_argument("--use-ao", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    try:
        print(json.dumps(convert_bbmodel(**vars(parser.parse_args())), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
