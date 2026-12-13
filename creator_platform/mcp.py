"把开发者平台的查询和联机大厅配置接口开放给本机 MCP。"
from creator_platform.api import PortalError
from creator_platform.channels import MailPage
from creator_platform.insights import RANK_KINDS, RANK_TYPES
from creator_platform.lobby import ENVIRONMENTS, load_lobby_configuration, save_operations, save_sort_key
from creator_platform.portal import CreatorClient


def tool(name, description, properties, required=(), *, read_only=True, destructive=False):
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": list(required),
                        "additionalProperties": False},
        "annotations": {"readOnlyHint": read_only, **({"destructiveHint": destructive} if not read_only else {})},
    }


PLATFORM = {"type": "string", "enum": ["pe", "pc"], "default": "pe"}
PAGE = {"type": "integer", "minimum": 1, "maximum": 10000, "default": 1}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}
QUERY = {"type": "string", "maxLength": 160, "default": ""}
WORK_ID = {"type": "string", "minLength": 1, "maxLength": 128}
CONFIG_JSON = {"type": "string", "maxLength": 128 * 1024, "default": ""}
PORTAL_TOOLS = (
    tool("portal_overview", "读取网易开发者平台工作台的收入与下载概览。使用本软件已有登录会话", {}),
    tool("portal_list_works", "搜索或分页查看账号在开发者官网的作品", {
        "platform": PLATFORM, "page": PAGE, "limit": LIMIT, "query": QUERY,
    }),
    tool("portal_get_work", "按作品 ID 查看开发者平台的作品详情", {
        "platform": PLATFORM, "id": WORK_ID,
    }, ("id",)),
    tool("portal_get_work_actions", "查询作品当前允许的自测、审核和发布操作", {
        "platform": PLATFORM, "id": WORK_ID,
    }, ("id",)),
    tool("portal_get_work_review_feedback", "查看指定作品的审核意见", {
        "platform": PLATFORM, "id": WORK_ID,
    }, ("id",)),
    tool("portal_get_unread_mail_count", "查看开发者平台站内未读邮件数量", {}),
    tool("portal_get_lobby_configuration", "读取手游联机大厅的运营配置历史和两个环境的存储排序键", {
        "id": WORK_ID,
    }, ("id",)),
    tool("portal_set_lobby_operations", "提交联机大厅运营配置。至少提供一个环境的 JSON 对象或数组文本，提交前校验",
         {"id": WORK_ID, "config_note": {"type": "string", "minLength": 1, "maxLength": 1024},
          "self_test_config": {**CONFIG_JSON, "description": "手机自测环境的 JSON 文本，空白时省略此字段"},
          "obt_config": {**CONFIG_JSON, "description": "正式服环境的 JSON 文本，空白时省略此字段"}},
         ("id", "config_note"), read_only=False, destructive=True),
    tool("portal_update_lobby_sort_key", "向指定环境添加或移除一个联机大厅存储排序键",
         {"id": WORK_ID, "action": {"type": "string", "enum": ["add", "remove"]},
          "environment": {"type": "string", "enum": list(ENVIRONMENTS)},
          "key": {"type": "string", "minLength": 1, "maxLength": 256}},
         ("id", "action", "environment", "key"), read_only=False, destructive=True),
    tool("portal_list_player_records", "读取手游作品的公开评论或玩家反馈，支持作品名称、编号筛选及正反序", {
        "kind": {"type": "string", "enum": ["comment", "feedback"]}, "query": QUERY, "page": PAGE,
        "limit": {"type": "integer", "enum": [10, 20, 50], "default": 10},
        "order": {"type": "string", "enum": ["DESC", "ASC"], "default": "DESC"},
    }, ("kind",)),
    tool("portal_list_mail", "查看官网站内邮件列表，支持按标题和未读状态筛选", {
        "type": {"type": "string", "enum": sorted(set(MailPage.types.values())), "default": "all"},
        "query": QUERY, "page": PAGE, "limit": LIMIT, "unread": {"type": "boolean", "default": False},
    }),
    tool("portal_list_rank", "查看官网作品榜单", {
        "type": {"type": "string", "enum": list(RANK_TYPES.values()), "default": "pe_hot"},
        "kind": {"type": "string", "enum": list(RANK_KINDS.values()), "default": "mods"},
        "page": PAGE, "limit": LIMIT,
    }),
)
PORTAL_SCHEMAS = {schema["name"]: schema["inputSchema"] for schema in PORTAL_TOOLS}


def validated_arguments(name, arguments):
    schema = PORTAL_SCHEMAS[name]
    properties = schema["properties"]
    if arguments.keys() - properties.keys() or any(key not in arguments for key in schema["required"]):
        raise ValueError("请按官网工具定义填写参数")
    values = {}
    for key, specification in properties.items():
        value = arguments.get(key, specification.get("default"))
        kind = {"string": str, "integer": int, "boolean": bool}[specification["type"]]
        if type(value) is not kind or ("enum" in specification and value not in specification["enum"]):
            raise ValueError(f"官网工具参数 {key} 无效")
        if kind is int and not specification.get("minimum", value) <= value <= specification.get("maximum", value):
            raise ValueError(f"官网工具参数 {key} 超出范围")
        if kind is str:
            # 保留 JSON 的前导空白，让校验错误的行列与输入一致。
            if not key.endswith("_config"):
                value = value.strip()
            if len(value) < specification.get("minLength", 0) or len(value) > specification.get("maxLength", 160):
                raise ValueError(f"官网工具参数 {key} 长度无效")
        values[key] = value
    return values


def call_portal_tool(name, arguments):
    args = validated_arguments(name, arguments)
    client = CreatorClient()
    try:
        if name == "portal_overview":
            return client.run("overview")
        resource_actions = {"portal_get_work": "get", "portal_get_work_actions": "actions",
                            "portal_get_work_review_feedback": "feedback"}
        if name in resource_actions:
            return client.run("resource", resource_actions[name], "--category", args["platform"], "--", args["id"])
        if name == "portal_get_unread_mail_count":
            return client.run("mail", "count")
        if name == "portal_get_lobby_configuration":
            item = load_lobby_configuration(client.home, args["id"])
            return {"id": args["id"], "lobby_config_op_log": item.get("lobby_config_op_log") or [],
                    "lobby_sort_key": item.get("lobby_sort_key") or {}}
        if name == "portal_set_lobby_operations":
            values = {environment: args[f"{environment}_config"] for environment in ENVIRONMENTS}
            if not any(value.strip() for value in values.values()):
                raise ValueError("请至少填写一个环境的 JSON 配置")
            return save_operations(client.home, args["id"], args["config_note"], values)
        if name == "portal_update_lobby_sort_key":
            return save_sort_key(client.home, args["id"], args["action"], args["environment"], args["key"])
        paging = ("--page", str(args["page"]), "--limit", str(args["limit"]))
        if name == "portal_list_works":
            return client.list_works(args["platform"], *paging, f"--query={args['query']}")
        if name == "portal_list_player_records":
            offset = (args["page"] - 1) * args["limit"]
            return client.run_player("list", args["kind"], str(offset), str(args["limit"]),
                                     args["order"], args["query"])
        if name == "portal_list_mail":
            unread = ("--unread",) if args["unread"] else ()
            return client.run("mail", "list", "--type", args["type"], *paging, f"--query={args['query']}", *unread)
        kind = "mods" if args["type"] == "hot_search" else args["kind"]
        return client.run("rank", "--type", args["type"], "--kind", kind, *paging)
    except PortalError as error:
        raise ValueError(str(error)) from None
