"网易开发端本地游戏测试的 cppconfig 设置"

DEFAULT_LOCAL_DEBUG = True
WORLD_CHOICES = {
    "game_type": ("游戏模式", {"生存": 0, "创造": 1, "冒险": 2, "旁观": 6}),
    "difficulty": ("难度", {"和平": 0, "简单": 1, "普通": 2, "困难": 3}),
    "world_type": ("世界类型", {"无限": 1, "超平坦": 2}),
}
DEFAULT_WORLD_TYPE = WORLD_CHOICES["world_type"][1]["无限"]
WORLD_FLAGS = {
    "cheat": "启用作弊",
    "start_with_map": "初始地图",
    "bonus_items": "奖励箱",
    "is_hardcore": "极限模式",
}
RULE_FLAGS = {
    "keep_inventory": "保留物品栏",
    "show_coordinates": "显示坐标",
    "daylight_cycle": "昼夜循环",
    "weather_cycle": "天气循环",
    "command_blocks_enabled": "命令方块",
}
WORLD_OPTIONS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        **{key: {"type": "integer", "enum": list(values.values()),
                 "description": "、".join(f"{value} {label}" for label, value in values.items())}
           for key, (_, values) in WORLD_CHOICES.items()},
        **{key: {"type": "boolean", "description": label} for key, label in WORLD_FLAGS.items()},
        "seed": {"type": "string", "maxLength": 128, "description": "世界种子，留空时附加包测试随机生成，地图测试沿用存档"},
        "cheat_info": {
            "type": "object",
            "additionalProperties": False,
            "properties": {key: {"type": "boolean", "description": label} for key, label in RULE_FLAGS.items()},
        },
        "render_engine": {"description": "渲染引擎，studio 表示沿用 MC Studio，省略则用客户端默认",
                          "anyOf": [{"type": "integer", "minimum": 0, "maximum": 2147483647}, {"const": "studio"}]},
    },
}


def cppconfig_options(world_id, options, studio_config):
    result = {"world_info": {"level_id": world_id}}
    if options is None:
        return result
    if not isinstance(options, dict):
        raise ValueError("世界设置应为 JSON 对象")
    world_info = result["world_info"]
    for key, value in options.items():
        if key in WORLD_CHOICES:
            label, choices = WORLD_CHOICES[key]
            if type(value) is not int or value not in choices.values():
                raise ValueError(f"{label}不在可用选项中")
        elif key in WORLD_FLAGS:
            if type(value) is not bool:
                raise ValueError(f"{WORLD_FLAGS[key]}应为布尔值")
        elif key == "seed":
            if not isinstance(value, str) or len(value) > 128:
                raise ValueError("世界种子应为不超过 128 字符的字符串")
            value = value.strip()
            if not value:
                continue
        elif key == "cheat_info":
            if not isinstance(value, dict):
                raise ValueError("游戏规则应为 JSON 对象")
            for rule, enabled in value.items():
                if rule not in RULE_FLAGS or type(enabled) is not bool:
                    raise ValueError(f"无效的游戏规则：{rule}")
            if not value:
                continue
            value = dict(value)
        elif key == "render_engine":
            code = studio_config.get("render_engine") if value == "studio" else value
            if type(code) is not int or not 0 <= code <= 2147483647:
                raise ValueError("渲染引擎应为已知数字，或选择使用 MC Studio 的渲染设置")
            result[key] = code
            continue
        else:
            raise ValueError(f"未知的世界设置：{key}")
        world_info[key] = value
    if world_info.get("is_hardcore"):
        world_info.update(game_type=0, difficulty=3, cheat=False, start_with_map=False, bonus_items=False)
    return result
