"哈哈开发菜单命令行入口"
import argparse
import json
import os
from pathlib import Path
import sys

from game_testing.log import game_session_info
from game_testing.cli import add_game_commands, add_launch_source, run_game_command
from game_testing.launcher import PYCHARM_PORT, find_project, launch_project_test
from work_library.library import export_project, locate_download, resolve_download, scan_projects
from desktop_tools.python_test import execute_local_python
from work_library.python_packages import complete_python_packages
from desktop_tools.structure_tools import CLI_TOOLS as STRUCTURE_CLI, VIEWS, add_cli as add_structure_cli, cli_invoke
from desktop_tools.project_file_backup import backup_project_file, list_project_file_backups, restore_project_file
from desktop_tools.project_files import list_project_file_categories, list_project_files, project_text, write_project_text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", type=Path, help="指定下载根目录、work 目录或账号目录")
    parser.add_argument("--account", help="指定作品账号，可用 accounts 查询")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("accounts", help="列出发现的本地作品账号")
    listing = commands.add_parser("list", help="列出本地作品")
    listing.add_argument("--query", default="")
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
    structure_render.add_argument("--yaw", type=float)
    structure_render.add_argument("--pitch", type=float)
    structure_render.add_argument("--overwrite", action="store_true", default=None)
    add_structure_cli(file_actions)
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
    args = parser.parse_args(argv)
    try:
        if args.command == "python":
            result = execute_local_python(args.code, args.script, args.timeout)
            if args.json:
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
            from types import SimpleNamespace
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
                                           pycharm_port=args.pycharm_port, world_options=options, source=args.source)
            print(json.dumps(game_session_info(launched), ensure_ascii=False))
            return
        project = find_project(projects, args.project)
        if args.command == "complete-python-packages":
            result = complete_python_packages(project.folder, preview=args.preview)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(bool(result["errors"]))
        if args.command == "files":
            if args.file_action in STRUCTURE_CLI:
                result = cli_invoke(project,args)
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
            else:
                result = write_project_text(project, args.path, args.source.read_text(encoding="utf-8-sig"),
                                            args.revision, position=args.position)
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