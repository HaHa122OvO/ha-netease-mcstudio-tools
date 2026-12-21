"""静态立方体模型的透明正交渲染。Python 3.9+，依赖 numpy、Pillow>=9.1

python model_renderer.py mob.geo.json mob.png -t skin.png --yaw 30 --pitch 14
python model_renderer.py model.bbmodel icon.png --size 512 --aa 2
支持 Bedrock 新旧几何、网易方块模型。直接读取 .bbmodel 需同目录的转换脚本。
render_model() 返回 PIL 图片，render_entity() 可写 PNG 并返回可序列化的元数据。
角度单位为度，yaw=0 为正面，pitch>0 为俯视。无动画、材质着色器和 Molang 求值。
"""
import argparse
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image


def _geometry(doc, identifier):
    if "netease:block_geometry" in doc:
        models = [doc["netease:block_geometry"]]
    elif "minecraft:geometry" in doc:
        models = doc["minecraft:geometry"]
    elif "bones" in doc:
        models = [doc]
    else:
        models = [dict(v, description={"identifier": k, "texture_width": v.get("texturewidth", 64),
                                      "texture_height": v.get("textureheight", 32)})
                  for k, v in doc.items() if k.startswith("geometry.") and isinstance(v, dict)]
    if identifier:
        models = [g for g in models if g.get("description", {}).get("identifier") == identifier]
    if len(models) != 1:
        raise ValueError("没有匹配的几何或有多个模型，请用 --identifier 指定唯一几何")
    return models[0]


def _load(source, textures, identifier):
    if isinstance(textures, (str, Path, Image.Image)):
        textures = [textures]
    if not isinstance(source, dict) and Path(source).suffix.lower() == ".bbmodel":
        if __package__:
            from .bbmodel_to_netease_block import load_bbmodel
        else:
            from bbmodel_to_netease_block import load_bbmodel
        doc, images = load_bbmodel(source, textures=textures)
        return _geometry(doc, None), images
    doc = source if isinstance(source, dict) else json.loads(Path(source).read_bytes())
    model = _geometry(doc, identifier)
    if not textures:
        raise ValueError("几何 JSON 需要用 -t 提供贴图，多贴图按顺序重复 -t")
    images = []
    for texture in textures:
        if isinstance(texture, Image.Image):
            images.append(texture.convert("RGBA"))
        else:
            with Image.open(texture) as im:
                images.append(im.convert("RGBA"))
    return model, images


def _transform(obj):
    # Bedrock 导出时 X 坐标取反，先在 Blockbench 空间旋转，再映回几何坐标。
    pivot = np.asarray(obj.get("pivot", [0, 0, 0]), dtype=float)
    x, y, z = np.radians(obj.get("rotation", [0, 0, 0])) * [-1, -1, 1]
    a, b, c = np.cos([x, y, z])
    i, j, k = np.sin([x, y, z])
    rx = np.array([[1, 0, 0], [0, a, -i], [0, i, a]])
    ry = np.array([[b, 0, j], [0, 1, 0], [-j, 0, b]])
    rz = np.array([[c, -k, 0], [k, c, 0], [0, 0, 1]])
    flip = np.diag([-1., 1., 1.])
    mat = np.eye(4)
    mat[:3, :3] = flip @ rz @ ry @ rx @ flip
    mat[:3, 3] = pivot - mat[:3, :3] @ pivot
    return mat


def _camera(yaw, pitch):
    y, p = np.radians([yaw, pitch])
    a, b = math.cos(y), math.sin(y)
    c, d = math.cos(p), math.sin(p)
    return np.array([[a, 0, -b], [-b*d, -c, -a*d], [-b*c, d, -a*c]])


def _box_uv(size, uv, mirror):
    x, y, z = (int(n + 1e-6) for n in size)
    u, v = uv
    layout = {
        "east": (0, z, z, y), "north": (z, z, x, y),
        "west": (z+x, z, z, y), "south": (2*z+x, z, x, y),
        "up": (z, 0, x, z), "down": (z+x, z, x, -z)
    }
    if mirror:
        layout["west"], layout["east"] = layout["east"], layout["west"]
    result = {}
    for side, (a, b, w, h) in layout.items():
        if mirror:
            a, w = a+w, -w
        result[side] = {"uv": [u+a, v+b], "uv_size": [w, h]}
    return result


# 顶点索引的低三位依次表示 X、Y、Z 是否取最大值。每面列出左上、右上、左下。
_CORNERS = np.array([[i & 1, (i >> 1) & 1, i >> 2] for i in range(8)])
_FACES = {"north": [2, 3, 0], "south": [7, 6, 5], "east": [6, 2, 4],
          "west": [3, 7, 1], "up": [6, 7, 2], "down": [0, 1, 4]}


def _quads(geo, camera, hidden, shade, *, cull=True):
    bones = {b["name"]: b for b in geo["bones"]}
    if len(bones) != len(geo["bones"]):
        raise ValueError("骨骼名重复")
    cache, stack = {}, set()

    def matrix(name):
        if name in cache:
            return cache[name]
        if name not in bones or name in stack:
            raise ValueError(f"缺少父骨骼或骨骼循环引用 {name}")
        stack.add(name)
        bone = bones[name]
        parent = matrix(bone["parent"]) if bone.get("parent") else np.eye(4)
        stack.remove(name)
        if name in hidden or parent is None:
            cache[name] = None
        else:
            cache[name] = parent @ _transform(bone)
        return cache[name]

    for name, bone in bones.items():
        world = matrix(name)
        if world is None:
            continue
        if bone.get("poly_mesh"):
            raise ValueError("不支持 poly_mesh 网格")
        for box in bone.get("cubes", []):
            size = np.array(box["size"], dtype=float)
            pad = box.get("inflate", bone.get("inflate", 0))
            xyz = np.array(box["origin"]) - pad + _CORNERS * (size + 2*pad)
            mat = world @ _transform(box) if box.get("rotation") else world
            vertices = (xyz @ mat[:3, :3].T + mat[:3, 3]) @ camera.T
            faces = box.get("uv", [0, 0])
            if not isinstance(faces, dict):
                faces = _box_uv(size, faces, box.get("mirror", bone.get("mirror", False)))
            for side, face in faces.items():
                if side not in _FACES or not face:
                    continue
                tri = vertices[_FACES[side]]
                normal = np.cross(tri[1]-tri[0], tri[2]-tri[0])
                if cull and normal[2] <= 1e-10:
                    continue
                area = np.linalg.norm(normal)
                if area <= 1e-10:
                    continue
                normal /= area
                light = 1.0
                if shade:
                    light = min(1.09, 0.68 + 0.42 * max(0., normal @ [-.38, -.68, .63]))
                dims = size[[0, 2]] if side in ("up", "down") else size[[2 if side in ("east", "west") else 0, 1]]
                uv = np.array(face["uv"], dtype=float)
                wh = np.array(face.get("uv_size", dims), dtype=float)
                rot = int(face.get("uv_rotation", face.get("rot", 0))) % 360
                if rot % 90:
                    raise ValueError("UV 转角必须是 90 的倍数")
                texture = face.get("texture", box.get("texture", bone.get("texture", 0)))
                yield tri, uv, wh, rot, int(texture), light


def _fragments(tri, edge):
    """正交投影下四边形可直接求逆，不切成两片，避免对角线缝隙。"""
    a, b, c = tri
    u, v = b-a, c-a
    points = np.array([a, b, c, b+c-a])
    x0, y0 = np.maximum(0, np.floor(points[:, :2].min(0)).astype(int))
    x1, y1 = np.minimum(edge, np.ceil(points[:, :2].max(0)).astype(int))
    if x0 >= x1 or y0 >= y1:
        return
    det = u[0]*v[1]-u[1]*v[0]
    for row in range(y0, y1, 128):
        sy, sx = np.ogrid[row:min(row+128, y1), x0:x1]
        dx, dy = sx+.5-a[0], sy+.5-a[1]
        s = (dx*v[1]-dy*v[0])/det
        t = (dy*u[0]-dx*u[1])/det
        yi, xi = np.nonzero((s >= -1e-9) & (s <= 1+1e-9) & (t >= -1e-9) & (t <= 1+1e-9))
        if not len(xi):
            continue
        s, t = s[yi, xi], t[yi, xi]
        depth = a[2]+s*u[2]+t*v[2]
        yield (yi+row)*edge+xi+x0, depth, s, t


def _rotate_uv(s, t, rotation):
    if rotation == 90:
        return t, 1-s
    if rotation == 180:
        return 1-s, 1-t
    if rotation == 270:
        return 1-t, s
    return s, t


def _texture_resolution(geo, index, image):
    desc = geo.get("description", {})
    resolutions = desc.get("textures_descriptions", [])
    info = resolutions[index] if index < len(resolutions) else {}
    return (info.get("width", desc.get("texture_width", 16 if "textures" in desc else image.width)),
            info.get("length", desc.get("texture_height", 16 if "textures" in desc else image.height)))


def _quad_vertices(tri, uv, size, rotation, resolution):
    """返回四个角的坐标和归一化 UV，供 OpenGL 预览和导出使用。"""
    corners = np.vstack((tri, tri[1] + tri[2] - tri[0]))
    u, v = _rotate_uv(np.array([0, 1, 0, 1]), np.array([0, 0, 1, 1]), rotation)
    uv = (uv + np.column_stack((u, v)) * size) / resolution
    return corners, uv


def _blend(buffer, depth, layers):
    """半透明片元按像素、深度排序后从后向前叠加。"""
    if not layers:
        return
    indices, z, colors = (np.concatenate(parts) for parts in zip(*layers))
    visible = z > depth[indices]
    if not np.any(visible):
        return
    idx, z, colors = indices[visible], z[visible], colors[visible]
    order = np.lexsort((z, idx))
    idx, colors = idx[order], colors[order]
    while len(idx):
        first = np.r_[True, idx[1:] != idx[:-1]]
        dst = buffer[idx[first]].astype(float)
        src = colors[first].astype(float)
        a = src[:, 3:4]/255
        b = dst[:, 3:4]/255*(1-a)
        dst[:, :3] = (src[:, :3]*a + dst[:, :3]*b)/(a+b)
        dst[:, 3:4] = (a+b)*255
        buffer[idx[first]] = np.rint(dst).astype(np.uint8)
        idx, colors = idx[~first], colors[~first]


def render_model(source, textures=None, *, identifier=None, yaw=28, pitch=14, size=512,
                 padding=0.06, aa=2, shade=True, hidden=(), trim=False, accelerate=False):
    """返回透明 RGBA 图片。source 可传文件路径或几何字典，textures 可传路径或 PIL 图片列表。"""
    if not (isinstance(size, int) and size > 0 and aa in (1, 2, 3, 4) and size*aa <= 4096):
        raise ValueError("size 必须为正整数，aa 为 1~4，size × aa 不超过 4096")
    if not 0 <= padding < .5:
        raise ValueError("padding 为单侧留白比例，须在 [0, 0.5) 内")
    geo, images = _load(source, textures, identifier)
    resolutions = [_texture_resolution(geo, i, image) for i, image in enumerate(images)]
    if any(not np.isfinite(resolution).all() or min(resolution) <= 0 for resolution in resolutions):
        raise ValueError("贴图尺寸无效")
    quads = list(_quads(geo, _camera(yaw, pitch), set(hidden), shade))
    if not quads:
        raise ValueError("当前视角下没有可见面")
    edge = size*aa
    corners = np.array([q[0] for q in quads])[:, :, :2]
    extra = corners[:, 1]+corners[:, 2]-corners[:, 0]
    points = np.vstack([corners.reshape(-1, 2), extra])
    center = (points.min(0)+points.max(0))/2
    scale = edge*(1-2*padding)/np.ptp(points, axis=0).max()
    for tri, _, _, _, index, _ in quads:
        if not 0 <= index < len(images):
            raise ValueError(f"缺少索引为 {index} 的贴图")
        tri[:, :2] = (tri[:, :2]-center)*scale+edge/2
    image = None
    if accelerate and __package__ and all(not any(im.getchannel("A").histogram()[1:-1]) for im in images):
        try:
            from .model_export_gl import rasterize
            image = rasterize(quads, images, resolutions, edge)
        except (OSError, ValueError, ImportError, MemoryError):
            # 即使没有图形驱动，也能按原有规则导出图片。
            pass
    if image is None:
        maps = [(np.asarray(im), im.width/tw, im.height/th) for im, (tw, th) in zip(images, resolutions)]
        image = _rasterize(quads, maps, edge)
    if aa > 1:
        image = image.resize((size, size), Image.Resampling.LANCZOS)
    bounds = image.getbbox()
    if not bounds:
        raise ValueError("结果完全透明，请检查贴图、UV 和视角")
    return image.crop(bounds) if trim else image


def _rasterize(quads, maps, edge):
    """供纯 CPU 环境和需要逐像素混合的半透明贴图使用。"""
    depth = np.full(edge*edge, -np.inf)
    rgba = np.zeros((edge*edge, 4), dtype=np.uint8)
    layers = []
    for tri, uv, wh, rot, index, light in quads:
        img, sx, sy = maps[index]
        for idx, z, s, t in _fragments(tri, edge):
            s, t = _rotate_uv(s, t, rot)
            x = np.floor((uv[0]+s.clip(1e-8, 1-1e-8)*wh[0])*sx).astype(int).clip(0, img.shape[1]-1)
            y = np.floor((uv[1]+t.clip(1e-8, 1-1e-8)*wh[1])*sy).astype(int).clip(0, img.shape[0]-1)
            colors = img[y, x]
            if light != 1:
                colors[:, :3] = np.minimum(255, np.rint(colors[:, :3]*light))
            alpha = colors[:, 3]
            solid = (alpha == 255) & (z > depth[idx])
            rgba[idx[solid]] = colors[solid]
            depth[idx[solid]] = z[solid]
            translucent = (alpha > 0) & (alpha < 255)
            if translucent.any():
                layers.append((idx[translucent], z[translucent], colors[translucent]))
    _blend(rgba, depth, layers)
    return Image.fromarray(rgba.reshape(edge, edge, 4))


def render_entity(source, texture, output, **options):
    """给命令行和 MCP 的写文件接口。使用 BBModel 内嵌贴图时 texture 传 None。"""
    target = Path(output)
    if target.suffix.lower() != ".png":
        raise ValueError("输出文件需要 .png 后缀")
    inputs = texture if isinstance(texture, (tuple, list)) else [texture]
    if any(isinstance(p, (str, Path)) and Path(p).resolve() == target.resolve() for p in inputs):
        raise ValueError("输出路径不能与输入贴图相同")
    image = render_model(source, texture, accelerate=True, **options)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "PNG", compress_level=1)
    return {"path": str(target), "width": image.width, "height": image.height, "bounds": image.getbbox()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("output")
    parser.add_argument("-t", "--texture", action="append", help="贴图路径，可重复传入")
    parser.add_argument("--identifier", help="多几何 JSON 中的 geometry.xxx")
    parser.add_argument("--size", type=int, default=512)
    parser.add_argument("--yaw", type=float, default=28)
    parser.add_argument("--pitch", type=float, default=14)
    parser.add_argument("--aa", type=int, default=2, help="超采样倍率，1 为像素风")
    parser.add_argument("--padding", type=float, default=.06)
    parser.add_argument("--hide", dest="hidden", action="append", default=[], help="隐藏骨骼及子树，可重复")
    parser.add_argument("--no-shade", dest="shade", action="store_false")
    parser.add_argument("--trim", action="store_true", help="裁掉透明边缘")
    try:
        print(json.dumps(render_entity(**vars(parser.parse_args())), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
        parser.error(str(exc))
