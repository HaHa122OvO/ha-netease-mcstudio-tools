"在实体模型预览、命令行和 MCP 中共用客户端模型解析与导出。"
from collections import defaultdict
from pathlib import Path

from PIL import Image

from json_ui_editor.model import safe_files
from mod_editor.assets import ProjectAssets
from mod_editor.documents import Configuration, IDENTIFIER, RESOURCE, _pack_roots, linked
from structure_preview.models import ModelCatalog
from structure_preview.scene import GAME_ROOT, json_file

from .blockbench.operations import output_lock
from .structure_images import image_bytes, save_png


def resolve_preview_asset(assets, resource_packs, record, description, *, geometry_name=None, texture_name=None):
    """解析静态几何和贴图，优先使用当前实体所在的资源包。"""
    controllers = {}
    for name in description.get("render_controllers", ()):
        if isinstance(name, str) and (path := assets.definition_path("render_controllers", name, record.pack)):
            value = json_file(path).get("render_controllers", {}).get(name)
            if isinstance(value, dict):
                controllers[name] = value
                break
    entity = ModelCatalog(clients={record.identifier: description}, controllers=controllers).describe(record.identifier)
    geometry_name = geometry_name or entity["geometry"]
    path = assets.definition_path("geometry", geometry_name, record.pack) if isinstance(geometry_name, str) else None
    if path is None:
        raise ValueError(f"找不到实体几何 · {geometry_name or '未配置'}")
    geometry_path = path
    name = texture_name or entity["texture"]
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
                return geometry_path, geometry_name, path, name
    raise ValueError(f"找不到实体贴图 · {name or '未配置'}")


def load_preview_asset(source, identifier, texture):
    """读取同一套几何和贴图，供交互预览及离线渲染使用。"""
    from .blockbench.model_renderer import _geometry

    geometry = _geometry(json_file(source), identifier)
    with Image.open(texture) as image:
        return geometry, image.convert("RGBA")


def preview_inputs(assets, resource_packs, record, description):
    source, identifier, texture, name = resolve_preview_asset(assets, resource_packs, record, description)
    geometry, art = load_preview_asset(source, identifier, texture)
    return geometry, art, f"{identifier} · {name}", texture


def export_entity_png(geometry, texture, source_texture, target, *, overwrite=False, **options):
    """以原子替换方式保存一张透明 PNG，保护实体使用的源贴图。"""
    from .blockbench.model_renderer import render_model

    if target.resolve() == source_texture.resolve():
        raise ValueError("请为输出选择不同于原贴图的文件")
    with output_lock(target):
        image = render_model(geometry, [texture], accelerate=True, **options)
        path = save_png(str(target.absolute()), image_bytes(image), overwrite)
    return {"path": path, "width": image.width, "height": image.height, "bounds": image.getbbox()}


def index_preview_assets(folder, packs, wanted):
    """一次索引可选实体与其几何、渲染控制器。"""
    assets, clients = ProjectAssets(), defaultdict(list)
    for pack in packs:
        for directory, kind in (("models", "模型"), ("render_controllers", "渲染控制器"), ("entity", "实体")):
            for source in safe_files(pack / directory, {".json", ".jsonc"}):
                data = json_file(source)
                if kind != "实体":
                    record = Configuration(source, pack, folder, kind, "资源", source.stem)
                    assets.collect_definition_names(record, data)
                    continue
                body = data.get("minecraft:client_entity")
                description = body.get("description") if isinstance(body, dict) else None
                identifier = description.get("identifier") if isinstance(description, dict) else None
                if isinstance(identifier, str) and identifier in wanted:
                    record = Configuration(source, pack, folder, kind, "资源", identifier)
                    clients[identifier].append((record, description))
    return assets, clients


def render_entity_models(project, entities, output_dir, *, overwrite=False, **options):
    """一次索引作品的资源包，按实体标识符逐张导出。"""
    if any(not IDENTIFIER.fullmatch(identifier) for identifier in entities):
        raise ValueError("实体标识符应使用 namespace:name 格式")
    if len({identifier.casefold() for identifier in entities}) != len(entities):
        raise ValueError("实体列表不能包含重复标识符或仅大小写不同的标识符")
    folder = Path(project.folder)
    if linked(folder) or not folder.is_dir():
        raise ValueError("请指定实际的作品目录")
    folder = folder.resolve()
    packs = tuple(pack for pack, side in _pack_roots(folder) if side == RESOURCE)
    if not packs:
        raise ValueError("作品没有可读取的资源包")
    assets, clients = index_preview_assets(folder, packs, set(entities))
    destination = Path(output_dir).absolute()
    results = []
    for identifier in entities:
        # 标识符中不允许波浪线，保留命名空间与路径分段，避免文件名碰撞。
        target = destination / (identifier.replace(":", "~").replace("/", "~") + ".png")
        try:
            matches = clients.get(identifier, ())
            if not matches:
                raise ValueError("找不到此实体的客户端配置")
            if len(matches) != 1:
                names = "、".join(record.path.relative_to(folder).as_posix() for record, _ in matches)
                raise ValueError(f"多个资源包定义了同一实体：{names}")
            if target.exists() and not overwrite:
                raise ValueError(f"PNG 已存在：{target}")
            record, description = matches[0]
            geometry, texture, _, source_texture = preview_inputs(assets, packs, record, description)
            result = export_entity_png(geometry, texture, source_texture, target, overwrite=overwrite, **options)
        except (OSError, ValueError, TypeError, KeyError, IndexError, ArithmeticError,
                RecursionError, ImportError, Image.DecompressionBombError, MemoryError) as error:
            results.append({"entity": identifier, "success": False, "error": str(error)})
        else:
            results.append({"entity": identifier, "success": True, **result})
    succeeded = sum(row["success"] for row in results)
    return {"success": succeeded == len(results), "succeeded": succeeded, "failed": len(results) - succeeded,
            "results": results}
