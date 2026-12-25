"哈哈开发菜单命令行入口"
import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from game_testing.log import game_session_info
from game_testing.cli import add_game_commands, add_launch_source, run_game_command
from game_testing.launcher import PYCHARM_PORT, find_project, launch_project_test
from work_library.library import export_project, locate_download, resolve_download, scan_projects
from desktop_tools.python_test import execute_local_python
from desktop_tools.model_tools import add_cli as add_model_cli, run_cli as run_model_cli
from desktop_tools.pylint_check import DEFAULT_TIMEOUT as PYLINT_TIMEOUT, check_python
from work_library.python_packages import complete_python_packages
from work_library.project_commands import run_project_command
from desktop_tools.structure_tools import CLI_TOOLS as STRUCTURE_CLI, VIEWS, add_cli as add_structure_cli, cli_invoke
from desktop_tools.project_file_backup import backup_project_file, list_project_file_backups, restore_project_file
from desktop_tools.project_files import list_project_file_categories, list_project_files, project_text, write_project_text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", type=Path, help="指定下载根目录、work 目录或账号目录")
    parser.add_argument("--account", help="指定作品账号，可用 accounts 查询")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("accounts", help="列出发现的本地作品账号")
    commands.add_parser("uuid", help="生成一个 UUID v4")
    lint = commands.add_parser("pylint", help="静态检查 .py 文件、文件夹或 ZIP 格式压缩包")
    lint.add_argument("path", type=Path)
    lint.add_argument("--timeout", type=int, default=PYLINT_TIMEOUT, help="检查超时时间（秒）")
    lint.add_argument("--strict", action="store_true", help="保留 Pylint 的完整错误诊断")
    listing = commands.add_parser("list", help="列出本地作品")
    listing.add_argument("--query", default="")
    create = commands.add_parser("create", help="创建空白地图或附加包")
    create.add_argument("kind", choices=("map", "addon"))
    create.add_argument("name")
    create.add_argument("--namespace", default="")
    create.add_argument("--game-type", type=int, choices=(0, 1, 2), default=1)
    create.add_argument("--world-type", type=int, choices=(1, 2), default=1)
    create.add_argument("--seed", default="")
    create.add_argument("--spawn", type=int, nargs=3, metavar=("X", "Y", "Z"))
    create.add_argument("--block-counts", type=int, nargs=2, default=(20, 20), metavar=("X", "Z"))
    importing = commands.add_parser("import", help="导入本机目录、ZIP 或基岩版作品压缩包")
    importing.add_argument("kind", choices=("map", "addon"))
    importing.add_argument("source", type=Path)
    importing.add_argument("--name")
    copying = commands.add_parser("copy", help="复制本地作品")
    copying.add_argument("project")
    copying.add_argument("--randomize-uuids", action="store_true")
    deletion = commands.add_parser("delete", help="将本地作品移到回收站")
    deletion.add_argument("project")
    rename = commands.add_parser("rename", help="修改本地作品名称")
    rename.add_argument("project")
    rename.add_argument("name")
    uuid = commands.add_parser("randomize-uuids", help="重新生成作品的包 UUID 并更新依赖和启用列表")
    uuid.add_argument("project")
    exporting = commands.add_parser("export", help="按 ID 导出本地作品")
    exporting.add_argument("project")
    exporting.add_argument("output", type=Path)
    export_scope = exporting.add_mutually_exclusive_group()
    export_scope.add_argument("--editor", action="store_true", help="导出编辑信息")
    export_scope.add_argument("--packs-only", action="store_true", help="附加包 ZIP 仅包含行为包和资源包")
    exporting.add_argument("--strip-python", action="store_true", help="移除 Python 注释，保留文档字符串")
    exporting.add_argument("--strip-pyc", action="store_true", help="ZIP 中省略 .pyc 文件")
    launch = commands.add_parser("launch", help="按作品 ID 启动本地游戏测试")
    add_launch_source(launch)
    launch.add_argument("--addon", action="append", default=[], help="地图或附加包测试额外加载的附加包 ID，可重复使用")
    launch.add_argument("--player", default="Developer", help="本地测试昵称")
    launch.add_argument("--game-exe", type=Path, help="手动指定 Minecraft.Windows.exe")
    launch.add_argument("--game-data", type=Path, help="手动指定 MinecraftPE_Netease 数据目录")
    launch.add_argument("--pycharm-port", type=int, nargs="?", const=PYCHARM_PORT, default=PYCHARM_PORT,
                        help="设置本地调试的 PyCharm 端口，默认 5678")
    launch.add_argument("--world-options", type=Path, help="从 JSON 文件读取本地测试世界设置")
    packages = commands.add_parser("complete-python-packages", help="补全作品行为包中缺失的 __init__.py")
    packages.add_argument("project")
    packages.add_argument("--preview", action="store_true", help="只列出缺失文件")
    python = commands.add_parser("python", help="使用内置 Python 执行本地脚本")
    inputs = python.add_mutually_exclusive_group(required=True)
    inputs.add_argument("script", type=Path, nargs="?", help="本地 .py 文件")
    inputs.add_argument("-c", "--code", help="执行一段 Python 代码")
    python.add_argument("--timeout", type=int, default=20, help="超时时间（秒），默认 20，最大 120")
    python.add_argument("--json", action="store_true", help="以 JSON 输出执行结果")
    python.add_argument("--capture-output", action="store_true", help="以 JSON 返回本次输出文本和按行数组")
    files = commands.add_parser("files", help="查看和编辑作品的游戏文件")
    file_actions = files.add_subparsers(dest="file_action", required=True)
    list_files = file_actions.add_parser("list", help="列出可编辑文件")
    list_files.add_argument("project")
    list_files.add_argument("--kind", help="文件分类，可用 files categories 查询")
    categories = file_actions.add_parser("categories", help="查看作品文件分类与数量")
    categories.add_argument("project")
    read_file = file_actions.add_parser("read", help="读取游戏文件或格式化 SNBT")
    read_file.add_argument("project")
    read_file.add_argument("path")
    read_file.add_argument("--position", type=int, nargs=3, metavar=("X", "Y", "Z"))
    read_file.add_argument("--json", action="store_true", help="包含文件 SHA-256 版本")
    write_file = file_actions.add_parser("write", help="校验文本并写回作品")
    write_file.add_argument("project")
    write_file.add_argument("path")
    write_file.add_argument("source", type=Path, help="UTF-8 文本文件")
    write_file.add_argument("--revision")
    write_file.add_argument("--find", help="只替换唯一匹配的文本")
    write_file.add_argument("--position", type=int, nargs=3, metavar=("X", "Y", "Z"))
    structure_read = file_actions.add_parser("structure-read", help="读取 .mcstructure 的 JSON 内容")
    structure_write = file_actions.add_parser("structure-write", help="用 JSON 或批量操作写回 .mcstructure")
    structure_create = file_actions.add_parser("structure-create", help="用 JSON 或尺寸新建 .mcstructure")
    structure_render = file_actions.add_parser("structure-render", help="将 .mcstructure 渲染为 PNG")
    for selector in (structure_read, structure_write, structure_create, structure_render):
        selector.add_argument("project")
        selector.add_argument("path")
        selector.add_argument("--params", type=Path, help="从 UTF-8 JSON 文件读取附加参数")
    for selector in (structure_read, structure_write):
        selector.add_argument("--position", type=int, nargs=3, metavar=("X", "Y", "Z"))
    for selector in (structure_write, structure_create):
        selector.add_argument("source", type=Path, nargs="?", help="含结构 NBT 数据的 UTF-8 JSON 文件")
    structure_read.add_argument("--metadata", action="store_true", help="附带文件版本和结构元数据")
    structure_read.add_argument("--offset", type=int)
    structure_read.add_argument("--limit", type=int)
    structure_read.add_argument("--palette-only", action="store_true", default=None)
    structure_write.add_argument("--revision")
    structure_create.add_argument("--root-name")
    structure_create.add_argument("--size", type=int, nargs=3, metavar=("X", "Y", "Z"))
    structure_create.add_argument("--fill")
    structure_render.add_argument("output", type=Path)
    structure_render.add_argument("--view", choices=VIEWS)
    structure_render.add_argument("--width", type=int)
    structure_render.add_argument("--height", type=int)
    structure_render.add_argument("--texture-dir")
    structure_render.add_argument("--yaw", type=float)
    structure_render.add_argument("--pitch", type=float)
    structure_render.add_argument("--overwrite", action="store_true", default=None)
    add_structure_cli(file_actions)
    options = file_actions.add_parser("creation-options", help="列出作品可新建的配置类型和模组包")
    options.add_argument("project")
    new_file = file_actions.add_parser("create", help="按菜单模板新增配置")
    new_file.add_argument("project")
    new_file.add_argument("kind", help="例如实体、物品、方块、书本、界面、ModAPI 配置")
    new_file.add_argument("name")
    new_file.add_argument("--pack", help="模组包的作品内相对路径")
    new_file.add_argument("--source", type=Path, help="从 UTF-8 文件读取初始内容")
    new_file.add_argument("--audio", help="新增声音时指定包内音频路径")
    new_file.add_argument("--category", default="neutral", help="新增声音的音效分类")
    update = file_actions.add_parser("update", help="按配置类型修改 JSON 字段")
    update.add_argument("project")
    update.add_argument("kind", help="配置类型，例如物品、方块、实体")
    update.add_argument("path")
    updates = update.add_mutually_exclusive_group(required=True)
    updates.add_argument("--changes", type=Path, help="包含字段修改数组的 JSON 文件")
    updates.add_argument("--format-version", help="设置配置格式版本，例如 1.20.50")
    delete = file_actions.add_parser("delete", help="将配置文件移到回收站或移除方块条目")
    copy = file_actions.add_parser("copy", help="复制同一个包中的配置")
    for action in (update, delete, copy):
        if action != update:
            action.add_argument("project")
            action.add_argument("path")
            action.add_argument("--kind")
        action.add_argument("--revision")
        action.add_argument("--entry", help="资源包 blocks.json 中的方块标识")
    copy.add_argument("--filename", help="新文件名（保留后缀）")
    copy.add_argument("--identifier", help="新的配置标识或界面命名空间")
    backup_file = file_actions.add_parser("backup", help="按原始字节备份作品内的文件")
    backup_file.add_argument("project")
    backup_file.add_argument("path")
    backup_file.add_argument("--revision")
    backups = file_actions.add_parser("backups", help="查询作品内的文件备份")
    backups.add_argument("project")
    backups.add_argument("--path")
    backups.add_argument("--limit", type=int, default=50)
    restore_file = file_actions.add_parser("restore", help="按备份 ID 还原作品文件")
    restore_file.add_argument("project")
    restore_file.add_argument("backup_id")
    restore_file.add_argument("--revision")
    restore_file.add_argument("--dry-run", action="store_true", help="校验备份并预览还原")
    add_game_commands(commands)
    add_model_cli(commands)
    args = parser.parse_args(argv)
    try:
        if args.command == "pylint":
            report = check_python(args.path, args.timeout, strict=args.strict)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return int(bool(report[0]["code_check"]))
        if args.command == "model":
            if args.model_action != "render-entities":
                print(json.dumps(run_model_cli(args), ensure_ascii=False, indent=2))
                return
            folder = Path(args.project)
            if folder.is_dir():
                result = run_model_cli(args, SimpleNamespace(folder=folder.absolute()))
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return int(not result["success"])
        if args.command == "uuid":
            print(run_project_command(None, (), "generate_uuid", {})["uuid"])
            return
        if args.command == "python":
            result = execute_local_python(args.code, args.script, args.timeout, capture_output=args.capture_output)
            if args.json or args.capture_output:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                sys.stdout.write(result["output"])
                if result["timed_out"]:
                    print(f"内置 Python 执行超时（{args.timeout} 秒）", file=sys.stderr)
            return 124 if result["timed_out"] else result["exit_code"]
        if args.command == "game":
            result = run_game_command(args)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if isinstance(result, dict) and (result.get("success") is False or
                                             result.get("status") in ("failed", "cancelled")):
                return 1
            return
        if args.command == "files" and args.file_action in STRUCTURE_CLI and Path(args.project).is_absolute():
            print(json.dumps(cli_invoke(SimpleNamespace(folder=Path(args.project)), args), ensure_ascii=False, indent=2))
            return
        location = resolve_download(args.download) if args.download else locate_download()
        if not location:
            raise ValueError("找不到 MCStudioDownload，请使用 --download 指定")
        if args.command == "accounts":
            print(json.dumps([{"account": cpp.parent.name, "path": str(cpp)} for cpp in location.accounts],
                             ensure_ascii=False, indent=2))
            return
        if args.account:
            location = location.select(args.account)
        projects = scan_projects(location.cpp)
        if args.command in ("create", "import"):
            options = vars(args).copy()
            if args.command == "import":
                options["source"] = str(args.source.absolute())
            result = run_project_command(location.cpp, projects, args.command + "_project", options)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if args.command == "list":
            query = args.query.casefold()
            for project in projects:
                if query in project.name.casefold() or query in project.folder.name.casefold():
                    print(f"{project.folder.name}\t{project.kind}\t{project.name}")
            return
        if args.command == "launch":
            options = json.loads(args.world_options.read_text(encoding="utf-8-sig")) if args.world_options else None
            launched = launch_project_test(projects, args.project, location.download, args.addon, args.player,
                                           args.game_exe, args.game_data, debug=args.debug,
                                           pycharm_port=args.pycharm_port, world_options=options, source=args.source,
                                           cleanup=args.cleanup)
            print(json.dumps(game_session_info(launched), ensure_ascii=False))
            return
        project = find_project(projects, args.project)
        if args.command == "model":
            result = run_model_cli(args, project)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(not result["success"])
        project_commands = {"copy": "copy_project", "delete": "delete_project", "rename": "rename_project",
                            "randomize-uuids": "randomize_project_uuids"}
        if args.command in project_commands:
            options = vars(args) | {"id": project.folder.name}
            result = run_project_command(location.cpp, projects, project_commands[args.command], options)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if args.command == "complete-python-packages":
            result = complete_python_packages(project.folder, preview=args.preview)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(bool(result["errors"]))
        if args.command == "files":
            if args.file_action in STRUCTURE_CLI:
                result = cli_invoke(project, args)
            elif args.file_action == "list":
                result = list_project_files(project, args.kind)
            elif args.file_action == "backup":
                result = backup_project_file(project, args.path, args.revision)
            elif args.file_action == "backups":
                result = list_project_file_backups(project, args.path, args.limit)
            elif args.file_action == "restore":
                result = restore_project_file(project, args.backup_id, args.revision, dry_run=args.dry_run)
            elif args.file_action == "categories":
                result = list_project_file_categories(project)
            elif args.file_action == "read":
                result = project_text(project, args.path, position=args.position)
                if not args.json:
                    sys.stdout.write(result["text"])
                    return
            elif args.file_action == "write":
                result = write_project_text(project, args.path, args.source.read_text(encoding="utf-8-sig"),
                                            args.revision, args.find, args.position)
            else:
                options = vars(args) | {"id": project.folder.name}
                if args.file_action == "create" and args.source is not None:
                    options["text"] = args.source.read_text(encoding="utf-8-sig")
                if args.file_action == "update":
                    options["changes"] = (json.loads(args.changes.read_text(encoding="utf-8-sig")) if args.changes
                                          else [{"path": ["format_version"], "value": args.format_version}])
                command = {"create": "create_project_config", "creation-options": "list_project_creation_options",
                           "update": "update_project_config", "delete": "delete_project_config",
                           "copy": "copy_project_config"}[args.file_action]
                result = run_project_command(location.cpp, projects, command, options)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        if args.command == "export":
            skipped = export_project(project, args.output, args.editor, args.strip_python,
                                     packs_only=args.packs_only, clean_pyc=args.strip_pyc)
            for file, reason in skipped:
                print(f"原样保留 {file} · {reason}", file=sys.stderr)
    except Exception as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
