"配置组件的字段、默认值和工程样例。"
from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path

from .documents import BODY_KEYS, parse_jsonc, read_source
from .field_metadata import COMMAND_ARGS, COOLDOWN_FIELDS, COMPONENT_FIELD_DEFAULTS, COMPONENT_HINTS, COMPONENT_NAMES, FIELD_NAMES, command_arg, MUSIC_SCENES

MCS_CATALOG = Path("C:/MCStudioDownload/MCX64Editor/Res/MC/EntityDoc.json")
VANILLA_ENTITIES = Path("C:/MCStudioDownload/game/MinecraftPE_Netease/3.10.0.467018/data/behavior_packs/vanilla/entities")
NAMES = {
    "description": "基础属性", "identifier": "标识符", "format_version": "格式版本", "components": "组件",
    "component_groups": "组件组", "events": "事件", "permutations": "状态变体", "states": "状态",
    "is_spawnable": "自然生成", "is_summonable": "召唤生成", "is_experimental": "实验性",
    "geometry": "模型", "textures": "贴图", "materials": "材质", "render_controllers": "渲染控制器",
    "animations": "动画", "animation_controllers": "动画控制器", "scripts": "脚本",
    "args": "命令参数", "requires_cheats": "需要作弊", "permission_level": "权限等级",
    "type": "类型", "name": "名称", "default": "默认值", "priority": "优先级",
    "entity_types": "实体筛选条件", "filters": "筛选器", "must_see": "必须看到", "max_dist": "最大距离",
    "pages": "页面列表", "parent": "父目录", "content": "正文", "title": "标题", "title1": "主标题",
    "title2": "副标题", "titleArea": "标题区", "editor_identifier": "编辑器标识", "item": "关联物品",
    "category": "物品分类", "labelText": "显示名称",
}

BUILTIN = {
    "实体": {
        "minecraft:health": ("生命值", {"value": 20, "max": 20}),
        "minecraft:movement": ("移动速度", {"value": 0.25}),
        "minecraft:attack": ("攻击力", {"damage": 3}),
        "minecraft:physics": ("物理", {}),
        "minecraft:collision_box": ("碰撞箱", {"width": 0.6, "height": 1.8}),
        "minecraft:type_family": ("实体族", {"family": []}),
        "minecraft:movement.basic": ("基础移动", {}),
        "minecraft:navigation.walk": ("行走寻路", {"avoid_water": True}),
        "minecraft:jump.static": ("跳跃", {}),
        "minecraft:persistent": ("持久化", {}),
        "minecraft:fire_immune": ("火焰免疫", {}),
        "minecraft:behavior.nearest_attackable_target": ("追踪最近目标", {"priority": 2, "must_see": True,
            "entity_types": [{"filters": {"test": "is_family", "subject": "other", "value": "player"}, "max_dist": 16}]}),
        "minecraft:behavior.melee_attack": ("近战攻击", {"priority": 3, "speed_multiplier": 1.0}),
        "minecraft:behavior.look_at_player": ("看向玩家", {"priority": 6, "look_distance": 8.0}),
        "minecraft:behavior.random_stroll": ("随机行走", {"priority": 7, "speed_multiplier": 1.0}),
        "minecraft:behavior.random_look_around": ("随机环视", {"priority": 8}),
        "minecraft:behavior.float": ("浮水", {"priority": 0}),
        "minecraft:behavior.hurt_by_target": ("受击反击", {"priority": 1}),
    },
    "物品": {
        "minecraft:max_stack_size": ("最大堆叠", 64), "minecraft:foil": ("贴图闪烁", True),
        "minecraft:hand_equipped": ("手持渲染", True),
        "minecraft:durability": ("耐久", {"max_durability": 100}),
        "minecraft:food": ("食物", {"nutrition": 4, "saturation_modifier": 0.3}),
        "minecraft:tags": ("物品标签", {"tags": []}),
        "netease:allow_offhand": ("允许副手使用", {"value": True}),
        "netease:cooldown": ("冷却", COOLDOWN_FIELDS),
        "netease:fire_resistant": ("防火", {"value": True}),
        "netease:customtips": ("自定义提示", {"value": ""}),
    },
    "方块": {
        "minecraft:friction": ("摩擦力", 0.6), "minecraft:light_emission": ("发光等级", 0),
        "minecraft:destructible_by_mining": ("挖掘耗时", {"seconds_to_destroy": 1}),
        "minecraft:destructible_by_explosion": ("爆炸抗性", {"explosion_resistance": 1}),
        "minecraft:collision_box": ("碰撞箱", True), "minecraft:selection_box": ("选取箱", True),
        "minecraft:material_instances": ("材质实例", {"*": {"texture": "", "render_method": "opaque"}}),
        "netease:block_entity": ("方块实体", {"tick": False, "movable": True}),
        "netease:pathable": ("允许实体经过", {"value": True}),
        "netease:fire_resistant": ("防火", {"value": True}),
    },
    "状态效果": {"minecraft:particle_color": ("粒子颜色", [0, 0, 0]), "minecraft:icon": ("图标", "")},
}
LEGACY_BLOCK = {
    "minecraft:block_light_emission": ("发光亮度", {"emission": 0.0}),
    "minecraft:block_light_absorption": ("遮光", {"value": 0}),
    "minecraft:destroy_time": ("挖掘耗时", {"value": 1.0}),
    "minecraft:explosion_resistance": ("爆炸抗性", {"value": 1.0}),
    "minecraft:max_stack_size": ("最大堆叠", {"value": 64}),
}


@dataclass
class Component:
    name: str
    default: object
    description: str = ""
    fields: dict = field(default_factory=dict)


def default_for_schema(schema, key=""):
    kind = str(schema.get("type", "")).lower()
    default = str(schema.get("default", "")).strip()
    if kind in ("bool", "boolean") and default.lower() in ("true", "false"):
        return default.lower() == "true"
    if default and kind not in ("str", "string"):
        try:
            return json.loads(default if kind != "float" else default.rstrip("fF"))
        except ValueError:
            pass
    if key in ("entity_types", "damage_types") or kind in ("list", "array"):
        return []
    if kind == "bool":
        return False
    if kind in ("dict", "filter", "object"):
        return {}
    if kind in ("int", "float"):
        return 0
    return default


def component_map(data, kind):
    if not isinstance(data, dict):
        return
    for key in BODY_KEYS.get(kind, ()):
        body = data.get(key)
        if not isinstance(body, dict):
            continue
        parts = [body.get("components")]
        groups = body.get("component_groups")
        if isinstance(groups, dict):
            parts.extend(groups.values())
        for part in parts:
            if isinstance(part, dict):
                yield part


class ComponentCatalog:
    "合并内置、原版和当前工程的配置格式。"

    def __init__(self):
        self.schemas = {}
        self.examples = {}
        self.fields = {}

    def load_local(self):
        if MCS_CATALOG.is_file():
            try:
                self.schemas = json.loads(read_source(MCS_CATALOG))
            except (OSError, ValueError):
                pass
        if VANILLA_ENTITIES.is_dir():
            for path in sorted(VANILLA_ENTITIES.glob("*.json")):
                try:
                    data, _ = parse_jsonc(read_source(path))
                    self.collect(data, "实体")
                except (OSError, ValueError, RecursionError):
                    continue

    def collect(self, data, kind):
        legacy = is_legacy(data, kind)
        available = self.examples.setdefault((kind, legacy), {})
        for components in component_map(data, kind):
            for key, value in components.items():
                available.setdefault(key, value)
                if isinstance(value, dict):
                    fields = self.fields.setdefault((kind, legacy, key), {})
                    for name, item in value.items():
                        fields.setdefault(name, item)

    def components(self, kind, legacy=False):
        result = {}
        if kind == "实体" and isinstance(self.schemas, dict):
            for key, schema in self.schemas.items():
                if isinstance(schema, dict):
                    result[key] = Component(schema.get("name") or key, default_for_schema(schema, key),
                                            schema.get("desc") or "", schema.get("children") or {})
        defaults = BUILTIN.get(kind, {}).copy()
        if kind == "方块" and legacy:
            defaults.update(LEGACY_BLOCK)
        for key, (name, default) in defaults.items():
            previous = result.get(key)
            result[key] = Component(COMPONENT_NAMES.get(key, name), deepcopy(default),
                                    COMPONENT_HINTS.get((kind, key), previous.description if previous else ""),
                                    previous.fields if previous else {})
        for key, value in self.examples.get((kind, legacy), {}).items():
            component = result.get(key)
            if component:
                if component.default == {} and isinstance(value, dict) and len(value) <= 10:
                    component.default = value
            else:
                result[key] = Component(COMPONENT_NAMES.get(key, key), value,
                                        COMPONENT_HINTS.get((kind, key), "来自本机原版或当前工程的配置样例"))
        return result

    def fields_for(self, kind, legacy, component_key, suffix=()):
        schema = self.schemas.get(component_key) if kind == "实体" and isinstance(self.schemas, dict) else None
        for key in suffix:
            if isinstance(key, str):
                children = schema.get("children") if isinstance(schema, dict) else None
                schema = children.get(key) if isinstance(children, dict) else None
        schema_fields = schema.get("children") if isinstance(schema, dict) else None
        if not isinstance(schema_fields, dict):
            schema_fields = {}
        result = {key: Component(spec.get("name") or key, default_for_schema(spec, key), spec.get("desc") or "")
                  for key, spec in schema_fields.items() if isinstance(spec, dict)}
        if not suffix:
            for key, value in COMPONENT_FIELD_DEFAULTS.get(component_key, {}).items():
                result.setdefault(key, Component(FIELD_NAMES.get(key, key), value))
            for key, value in self.fields.get((kind, legacy, component_key), {}).items():
                if key in result:
                    if not (kind == "物品" and component_key == "netease:cooldown" and key == "duration"):
                        result[key].default = value
                else:
                    result[key] = Component(FIELD_NAMES.get(key) or NAMES.get(key, key), value)
        return result


def is_legacy(data, kind):
    if kind not in ("方块", "物品") or not isinstance(data, dict):
        return False
    try:
        parts = tuple(map(int, str(data.get("format_version", "")).split(".")))
    except ValueError:
        return False
    return parts < ((1, 19, 40) if kind == "方块" else (1, 16))


def field_defaults(kind, path):
    if kind == "音乐" and not path:
        return {scene: {"event_name": "", "min_delay": 60, "max_delay": 180}
                for scene in MUSIC_SCENES}
    if kind == "物品分组" and len(path) == 2 and path[0] == "groups":
        return {"group_name": "", "icon": "", "list": []}
    if kind == "结构池" and len(path) == 3 and path[-2] == "pool":
        return {"structure_name": "", "path": "", "weight": 1, "match_terrain": False}
    if not path and kind == "自定义命令":
        return {"format_version": "0.0.1", "name": "", "description": "", "requires_cheats": False,
                "permission_level": "game_directors", **{key: [] for key in COMMAND_ARGS}}
    if kind == "自定义命令" and command_arg(path):
        return {"name": "", "type": "target", "default": None}
    if kind == "物品分页" and path and path[0] == "category":
        return {"name": "", "labelText": "", "icon": ""}
    return {}


def array_default(kind, path):
    if kind == "物品分组" and path == ("groups",):
        return field_defaults(kind, (*path, 0))
    if kind == "物品分组" and path and path[-1] == "list":
        return ""
    if kind == "结构池" and path == ("netease:large_feature_pool", "pool"):
        return field_defaults(kind, (*path, 0))
    if kind == "自定义命令" and len(path) == 1 and command_arg(path):
        return {"name": "", "type": "target"}
    if kind == "书本" and path == ("pages",):
        return {"type": "textPage", "content": ""}
    if kind == "书本" and len(path) == 3 and path[0] == "pages" and path[-1] == "itemData":
        return {"item": "", "data": 0}
    if kind == "物品分页" and path == ("category",):
        return field_defaults(kind, path)
    return None
