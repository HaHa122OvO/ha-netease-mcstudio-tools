"资源包中的 JSON UI 文件、控件继承和可编辑节点。"
from dataclasses import dataclass, field
from functools import cached_property
import os
from pathlib import Path
from shutil import copyfileobj

from PIL import Image

from mod_editor.documents import (UI_CONFIG_STEMS, UI_DEFINITION_STEMS, Configuration, _check_target, _pack_roots, linked,
                                  parse_jsonc, read_source)

from .layout import merge_variables, resolve

GAME_ROOT = Path("C:/MCStudioDownload/game/MinecraftPE_Netease/3.10.0.467018/data/resource_packs")
CONTROLS = {
    "screen": "画布", "panel": "面板", "stack_panel": "布局面板", "input_panel": "点击面板",
    "label": "文本", "image": "图片", "button": "按钮", "edit_box": "文本输入框",
    "slider": "滑动条", "toggle": "开关", "dropdown": "下拉框", "scroll_view": "滚动列表",
    "grid": "网格", "selection_wheel": "轮盘", "custom": "自定义渲染",
    "factory": "控件工厂", "scrollbar_box": "滚动条框", "scroll_track": "滚动轨道",
    "collection_panel": "集合面板",
}
TEMPLATES = {
    "label": {"text": "新的文本", "size": [100, 20]},
    "image": {"texture": "", "size": [48, 48]},
    "button": {"size": [84, 24]},
    "edit_box": {"placeholder_text": "输入文本", "size": [96, 22]},
    "slider": {"size": [96, 16]},
    "toggle": {"size": [34, 18]},
    "dropdown": {"size": [96, 22]},
    "grid": {"grid_dimensions": [3, 2], "size": [72, 48]},
    "selection_wheel": {"size": [80, 80]},
    "custom": {"renderer": "inventory_item_renderer", "size": [28, 28], "property_bag": {"#item_id_aux": 131072}},
}


def control_data(kind):
    "创建不依赖额外文件的控件初始值。"
    if kind == "screen":
        return {"type": kind}
    return {"type": kind, "size": [120, 65], "anchor_from": "top_left", "anchor_to": "top_left",
            "offset": [8, 8], **TEMPLATES.get(kind, {})}


def safe_files(folder, suffixes):
    if not folder.is_dir() or linked(folder):
        return
    for directory, folders, files in os.walk(folder):
        parent = Path(directory)
        folders[:] = sorted(name for name in folders if not name.startswith(".") and not linked(parent / name))
        for name in sorted(files):
            path = parent / name
            if path.suffix.lower() in suffixes and not linked(path):
                yield path


def registered_paths(pack):
    file = pack / "ui" / "_ui_defs.json"
    if linked(file.parent) or linked(file):
        return set()
    try:
        data, _ = parse_jsonc(read_source(file))
    except (OSError, ValueError, RecursionError):
        return set()
    values = data.get("ui_defs", []) if isinstance(data, dict) else []
    return {value.replace("\\", "/") for value in values if isinstance(value, str)} if isinstance(values, list) else set()


def obj_at(data, path):
    for part in path:
        data = data[part]
    return data


def child_defs(data):
    controls = data.get("controls")
    if isinstance(controls, list):
        for index, entry in enumerate(controls):
            if isinstance(entry, dict):
                for name, raw in entry.items():
                    if isinstance(raw, dict):
                        yield index, name, raw


@dataclass
class Node:
    key: str
    namespace: str
    properties: dict
    path: tuple | None
    children: list = field(default_factory=list)
    unsupported: bool = False
    name_override: str = ''
    inherited_variables: dict = field(default_factory=dict, repr=False)

    @property
    def name(self):
        return self.name_override or self.key.split("@", 1)[0].lstrip("$")

    @property
    def kind(self):
        kind = self.properties.get("type")
        if isinstance(kind, str) and kind:
            return kind
        if "text" in self.properties:
            return "label"
        return "image" if "texture" in self.properties else "panel"


class UiProject:
    def __init__(self, project):
        path = Path(project)
        if linked(path):
            raise ValueError("请从实际项目目录打开 JSON UI")
        self.root = path.resolve(strict=True)
        packs = tuple(_pack_roots(self.root))
        self.packs = tuple(pack for pack, side in packs if side == "resource_packs")
        self.behavior_packs = tuple(pack for pack, side in packs if side == "behavior_packs")
        self.vanilla = tuple(pack for pack in (GAME_ROOT / "vanilla", GAME_ROOT / "vanilla_netease")
                             if pack.is_dir() and not linked(pack))
        self.records = {}
        self.files = {}
        self.registered = set()
        self.textures = {}
        self.warnings = []
        for pack in (*self.vanilla, *self.packs):
            local = pack in self.packs
            declared = registered_paths(pack)
            for path in safe_files(pack / "ui", {".json", ".jsonc"}):
                relative = path.relative_to(pack).as_posix()
                stem = path.stem.casefold()
                if stem in UI_DEFINITION_STEMS:
                    continue
                if local and stem not in UI_CONFIG_STEMS:
                    self.records[path] = Configuration(path, pack, self.root, "界面", "资源包", path.stem)
                    if relative in declared:
                        self.registered.add(path)
                try:
                    data, _ = parse_jsonc(read_source(path))
                except (OSError, ValueError, RecursionError):
                    continue
                if isinstance(data, dict):
                    self.files[path] = data
            if local:
                for path in safe_files(pack / "textures", {".png", ".jpg", ".jpeg", ".tga"}):
                    relative = path.relative_to(pack).with_suffix("").as_posix()
                    self.textures[relative] = path
        self.registry = {}
        self.current_path = None
        self.reindex()

    @cached_property
    def item_art(self):
        from .items import ItemArt
        return ItemArt(self)

    def reindex(self):
        self.registry.clear()
        self.globals = {}
        paths = list(self.files)
        if self.current_path in self.files:
            paths.remove(self.current_path)
            paths.append(self.current_path)
        for path in paths:
            data = self.files[path]
            if path.stem.casefold() == "_global_variables":
                self.globals.update({key: value for key, value in data.items() if key.startswith("$")})
                continue
            namespace = self.namespace(path, data)
            for key, raw in data.items():
                if key.startswith(("$", "#")) or not isinstance(raw, dict):
                    continue
                self.registry[f"{namespace}.{key.split('@', 1)[0]}"] = (namespace, key, raw)

    @staticmethod
    def namespace(path, data):
        value = data.get("namespace")
        return value if isinstance(value, str) and value else path.stem

    @staticmethod
    def definitions(data):
        return {key: value for key, value in data.items()
                if not key.startswith(("$", "#")) and isinstance(value, dict) and "anim_type" not in value}

    def use_data(self, path, data):
        self.current_path = path
        self.files[path] = data
        self.reindex()

    def texture(self, name, owner=None):
        if isinstance(name, list) and name:
            name = name[0]
        if not isinstance(name, str):
            return None
        name = name.replace("\\", "/").strip()
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or ":" in name or not name or name.startswith(("$", "#")):
            return None
        roots = (owner, *reversed(self.packs), *reversed(self.vanilla)) if owner else (
            *reversed(self.packs), *reversed(self.vanilla))
        for root in dict.fromkeys(roots):
            paths = [root / relative] if relative.suffix.lower() in (".png", ".jpg", ".jpeg", ".tga") else [
                root / (name + suffix) for suffix in (".png", ".tga", ".jpg", ".jpeg")]
            for path in paths:
                if path.is_file() and not linked(path) and path.resolve().is_relative_to(root):
                    return path
        return None

    def choose_png(self, path, owner):
        """引用已有贴图，或将外部 PNG 导入当前资源包。"""
        source = Path(path).resolve(strict=True)
        with Image.open(source) as image:
            if image.format != "PNG" or image.width * image.height > 4194304:
                raise ValueError("请选择像素总数不超过 4194304 的 PNG 贴图")
            image.verify()
        for root in (*self.vanilla, *self.packs):
            if source.is_relative_to(root / "textures"):
                return source.relative_to(root).with_suffix("").as_posix()
        if owner not in self.packs:
            raise ValueError("找不到当前界面的资源包")
        folder = owner / "textures" / "ui"
        target = folder / f"{source.stem}.png"
        _check_target(owner, target)
        folder.mkdir(parents=True, exist_ok=True)
        number = 1
        while True:
            with source.open("rb") as original:
                try:
                    copy = target.open("xb")
                except FileExistsError:
                    number += 1
                    target = folder / f"{source.stem}_{number}.png"
                    continue
                try:
                    with copy:
                        copyfileobj(original, copy)
                except OSError:
                    target.unlink(missing_ok=True)
                    raise
            relative = target.relative_to(owner).with_suffix("").as_posix()
            self.textures[relative] = target
            return relative

    def resolve(self, path, key):
        self.warnings.clear()
        data = self.files.get(path, {})
        raw = data.get(key, {})
        if not isinstance(raw, dict):
            return None
        namespace = self.namespace(path, data)
        budget = [1800]
        return self._node(key, raw, namespace, (key,), (), budget, self.globals)

    def lookup(self, name, namespace):
        if not isinstance(name, str):
            return None
        name = name.removeprefix("@")
        return self.registry.get(name) or self.registry.get(f"{namespace}.{name}")

    def _node(self, key, raw, namespace, path, trail, budget, variables=None):
        budget[0] -= 1
        if budget[0] < 0 or len(trail) >= 80:
            if "预览已达到控件数量或深度上限" not in self.warnings:
                self.warnings.append("预览已达到控件数量或深度上限")
            return Node(key, namespace, {}, path, unsupported=True)
        variables = self.globals if variables is None else variables
        name = resolve(key.split("@", 1)[0], variables)
        node = Node(key, namespace, {}, path,
                    name_override=name if isinstance(name, str) and not name.startswith("$") else "",
                    inherited_variables=variables)
        layers = self._inheritance(key, raw, namespace, path, variables, (*trail, id(raw)), node)
        lineage = (*trail, *(id(body) for body, _, _ in layers))
        for body, _, _ in layers:
            node.properties.update({name: value for name, value in body.items() if name not in ("controls", "modifications")})
        scope = merge_variables(variables, node.properties)
        # 派生控件的变量先合并，再展开继承来的子控件和动态引用。
        for body, origin, source_path in layers:
            if "controls" in body:
                node.children = [
                    self._node(name, child, origin, (*source_path, "controls", index, name) if source_path else None,
                               lineage, budget, scope)
                    for index, name, child in child_defs(body) if budget[0] > 0
                ]
            if isinstance(body.get("modifications"), list):
                self._modify_children(node, body, origin, source_path, lineage, budget, scope)
        return node

    def _inheritance(self, key, raw, namespace, path, variables, trail, node):
        layers = [(raw, namespace, path)]
        seen = set(trail)
        scope = merge_variables(variables, raw)
        while "@" in key and len(layers) < 40:
            original_ref = key.split("@", 1)[1]
            ref = resolve(original_ref, scope)
            if ref in (None, ""):
                break
            found = self.lookup(ref, namespace)
            if not found or id(found[2]) in seen:
                warning = f"控件引用无法解析或存在循环：{original_ref}"
                if warning not in self.warnings:
                    self.warnings.append(warning)
                node.unsupported = True
                break
            namespace, key, body = found
            layers.append((body, namespace, None))
            seen.add(id(body))
            scope = merge_variables(merge_variables(variables, body), raw)
        return list(reversed(layers))

    def _modify_children(self, node, raw, namespace, path, trail, budget, variables):
        for index, action in enumerate(raw["modifications"]):
            if not isinstance(action, dict) or action.get("array_name") != "controls":
                continue
            op = action.get("operation")
            subject = resolve(action.get("control_name"), variables)
            matched = next((i for i, child in enumerate(node.children) if child.name == subject), None)
            inserted = action.get("value")
            if op == "remove" and matched is not None:
                node.children.pop(matched)
                continue
            if isinstance(inserted, list) and op in ("insert_front", "insert_back", "insert_before", "insert_after"):
                additions = [
                    self._node(name, obj, namespace, (*path, "modifications", index, "value", i, name) if path else None,
                               trail, budget, variables)
                    for i, name, obj in child_defs({"controls": inserted}) if budget[0] > 0
                ]
                where = 0 if op == "insert_front" else len(node.children)
                if matched is not None and op in ("insert_before", "insert_after"):
                    where = matched + (op == "insert_after")
                node.children[where:where] = additions
            else:
                self.warnings.append(f"{node.name} 的控件数组修改需要在游戏内检查")
