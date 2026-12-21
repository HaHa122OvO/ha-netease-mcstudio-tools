"作品库命令与 MCP 共享操作。"
from pathlib import Path
from uuid import uuid4

from desktop_tools.project_files import copy_config, create_config, creation_options, delete_config, update_config
from work_library.addon_config import save_addon_configuration
from work_library.addon_uuid import regenerate_uuids
from work_library.library import duplicate_project, export_project, read_project
from work_library.project_creation import CREATE_OPTIONS, create_project, work_name
from work_library.project_import import import_project
from work_library.recycle_project import recycle_project


TEXT = {"type": "string"}
FLAG = {"type": "boolean"}
KIND = {"type": "string", "enum": ["map", "addon"]}
ID = {"id": TEXT}
CONFIG = ID | {"path": TEXT, "kind": TEXT, "revision": TEXT, "entry": TEXT}
CHANGES = {"type": "array", "minItems": 1, "items": {"type": "object", "required": ["path"],
           "properties": {"op": {"enum": ["set", "remove"]}, "value": {},
                          "path": {"type": "array", "minItems": 1, "items": {"anyOf": [TEXT, {"type": "integer", "minimum": 0}]}}}}}


def tool(name, description, properties, required=(), *, read_only=False, destructive=False):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "additionalProperties": False, "properties": properties,
                            "required": list(required)},
            "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive}}


PROJECT_TOOLS = (
    tool("generate_uuid", "生成一个随机 UUID v4", {}, read_only=True),
    tool("create_project", "在当前账号创建空白地图或附加包", {"kind": KIND, "name": TEXT, **CREATE_OPTIONS}, ("kind", "name")),
    tool("import_project", "从本机绝对路径导入地图或附加包到当前账号，支持文件夹和 ZIP",
         {"source": TEXT, "kind": KIND, "name": TEXT}, ("source", "kind")),
    tool("rename_project", "修改本地作品名称", ID | {"name": TEXT}, ("id", "name")),
    tool("copy_project", "复制本地作品，可为副本重新生成包 UUID", ID | {"randomize_uuids": FLAG}, ("id",)),
    tool("delete_project", "将本地作品移到 Windows 回收站", ID, ("id",), destructive=True),
    tool("export_project", "将作品导出为本机 ZIP 文件", ID | {"output": TEXT, "editor": FLAG, "packs_only": FLAG,
         "strip_python": FLAG, "strip_pyc": FLAG}, ("id", "output"), destructive=True),
    tool("randomize_project_uuids", "重新生成作品的包 UUID，同步包依赖与世界启用列表", ID, ("id",), destructive=True),
    tool("list_project_creation_options", "查询作品可以新建的配置类型和可选模组包", ID, ("id",), read_only=True),
    tool("create_project_config", "用菜单模板创建并校验作品配置。新增声音时 audio 指向包内已有音频文件",
         ID | {"kind": TEXT, "pack": TEXT, "name": TEXT, "text": TEXT, "audio": TEXT, "category": TEXT},
         ("id", "kind", "name")),
    tool("update_project_config", "按配置类型校验并修改 JSON 字段，例如物品的 format_version。path 是文件路径，changes.path 是字段路径数组",
         CONFIG | {"changes": CHANGES}, ("id", "path", "kind", "changes")),
    tool("delete_project_config", "将配置文件移到回收站；传 entry 时仅移除 blocks.json 内对应方块条目",
         CONFIG, ("id", "path"), destructive=True),
    tool("copy_project_config", "在同一个包目录复制配置。实体、物品和方块需要新标识，界面需要新命名空间",
         CONFIG | {"filename": TEXT, "identifier": TEXT}, ("id", "path")),
)
PROJECT_TOOL_NAMES = {entry["name"] for entry in PROJECT_TOOLS}
LIBRARY_CHANGES = {"create_project", "import_project", "copy_project", "delete_project", "rename_project"}


def project_details(project):
    return {"id": project.folder.name, "name": project.name, "kind": project.kind, "path": str(project.folder)}


def absolute_path(value, label):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError(f"{label}必须使用本机绝对路径")
    return Path(value)


def run_project_command(cpp, projects, command, args):
    if command == "generate_uuid":
        return {"uuid": str(uuid4())}
    if command == "create_project":
        return create_project(cpp, args.get("kind"), args.get("name"),
                              **{key: args[key] for key in CREATE_OPTIONS if key in args})
    if command == "import_project":
        return import_project(cpp, absolute_path(args.get("source"), "导入来源"), args.get("kind"), args.get("name"))
    project = next((item for item in projects if item.folder.name == args.get("id")), None)
    if project is None:
        raise ValueError("未找到所选作品 ID")
    workspace = cpp / ("Map" if project.kind == "地图" else "AddOn")
    if command == "copy_project":
        names = {item.name.casefold() for item in projects if item.kind == project.kind}
        result = duplicate_project(project, workspace, names, randomize=args.get("randomize_uuids", False))
        return project_details(result)
    if command == "delete_project":
        recycle_project(project.folder, workspace)
        return {"id": project.folder.name, "recycled": True}
    if command == "rename_project":
        backup = save_addon_configuration(project.folder, work_name(args.get("name")), (), False)
        result = project_details(read_project(project.folder, project.kind))
        result["backup"] = str(backup) if backup else None
        return result
    if command == "export_project":
        output = absolute_path(args.get("output"), "导出位置")
        if output.suffix.lower() != ".zip":
            raise ValueError("导出文件名应以 .zip 结尾")
        if args.get("editor") and args.get("packs_only"):
            raise ValueError("导出编辑信息与仅导出模组包不能同时使用")
        skipped = export_project(project, output, args.get("editor", False), args.get("strip_python", False),
                                 packs_only=args.get("packs_only", False), clean_pyc=args.get("strip_pyc", False))
        return {"id": project.folder.name, "path": str(output), "skipped": skipped}
    if command == "randomize_project_uuids":
        from desktop_tools.project_files import root_path

        count, _ = regenerate_uuids(root_path(project))
        return {"id": project.folder.name, "replaced": count}
    if command == "list_project_creation_options":
        return creation_options(project)
    if command == "create_project_config":
        return create_config(project, args.get("kind"), args.get("pack"), args.get("name"), text=args.get("text"),
                             audio=args.get("audio"), category=args.get("category", "neutral"))
    if command == "update_project_config":
        return update_config(project, args.get("path"), args.get("kind"), args.get("changes"),
                             args.get("revision"), args.get("entry"))
    if command == "delete_project_config":
        return delete_config(project, args.get("path"), args.get("kind"), args.get("revision"), args.get("entry"))
    if command == "copy_project_config":
        return copy_config(project, args.get("path"), args.get("filename"), args.get("kind"), args.get("identifier"),
                           args.get("revision"), args.get("entry"))
    raise ValueError("未知作品操作")
