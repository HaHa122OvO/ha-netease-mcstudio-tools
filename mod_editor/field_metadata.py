"模组配置属性的中文名称、选项和输入规则。"

COMPONENT_NAMES = {
    "minecraft:effect": "状态效果", "minecraft:item": "物品定义", "minecraft:block": "方块定义",
    "minecraft:entity": "实体行为", "minecraft:client_entity": "实体外观", "minecraft:attachable": "附着物定义",
    "minecraft:particle_color": "粒子颜色", "minecraft:icon": "图标",
    "netease:dimension_info": "网易维度配置", "minecraft:dimension": "基岩版维度配置",
    "netease:large_feature_pool": "结构池配置", "netease:large_feature_rules": "大型特征生成规则",
    "minecraft:allow_off_hand": "允许副手使用", "minecraft:foil": "附魔光效", "minecraft:food": "食物属性",
    "minecraft:hand_equipped": "手持渲染", "minecraft:hover_text_color": "悬浮文字颜色",
    "minecraft:max_damage": "耐久度", "minecraft:max_stack_size": "最大堆叠数量",
    "minecraft:seed": "农作物属性", "minecraft:stacked_by_data": "按数据值堆叠",
    "minecraft:tags": "物品标签", "minecraft:use_animation": "使用动画",
    "minecraft:use_duration": "使用时长", "minecraft:durability": "耐久度",
    "netease:allow_offhand": "允许副手使用", "netease:armor": "盔甲属性", "netease:bucket": "桶属性",
    "netease:compostable": "堆肥概率", "netease:cooldown": "冷却", "netease:customtips": "自定义提示",
    "netease:egg": "刷怪蛋", "netease:enchant_material": "附魔材料", "netease:fire_resistant": "防火",
    "netease:frame_anim_in_scene": "场景序列帧", "netease:frame_animation": "物品序列帧",
    "netease:fuel": "燃料", "netease:initial_user_data": "初始自定义数据", "netease:projectile": "投射物属性",
    "netease:render_offsets": "渲染偏移", "netease:shield": "盾牌属性",
    "netease:show_in_hand": "手持时显示", "netease:weapon": "武器与工具属性",
    "minecraft:loot": "掉落表", "minecraft:friction": "摩擦力", "minecraft:destroy_time": "挖掘耗时",
    "minecraft:destructible_by_mining": "挖掘破坏", "minecraft:block_light_emission": "发光亮度",
    "minecraft:light_emission": "发光等级", "minecraft:explosion_resistance": "爆炸抗性",
    "minecraft:destructible_by_explosion": "爆炸破坏", "minecraft:block_light_absorption": "遮光",
    "minecraft:light_dampening": "阻光等级", "minecraft:map_color": "地图颜色",
    "minecraft:display_name": "显示名称", "minecraft:material_instances": "材质实例",
    "minecraft:collision_box": "碰撞箱", "minecraft:selection_box": "选取箱",
    "netease:portal": "传送门", "netease:mob_spawner": "刷怪笼", "netease:water_destory": "遇水破坏",
    "netease:water_only": "仅水中放置", "netease:water_source": "水源",
    "netease:water_flow_source": "流动水源", "netease:snow_recover_able": "可覆雪",
    "netease:can_built_over": "可被替换", "netease:tier": "挖掘工具要求", "netease:aabb": "包围盒",
    "netease:face_directional": "放置朝向", "netease:render_layer": "渲染层",
    "netease:solid": "实心方块", "netease:pathable": "允许寻路通过", "netease:block_entity": "方块实体",
    "netease:random_tick": "随机刻", "netease:block_animate_random_tick": "客户端随机刻动画",
    "netease:redstone_property": "红石属性", "netease:neighborchanged_sendto_script": "相邻方块变化通知",
    "netease:connection": "方块连接", "netease:redstone": "红石组件",
    "netease:listen_block_remove": "监听方块移除", "netease:may_place_on": "可放置表面",
    "netease:block_properties": "方块状态属性", "netease:on_stand_on": "实体站立回调",
    "netease:on_before_fall_on": "实体落到方块前回调", "netease:on_after_fall_on": "实体落到方块后回调",
    "netease:on_entity_inside": "实体在方块内回调", "netease:on_step_on": "实体踩上方块回调",
    "netease:on_step_off": "实体离开方块回调", "netease:block_random_offset": "方块随机偏移",
    "netease:block_chest": "箱子", "netease:block_container": "容器",
    "netease:no_crop_face_block": "保留被遮挡面", "netease:custom_tips": "自定义提示",
}

FIELD_NAMES = {
    "attack_damage": "攻击伤害", "enchantment": "附魔能力", "level": "工具等级", "speed": "挖掘基础速度",
    "nutrition": "饥饿值恢复量", "saturation_modifier": "饱和度系数", "can_always_eat": "始终可食用",
    "effects": "食用后获得的状态", "remove_effects": "移除的状态", "chance": "触发概率",
    "duration": "持续时长", "amplifier": "效果放大倍数", "armor_slot": "装备槽位", "defense": "护甲值",
    "knockback_resistance": "击退抗性", "toughness": "护甲韧性", "category": "注册类别",
    "custom_item_type": "自定义物品类型", "texture": "贴图", "texture_path": "贴图路径",
    "texture_name": "贴图表键", "textures": "贴图", "flipbook_texture": "序列帧贴图",
    "sound_definitions": "音效定义", "sounds": "音效文件列表", "event_name": "音效名称",
    "volume": "音量", "pitch": "音高", "stream": "流式播放", "min_distance": "最小距离", "max_distance": "最大距离",
    "load_on_low_memory": "低内存时加载", "parent_setup": "父模型初始化", "pre_animation": "预动画脚本",
    "sound": "方块声音", "up": "顶面", "down": "底面", "north": "北面", "south": "南面",
    "west": "西面", "east": "东面", "side": "侧面", "all": "所有面",
    "frame_count": "帧数", "ticks_per_frame": "每帧耗时（游戏刻）", "animate_in_toolbar": "快捷栏播放动画",
    "color": "颜色", "emission": "亮度", "value": "值", "table": "掉落表路径",
    "seconds_to_destroy": "破坏耗时", "explosion_resistance": "爆炸抗性",
    "default": "默认值", "name": "名称", "description": "描述", "args": "指令参数",
    "subtitle": "页面标题", "info": "备注文本", "image": "页面图片", "imageSize": "图片大小",
    "itemData": "轮播物品列表", "itemSize": "物品大小", "recipeId": "合成产物标识符",
    "recipeShapeId": "配方标识符", "recipeSize": "合成表大小", "entity": "实体显示信息",
    "entitySize": "实体显示大小", "offset": "偏移", "molang_dict": "Molang 表达式",
    "contentTextSize": "正文大小", "sortnum": "排序优先级",
    "entityType": "实体标识符", "itemName": "物品标识符", "enum": "枚举名称", "values": "可选值",
    "groups": "分组列表", "group_name": "分组名称", "min_delay": "最小延迟", "max_delay": "最大延迟",
    "pool": "候选结构", "end_pool": "终结结构池", "structure_name": "结构名称", "match_terrain": "对齐地形",
    "place_pool": "起始结构池", "allowed_biomes": "允许的群系标签", "town_spacing": "区块间距",
    "min_town_separation": "最小间距", "max_depth": "最大拼接深度", "center_pool_rotation": "允许旋转角度",
    "ignore_fit_in_context": "允许与已有结构重叠", "weight": "权重",
}

COMPONENT_HINTS = {
    ("状态效果", "minecraft:particle_color"): "状态粒子使用 RGB 三个整数，每项为 0 至 255。",
    ("状态效果", "minecraft:icon"): "选择 textures/ui 下的 *_effect.png，配置中保存去掉 _effect 后的名称。",
    ("物品", "minecraft:icon"): "使用 item_texture.json 中声明的贴图键。",
    ("物品", "netease:cooldown"): "冷却时长支持整数和小数，例如 0.5。",
    ("物品", "netease:weapon"): "定义工具类型、挖掘等级、速度、攻击伤害和附魔能力。",
    ("方块", "minecraft:block_light_emission"): "旧版方块亮度为 0 至 1。",
    ("方块", "minecraft:light_emission"): "方块发光等级为 0 至 15。",
    ("方块", "minecraft:loot"): "选择行为包内的掉落表 JSON。",
}

CLIENT_ENTITY_FIELDS = {
    ("description", "spawn_egg"): ("刷怪蛋外观", "设置该实体刷怪蛋的图标。可用底色和叠加色配色，也可指定贴图。"),
    ("description", "spawn_egg", "base_color"): ("刷怪蛋底色", "刷怪蛋图标的底色，填写 #RRGGBB 颜色，例如 #53443E。"),
    ("description", "spawn_egg", "overlay_color"): ("刷怪蛋叠加色", "刷怪蛋图标花纹的颜色，填写 #RRGGBB 颜色，例如 #2E6854。"),
    ("description", "spawn_egg", "texture"): ("刷怪蛋贴图键", "填写资源包 textures/item_texture.json 中登记的贴图键。"),
    ("description", "spawn_egg", "texture_index"): ("刷怪蛋贴图索引", "同一贴图键有多个贴图时，从 0 开始选择。省略时使用第一个。"),
}


BOOK_PAGE_TYPES = {"entityPage": "生物页", "highlightPage": "轮播物品页", "imagePage": "图片页",
                   "tableRecipePage": "合成配方页", "textPage": "文本页"}
BOOK_PART_FIELDS = {
    "isLocked": ("是否锁定", False, "锁定后无法打开这个目录或章节。"),
    "lockIcon": ("锁定图标", "", "锁定状态使用的贴图路径。留空时使用默认图标。"),
    "lockMsg": ("锁定信息", "", "点击被锁定的目录或章节时显示的提示。"),
    "sortnum": ("排列优先级", 0, "数值越小，排列越靠前。"),
}
BOOK_DIRECTORY_FIELDS = {
    "title": ("目录标题", "", "显示在目录首页和上级列表中的标题。"),
    "content": ("目录文本", "", "目录首页显示的正文。"),
    "contentTextSize": ("目录文本字号", 10, "目录首页正文字号。"),
    "icon": ("目录图标", "", "填入资源包中的贴图路径，例如 textures/items/apple。"),
    "parent": ("父目录 JSON 名称", "", "选择上级目录。留空表示一级目录。"),
    **BOOK_PART_FIELDS,
}
BOOK_CHAPTER_FIELDS = {
    "title": ("章节标题", "", "显示在所属目录中的章节标题。"),
    "icon": ("章节图标", "", "填入资源包中的贴图路径，例如 textures/ui/chapter。"),
    "parent": ("所属目录 JSON 名称", "", "章节需要指定所属目录。"),
    "pages": ("页面列表", [], "按列表顺序显示页面。使用旁边的加号继续添加。"),
    **BOOK_PART_FIELDS,
}
BOOK_PAGE_FIELDS = {
    "type": ("页面类型", "textPage", "选择文本、图片、轮播物品、合成配方或生物页。"),
    "subtitle": ("页面标题", "", "留空时内容从页面顶端开始。"),
    "content": ("内容文本", "", "显示在页面上的正文，支持格式化文本。"),
    "contentTextSize": ("内容文本字号", 10, "页面正文字号。"),
    "image": ("图片", "", "图片页使用的资源包贴图路径。"),
    "imageSize": ("图片大小", [80.0, 80.0], "图片页中显示的宽度和高度。"),
    "info": ("备注文本", "", "显示在插图、轮播物品、合成配方或实体下方。"),
    "itemSize": ("物品显示大小", [30.0, 30.0], "轮播物品页中物品的显示尺寸。"),
    "itemData": ("轮播物品列表", [], "按顺序填写要轮播的物品。"),
    "recipeId": ("合成配方标识符", "", "合成页的配方标识符，通常使用产物的标识符。"),
    "recipeShapeId": ("配方 JSON 标识符", "", "对应配方 JSON 中的 identifier。"),
    "tag": ("配方标签", "crafting_table", "对应配方 JSON 中的配方类型标签。"),
    "recipeSize": ("配方显示大小", [90.0, 48.0], "合成页中配方的显示尺寸。"),
    "aux": ("合成物品附加值", 0, "指定产物的 AuxValue。"),
    "entitySize": ("实体显示大小", [100.0, 100.0], "生物页中实体预览的显示尺寸。"),
    "entity": ("实体显示信息", {"name": "", "offset": [0.0, 0.0]}, "填写要展示的实体及其偏移。"),
}
BOOK_ENTITY_FIELDS = {
    "name": ("实体标识符", "", "填写原版或自定义实体的标识符。"),
    "offset": ("显示偏移", [0.0, 0.0], "调整实体预览的横向和纵向位置。"),
    "molang_dict": ("Molang 表达式", {}, "指定实体预览所使用的 Molang 变量。"),
}
BOOK_ITEM_FIELDS = {
    "item": ("物品标识符", "", "填写原版或自定义物品的标识符。"),
    "data": ("物品附加值", 0, "指定轮播物品的 AuxValue。"),
}
BOOK_VECTOR_KEYS = ("imageSize", "itemSize", "recipeSize", "entitySize")


def book_fields(role, path):
    if not path:
        if role == "目录":
            return BOOK_DIRECTORY_FIELDS
        if role == "章节":
            return BOOK_CHAPTER_FIELDS
    if path[:1] == ("pages",):
        if len(path) == 2:
            return BOOK_PAGE_FIELDS
        if len(path) == 3 and path[-1] == "entity":
            return BOOK_ENTITY_FIELDS
        if len(path) == 4 and path[-2] == "itemData":
            return BOOK_ITEM_FIELDS
    return {}


def book_vector(path):
    return path[:1] == ("pages",) and (
        len(path) == 3 and path[-1] in BOOK_VECTOR_KEYS or path[2:] == ("entity", "offset"))


COMMAND_ARGS = ("args", *(f"args{index}" for index in range(1, 10)))
COMMAND_TYPES = {
    "int": "整数", "float": "浮点数", "bool": "布尔值", "str": "字符串", "target": "目标",
    "pos": "位置", "entity": "实体", "item": "物品", "enum": "枚举", "enum_short": "短枚举",
}
ARMOR_SLOTS = {-1: "默认", 0: "头盔", 1: "胸甲", 2: "护腿", 3: "靴子"}
SOUND_CATEGORIES = {"hostile": "敌对生物", "neutral": "中立生物", "ambient": "环境", "music": "音乐",
                    "ui": "界面", "weather": "天气", "player": "玩家", "block": "方块", "record": "唱片"}
MUSIC_SCENES = {"creative": "创造模式", "credits": "终末之诗", "crimson_forest": "绯红森林",
                "dripstone_caves": "溶洞", "end": "末地", "endboss": "末影龙", "frozen_peaks": "冰封山峰",
                "game": "常规游戏", "grove": "雪地", "hell": "下界荒地", "jagged_peaks": "尖峭山峰",
                "lush_caves": "繁茂洞穴", "meadow": "草甸", "menu": "主菜单", "nether": "下界",
                "snowy_slopes": "积雪的山坡", "soulsand_valley": "灵魂沙峡谷",
                "stony_peaks": "裸岩山峰", "water": "水下"}
PERMISSIONS = {"any": "所有人", "game_directors": "操作员及命令方块", "admin": "操作员", "host": "服务器主机",
               "owner": "专用服务器"}
WEAPON_TYPES = {"sword": "剑", "shovel": "铲", "pickaxe": "镐", "hatchet": "斧", "hoe": "锄头"}
ITEM_TYPES = {"weapon": "武器", "armor": "盔甲", "egg": "刷怪蛋", "ranged_weapon": "远程武器", "bucket": "桶",
              "projectile_item": "投射物", "shield": "盾牌"}
ITEM_CATEGORIES = {"construction": "建筑", "equipment": "装备", "items": "物品", "nature": "自然",
                   "commands": "指令或接口", "none": "仅接口"}
RENDER_LAYERS = {"opaque": "不透明", "alpha": "全透明", "blend": "半透明", "optionalAlpha": "局部透明"}
USE_ANIMATIONS = {"eat": "进食", "drink": "饮用", "bow": "弓", "block": "盾挡", "camera": "相机",
                  "crossbow": "弩", "brush": "刷子"}

COOLDOWN_FIELDS = {"category": "use", "duration": 0.0}

COMPONENT_FIELD_DEFAULTS = {
    "netease:cooldown": COOLDOWN_FIELDS,
    "netease:weapon": {"type": "sword", "level": 0, "speed": 0, "attack_damage": 0, "enchantment": 0},
    "netease:armor": {"armor_slot": 0, "defense": 0, "enchantment": 0, "toughness": 0.0, "knockback_resistance": 0.0},
    "netease:frame_anim_in_scene": {"texture_path": "", "ticks_per_frame": 1},
    "netease:frame_animation": {"frame_count": 1, "texture_name": "", "animate_in_toolbar": True},
    "netease:render_layer": {"value": "opaque"},
}


def command_arg(path):
    "识别指令的主参数或变体。"
    return bool(path and path[0] in COMMAND_ARGS)


def client_entity_field(kind, path):
    if kind == "实体" and path[:1] == ("minecraft:client_entity",):
        return CLIENT_ENTITY_FIELDS.get(path[1:])
    return None


def field_name(kind, path):
    "覆盖同名字段在具体配置里的显示方式。"
    entry = client_entity_field(kind, path)
    if entry is not None:
        return entry[0]
    key = path[-1]
    if kind == "自定义命令":
        if key in COMMAND_ARGS:
            return "指令参数" if key == "args" else f"参数变体 {key[4:]}"
        if key in ("name", "description", "type"):
            return {"name": "参数名称" if command_arg(path) else "指令名称",
                    "description": "指令描述", "type": "参数类型"}[key]
    if kind == "书本" and len(path) == 3 and path[0] == "pages" and key == "type":
        return "页面类型"
    if kind == "音乐" and len(path) == 1:
        return MUSIC_SCENES.get(key)
    if kind == "物品分组":
        if key == "list":
            return "分组物品"
        if key == "icon":
            return "分组图标物品"
    if kind == "结构池" and key == "path":
        return "结构文件"
    if kind == "大型特征生成" and key == "height":
        return "生成高度"
    if kind == "声音":
        if key == "category":
            return "音效分类"
        if "sounds" in path and (key == "name" or type(key) is int):
            return "音效文件" if key == "name" else f"音效文件 {key + 1}"
    if kind == "状态效果" and "minecraft:particle_color" in path and type(key) is int and 0 <= key < 3:
        return ("红色（R）", "绿色（G）", "蓝色（B）")[key]
    return COMPONENT_NAMES.get(key) or FIELD_NAMES.get(key)


def field_hint(kind, path):
    entry = client_entity_field(kind, path)
    if entry is not None:
        return entry[1]
    return COMPONENT_HINTS.get((kind, path[-1]), "") if path else ""


def enum_choices(kind, path):
    "返回已由文档明确列出的选项。"
    if not path:
        return {}
    key = path[-1]
    if kind == "书本" and len(path) == 3 and path[0] == "pages" and key == "type":
        return BOOK_PAGE_TYPES
    if kind == "自定义命令":
        if command_arg(path) and key == "type":
            return COMMAND_TYPES
        if path == ("permission_level",):
            return PERMISSIONS
    if kind == "物品":
        if "netease:armor" in path and key == "armor_slot":
            return ARMOR_SLOTS
        if "netease:weapon" in path and key == "type":
            return WEAPON_TYPES
        if key == "custom_item_type":
            return ITEM_TYPES
        if key == "minecraft:use_animation":
            return USE_ANIMATIONS
    if kind == "声音" and key == "category":
        return SOUND_CATEGORIES
    if kind == "大型特征生成" and len(path) >= 2 and path[-2] == "center_pool_rotation" and type(key) is int:
        return {angle: f"{angle}°" for angle in (0, 90, 180, 270)}
    if kind == "自定义维度" and key == "netease:dimension_type":
        return {"minecraft:overworld": "主世界", "minecraft:nether": "下界", "minecraft:the_end": "末地"}
    if kind == "方块" and "netease:render_layer" in path and key == "value":
        return RENDER_LAYERS
    return {}


def color_style(kind, path):
    if kind == "状态效果" and path and path[-1] == "minecraft:particle_color":
        return "rgb"
    if kind == "方块" and "minecraft:map_color" in path and path[-1] in ("minecraft:map_color", "color"):
        return "hex"
    return ""


def accepts_decimal(kind, path):
    if kind == "书本" and path and type(path[-1]) is int:
        return book_vector(path[:-1])
    return kind == "物品" and path[-2:] == ("netease:cooldown", "duration")


def can_append_array(kind, path):
    return not (color_style(kind, path) == "rgb" or kind == "书本" and book_vector(path))


def numeric_range(kind, path):
    if kind == "状态效果" and "minecraft:particle_color" in path and type(path[-1]) is int:
        return 0, 255
    if kind in ("物品", "方块") and "minecraft:max_stack_size" in path:
        return 1, 64
    if kind == "物品" and "minecraft:max_damage" in path:
        return 0, 32767
    if kind == "方块":
        if "minecraft:block_light_emission" in path or "minecraft:block_light_absorption" in path:
            return 0, 1
        if "minecraft:light_emission" in path or "minecraft:light_dampening" in path:
            return 0, 15
    return None
