"""渲染结构范围、切层和多结构布局，并保存 PNG。"""
from array import array
from collections import OrderedDict
from hashlib import sha256
from io import BytesIO
from itertools import product
from math import ceil, isfinite, sqrt
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

from structure_preview.nbt import Structure
from structure_preview.operations import AXES, block_id, revision, vector
from .structure_commands import boolean, combine, number, open_edit


RENDER_OPTIONS = ("view", "yaw", "pitch", "width", "height", "from", "to", "min_y", "max_y", "show_grid",
                  "show_bounds", "hide_roof", "hidden_blocks", "render_custom_models", "render_entities",
                  "ambient_occlusion", "lighting", "transparent_background", "animation_time",
                  "texture_overrides", "texture_dir", "section_axis", "section_coordinate", "overwrite", "inline", "output")
VIEWS = ("front", "back", "left", "right", "top", "bottom", "isometric", "orthographic",
         "perspective", "sheet", "section", "floor_plan")
CACHE = OrderedDict()
CACHE_BYTES = 24 * 1024 * 1024
CACHE_LOCK = Lock()
SCENE_CACHE = OrderedDict()
SCENE_CACHE_BYTES = 48 * 1024 * 1024


def image_bytes(image):
    with BytesIO() as output:
        image.save(output, format="PNG", compress_level=1)
        return output.getvalue()


def render_bounds(edit, args):
    low, high = map(list, edit.region(args.get("from"), args.get("to")))
    if "min_y" in args:
        low[1] = max(low[1], number(args["min_y"], "min_y", 0, edit.size[1]-1))
    if "max_y" in args:
        high[1] = min(high[1], number(args["max_y"], "max_y", 0, edit.size[1]-1))
    if boolean(args, "hide_roof"):
        high[1] -= 1
    if args.get("view") == "section" or "section_coordinate" in args:
        axis = args.get("section_axis", "y")
        if axis not in AXES:
            raise ValueError("section_axis 应为 x、y 或 z")
        index = AXES.index(axis)
        high[index] = min(high[index], number(args.get("section_coordinate", (low[index]+high[index])//2),
                                               "section_coordinate", 0, edit.size[index]-1))
    if args.get("view") == "floor_plan" and "max_y" not in args:
        high[1] = low[1]
    if any(a>b for a,b in zip(low,high)):
        raise ValueError("指定的渲染范围为空")
    return tuple(low),tuple(high)


def visible_structure(edit, low, high, hidden):
    source = edit.preview()
    size = tuple(b-a+1 for a,b in zip(low,high))
    origin = tuple(a+b for a,b in zip(source.origin,low))
    banned = {i for i,block in enumerate(source.palette) if block.name in hidden}
    if not banned and low == (0,0,0) and size == source.size:
        return source
    def copy(layer):
        return array("i",(layer[n] if layer[n] not in banned else -1
                         for point in product(*(range(a,b+1) for a,b in zip(low,high)))
                         if (n := source.index(point)) >= 0))
    return Structure(size,origin,copy(source.primary),
                     copy(source.secondary) if source.secondary else array("i"),source.palette)


def save_png(output, png, overwrite):
    if not isinstance(output, str):
        raise ValueError("PNG 输出位置应为绝对路径")
    target = Path(output)
    if not target.is_absolute() or target.suffix.lower() != ".png":
        raise ValueError("PNG 输出位置应为以 .png 结尾的绝对路径")
    from mod_editor.documents import linked
    if linked(target) or (target.exists() and not overwrite):
        raise ValueError("PNG 输出文件已存在或是链接")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=target.parent,prefix=".ha-render-",delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(png)
        if linked(target):
            raise ValueError("PNG 输出不能是链接")
        if overwrite:
            os.replace(temporary,target)
        elif os.name == "nt":
            temporary.rename(target)
        else:
            os.link(temporary,target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return str(target)


def asset_files(base):
    """利用目录枚举返回的文件属性生成缓存签名，避免逐个路径查询磁盘。"""
    pending = [base]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                ordered = sorted(entries, key=lambda entry: entry.name)
        except OSError:
            continue
        for entry in ordered:
            try:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                elif not (entry.is_symlink() and entry.is_dir()):
                    stat = entry.stat()
                    yield entry.path, stat.st_mtime_ns, stat.st_size
            except FileNotFoundError:
                continue


def stamp(folder, *, models):
    from mod_editor.documents import _pack_roots
    from structure_preview.scene import vanilla_packs
    packs = [item[0] for item in _pack_roots(folder)]
    packs.extend(vanilla_packs())
    result = []
    for pack in packs:
        for directory in ("textures","models","entity","render_controllers","materials","animations","blocks","netease_blocks"):
            if directory not in ("textures","blocks","netease_blocks") and not models:
                continue
            result.extend(asset_files(pack/directory))
        p = pack/"blocks.json"
        if p.is_file():
            info = p.stat()
            result.append((str(p),info.st_mtime_ns,info.st_size))
    return sha256(repr(result).encode()).digest()


def render_file(project, args, document=None, edit=None, *, asset_signatures=None):
    if edit is None:
        document, edit = open_edit(project, args.get("path"))
    from structure_preview.render import render_image
    from structure_preview.scene import create_scene
    output = args.get("output")
    inline = boolean(args,"inline",True)
    overwrite = boolean(args,"overwrite")
    if not inline and output is None:
        raise ValueError("请选择返回图片或提供 PNG 输出位置")
    view = args.get("view","isometric")
    if view not in VIEWS:
        raise ValueError("未知渲染视角")
    width = number(args.get("width",960),"width",64,2048)
    height = number(args.get("height",720),"height",64,2048)
    options = {key:boolean(args,key,key in ("lighting","render_custom_models"))
               for key in ("show_grid","show_bounds","ambient_occlusion","lighting","transparent_background",
                           "render_custom_models","render_entities")}
    for key in ("yaw","pitch","animation_time"):
        if key not in args:
            continue
        value = args[key]
        if type(value) not in (int,float) or not isfinite(value):
            raise ValueError(f"{key} 应为有限数字")
        options[key] = value
    if not -90 <= options.get("pitch",0) <= 90:
        raise ValueError("pitch 应在 -90 到 90 度之间")
    if options.get("animation_time",0) < 0:
        raise ValueError("animation_time 不得小于零")
    overrides = args.get("texture_overrides",{})
    if not isinstance(overrides,dict) or any(not isinstance(value,str) for value in overrides.values()):
        raise ValueError("texture_overrides 应为方块标识到贴图路径的对象")
    hidden = args.get("hidden_blocks",[])
    if not isinstance(hidden,list):
        raise ValueError("hidden_blocks 应为方块标识数组")
    hidden = {block_id(item) for item in hidden}
    low, high = render_bounds(edit,args)
    cache_key = scene_key = None
    if document and document.root is edit.root and not args.get("_session_preview") and "texture_dir" not in args:
        folder = Path(project.folder)
        include_models = options["render_custom_models"] or options["render_entities"]
        signature_key = folder, include_models
        if asset_signatures is not None:
            if signature_key not in asset_signatures:
                asset_signatures[signature_key] = stamp(folder, models=include_models)
            assets = asset_signatures[signature_key]
        else:
            assets = stamp(folder, models=include_models)
        scene_key = (str(folder), revision(document), assets, low, high, tuple(sorted(hidden)),
                     options["render_custom_models"], options["render_entities"],
                     options["ambient_occlusion"], options.get("animation_time", 0),
                     tuple(sorted(overrides.items())))
        cache_key = (scene_key, view, width, height, tuple(sorted(options.items())))
    with CACHE_LOCK:
        cached = CACHE.get(cache_key)
        if cached is not None:
            CACHE.move_to_end(cache_key)
        cached_scene = SCENE_CACHE.get(scene_key)
        if cached_scene is not None:
            SCENE_CACHE.move_to_end(scene_key)
    if cached is not None:
        metadata, png = cached
    else:
        if cached_scene is not None:
            scene, _ = cached_scene
        else:
            structure = visible_structure(edit,low,high,hidden)
            scene = create_scene(structure,Path(project.folder),render_custom_models=options["render_custom_models"],
                                 entities=edit.entities if options["render_entities"] else (), animation_time=options.get("animation_time",0),
                                 texture_overrides=overrides, ambient_occlusion=options["ambient_occlusion"],
                                 texture_dir=args.get("texture_dir"))
            if scene_key is not None:
                size = (sum(len(batch)*batch.itemsize for batch in scene.batches.values())
                        + sum(image.width*image.height*4 for image in scene.materials.images.values())
                        + len(scene.indices)*scene.indices.itemsize
                        + sum(len(layer)*layer.itemsize for layer in (structure.primary, structure.secondary)))
                if size <= SCENE_CACHE_BYTES:
                    with CACHE_LOCK:
                        SCENE_CACHE[scene_key] = scene, size
                        SCENE_CACHE.move_to_end(scene_key)
                        while len(SCENE_CACHE) > 2 or sum(item[1] for item in SCENE_CACHE.values()) > SCENE_CACHE_BYTES:
                            SCENE_CACHE.popitem(last=False)
        image = render_image(scene,view,width,height,**{key:options[key] for key in
            ("yaw","pitch","show_grid","show_bounds","lighting","transparent_background") if key in options})
        png = image_bytes(image)
        metadata = {"format":"png","view":view,"width":image.width,"height":image.height,"blocks":scene.count,
                    "from":low,"to":high,"missing_textures":sorted(scene.materials.missing),
                    "warnings":scene.warnings}
        if cache_key is not None and len(png) <= CACHE_BYTES:
            with CACHE_LOCK:
                CACHE[cache_key] = metadata,png
                CACHE.move_to_end(cache_key)
                while len(CACHE) > 12 or sum(len(item[1]) for item in CACHE.values()) > CACHE_BYTES:
                    CACHE.popitem(last=False)
    result = {"path":args.get("path"), **metadata}
    if output is not None:
        result["output"] = save_png(output,png,overwrite)
    if inline:
        result["image_png"] = png
    return result


def render_layout(project,args):
    edit,overlaps = combine(project,args,overlap=boolean(args,"check_overlap"))
    connections = []
    if routes := args.get("routes"):
        from structure_preview.inspection import layout_routes
        if not isinstance(routes,list) or len(routes)>32:
            raise ValueError("routes 应为包含至多 32 对起点和终点的数组")
        connections = layout_routes(edit,routes)
    return {**render_file(project,args,edit=edit),"overlaps":overlaps,"routes":connections}


def stitch_preview(images):
    """将各视角放入等尺寸预览格，保留比例并标注视角。"""
    from PIL import Image, ImageDraw
    from json_ui_editor.layout import preview_font

    columns = ceil(sqrt(len(images)))
    rows = ceil(len(images) / columns)
    width = min(900, max(image.width for _, image in images))
    height = min(640, max(image.height for _, image in images))
    target = Image.new("RGB", (columns * width, rows * (height + 26)), "#262a2d")
    draw = ImageDraw.Draw(target)
    for index, (label, image) in enumerate(images):
        x, y = (index % columns) * width, (index // columns) * (height + 26)
        image.thumbnail((width, height), Image.Resampling.LANCZOS)
        target.paste(image, (x + (width - image.width) // 2, y + 26 + (height - image.height) // 2),
                     image.getchannel("A"))
        draw.text((x + 8, y + 4), label, font=preview_font(14), fill="#ffffff")
    return target


def render_batch(project, args):
    """按多个指定视角导出各结构，按需额外拼成预览图。"""
    from PIL import Image

    items = args.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 12:
        raise ValueError("items 应包含 1 到 12 项渲染")
    views = args.get("views")
    if views is not None and (not isinstance(views, list) or not views or any(view not in VIEWS for view in views)):
        raise ValueError("views 须为非空的已知视角列表")
    queue = [(index, item, view) for index, item in enumerate(items) for view in (views or (None,))]
    if len(queue) > 24:
        raise ValueError("每批最多渲染 24 张图片")
    sheet_output = args.get("sheet_output")
    sheet_inline = boolean(args, "sheet")
    results, images, tiles = [], [], []
    asset_signatures = {}
    for index, item, view in queue:
        try:
            if not isinstance(item, dict):
                raise ValueError("渲染参数应为对象")
            options = dict(item)
            options.setdefault("texture_dir", args.get("texture_dir"))
            if options["texture_dir"] is None:
                options.pop("texture_dir")
            if view is not None:
                options["view"] = view
                if output := options.get("output"):
                    path = Path(output)
                    options["output"] = str(path.with_stem(f"{path.stem}-{view}"))
            inline = boolean(options, "inline", True)
            if sheet_inline or sheet_output:
                options["inline"] = True
            result = render_file(project, options, asset_signatures=asset_signatures)
            if png := result.pop("image_png", None):
                if inline:
                    result["image_index"] = len(images)
                    images.append(png)
                if sheet_inline or sheet_output:
                    with Image.open(BytesIO(png)) as image:
                        tiles.append((f"{Path(item['path']).stem} · {result['view']}", image.convert("RGBA")))
            results.append(result)
        except (ValueError, OSError) as error:
            results.append({"index": index, "view": view, "error": str(error)})
    result = {"results": results, "images_png": images}
    if tiles:
        png = image_bytes(stitch_preview(tiles))
        if sheet_output:
            result["sheet_output"] = save_png(sheet_output, png, boolean(args, "overwrite"))
        if sheet_inline:
            from base64 import b64encode

            result["sheet_png"] = b64encode(png).decode("ascii")
    return result
