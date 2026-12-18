"从作品库启动网易基岩版的独立测试存档"
from contextlib import nullcontext
import ctypes
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import ttk
from time import monotonic
from uuid import uuid4
import xml.etree.ElementTree as ET

from work_library.map_pack_import import KINDS, discover_packs, display_version, linked, read_pack, read_world_pack_rows, skipped_entries, world_lists
from bedrock_ui.collections import CheckList
from bedrock_ui.dialogs import CenteredDialog, filedialog, messagebox
from bedrock_ui.widgets import dropdown, progress, text_input
from game_testing.startup import GameStartup, PREPARATION
from game_testing.log import GameLogSession, LOG_ROOT, PYCHARM_ATTACH, open_game_log
from game_testing.debug import DebugChannel, META_NAME, install_debug_pack
from game_testing.options import DEFAULT_WORLD_TYPE, RULE_FLAGS, WORLD_CHOICES, WORLD_FLAGS, cppconfig_options
from game_testing.bedrock_level import configure_level, seed_number
from game_testing.map_source import ExternalTestMap, open_test_map

ASSETS = Path(__file__).resolve().parents[1] / "game_test_assets"
EXE_NAME = "Minecraft.Windows.exe"
VERSION = re.compile(r"\d+(?:\.\d+)+\Z")
VERSION_PREFIX = re.compile(r"[0-9]+(?:\.[0-9]+)*")
PYCHARM_PORT = 5678
MIN_BREAKPOINT_VERSION = (3, 7, 0, 222545)
TEST_PREFERENCES = LOG_ROOT.parent / "test_preferences"


def test_preferences_path(project_folder):
    project_key = os.path.normcase(os.path.abspath(project_folder))
    return TEST_PREFERENCES / (sha256(project_key.encode("utf-8")).hexdigest() + ".json")


def read_test_preferences(project_folder):
    try:
        values = json.loads(test_preferences_path(project_folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return values if isinstance(values, dict) else {}


def save_test_preferences(project_folder, values):
    target = test_preferences_path(project_folder)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as stream:
        staged = Path(stream.name)
    try:
        write_json(staged, values)
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


def find_game_versions(download):
    if download is None:
        return ()
    root = download / "game" / "MinecraftPE_Netease"
    if not root.is_dir():
        return ()
    binaries = []
    for folder in root.iterdir():
        version = VERSION_PREFIX.match(folder.name)
        executable = folder / EXE_NAME
        if version and executable.is_file():
            number = tuple(map(int, version[0].split(".")))
            binaries.append((number, folder.name, executable))
    binaries.sort(reverse=True)
    return tuple(executable for _, _, executable in binaries)


def find_game_exe(download):
    return next(iter(find_game_versions(download)), None)


def default_game_data_dir():
    return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / "MinecraftPE_Netease"


def find_project(projects, identifier):
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("请提供作品 ID")
    matches = [item for item in projects if item.folder.name.casefold() == identifier.casefold()]
    if len(matches) != 1:
        raise ValueError(f"未找到唯一匹配的作品 ID：{identifier}")
    return matches[0]


def launch_project_test(projects, project_id, download, addon_ids=(), player="Developer", executable=None,
                        data_root=None, debug=None, pycharm_port=PYCHARM_PORT, world_options=None, *, source=None):
    if source is not None and project_id is not None:
        raise ValueError("作品 ID 和外部地图路径只能提供一个")
    if not isinstance(player, str) or not player.strip() or len(player.strip()) > 64:
        raise ValueError("测试昵称应为 1 到 64 个字符")
    if not isinstance(addon_ids, (list, tuple)) or len(addon_ids) > 16:
        raise ValueError("附加包 ID 列表最多可选择 16 项")
    extra = [find_project(projects, identifier) for identifier in addon_ids]
    if any(addon.kind != "附加包" for addon in extra):
        raise ValueError("附加模组必须是附加包工程")
    executable = executable or find_game_exe(download)
    if not executable:
        raise ValueError("找不到 Minecraft.Windows.exe，请在游戏测试窗口手动选择")
    if debug is None:
        debug = source is None
    selected_map = open_test_map(Path(source)) if source is not None else nullcontext(find_project(projects, project_id))
    startup = GameStartup()
    with selected_map as project:
        binary, world = prepare_game_test(project, executable, data_root or default_game_data_dir(), player,
                                          [addon.folder for addon in extra], debug=debug, pycharm_port=pycharm_port,
                                          world_options=world_options, startup=startup)
    try:
        return start_game(binary, world, project.name, startup=startup)
    except OSError as error:
        raise OSError(f"{error}，测试存档已生成在 {world}") from error


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def ignore_test_entries(parent, names):
    return set(skipped_entries(parent, names)) | {name for name in names if name.startswith('.')}


def studio_test_config(project_folder):
    "读取作品所属账号最近一份带有效 UID 的 MC Studio 本地测试配置"
    cpp = project_folder.parent.parent
    account = cpp.parent
    work = account.parent
    if cpp.name.casefold() != "cpp" or work.name.casefold() != "work":
        return {}
    config_dir = work.parent / "game" / "config" / account.name / "Cpp" / "MC_GAME"
    candidates = []
    for path in config_dir.glob("*.cppconfig"):
        try:
            candidates.append((path.stat().st_mtime_ns, path))
        except OSError:
            continue
    for _, path in sorted(candidates, reverse=True):
        try:
            config = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        player_info = config.get("player_info") if isinstance(config, dict) else None
        uid = player_info.get("user_id") if isinstance(player_info, dict) else None
        if type(uid) is int and uid > 0:
            return config
    return {}


def pycharm_server_id(projects):
    for project in projects:
        try:
            workspace = ET.parse(project / ".idea" / "workspace.xml")
        except (OSError, ET.ParseError):
            continue
        for template in workspace.findall(".//component[@name='RunManager']/configuration[@type='DAPConfiguration']"):
            option = template.find("option[@name='serverId']")
            attach = template.find("option[@name='attachConfiguration']")
            if option is None or not option.get("value") or attach is None:
                continue
            try:
                template_config = json.loads(attach.get("value", ""))
            except ValueError:
                continue
            if isinstance(template_config, dict) and template_config.get("type") == "python":
                return option.get("value")
    return "ha-developer-menu-python-attach"


def pycharm_project_roots(project, source_pairs):
    roots = dict.fromkeys((project,))
    for original, _ in source_pairs:
        pack = Path(original)
        if not pack.is_relative_to(project) or not pack.resolve().is_relative_to(project) or linked(pack):
            continue
        for idea in (pack / ".idea", *pack.glob("*/.idea"), *pack.glob("*/*/.idea")):
            if idea.is_dir() and not linked(idea) and idea.resolve().is_relative_to(project):
                root = idea.parent
                if not linked(root) and root.resolve() == root:
                    roots[root] = None
    return tuple(roots)


def write_pycharm_run_config(project, config, template_project=None):
    "创建本项目的 LSP4IJ 附加配置，保留用户现有的运行配置"
    idea = project / ".idea"
    folder = idea / "runConfigurations"
    target = folder / "HaDeveloperMenu_Attach.xml"
    if any(linked(path) for path in (idea, folder, target)):
        raise ValueError("PyCharm 配置目录或文件是链接")
    server_id = pycharm_server_id(dict.fromkeys((project, template_project or project)))

    root = ET.Element("component", name="ProjectRunConfigurationManager")
    run = ET.SubElement(root, "configuration", {
        "default": "false", "name": "哈哈开发菜单 · 附加游戏",
        "type": "DAPConfiguration", "factoryName": "DAPConfiguration",
    })
    for key, value in {
        "attachAddress": "127.0.0.1", "attachPort": str(config["connect"]["port"]),
        "attachConfigurationId": "attach.json",
        "attachConfiguration": json.dumps(config, ensure_ascii=False),
        "debugMode": "ATTACH", "serverId": server_id, "workingDirectory": "$PROJECT_DIR$",
    }.items():
        ET.SubElement(run, "option", name=key, value=value)
    mappings = ET.SubElement(ET.SubElement(run, "option", name="serverMappings"), "list")
    ET.SubElement(mappings, "ServerMappingSettings", language="Python", languageId="python")
    ET.SubElement(run, "method", v="2")
    ET.indent(root, space="  ")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".tmp", delete=False) as stream:
        staged = Path(stream.name)
        stream.write(ET.tostring(root, encoding="utf-8"))
    try:
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


def collect_test_packs(projects):
    packs_by_id = {}
    for addon in dict.fromkeys(folder.resolve(strict=True) for folder in projects):
        for pack in discover_packs(addon):
            if (linked(pack.folder) or linked(pack.folder / "manifest.json")
                    or not pack.folder.resolve().is_relative_to(addon)):
                raise ValueError(f"附加包内有链接目录或清单：{pack.folder}")
            previous = packs_by_id.get(pack.pack_id)
            if previous and previous.folder != pack.folder:
                raise ValueError(f"模组 UUID 冲突：{previous.folder.name} 和 {pack.folder.name}")
            packs_by_id[pack.pack_id] = pack
    return tuple(packs_by_id.values())


def add_test_packs(world, packs, startup=None):
    "将选中的包加入正在准备的测试副本"
    if not packs:
        return []
    required_ids = {pack.pack_id for pack in packs}
    existing = {}
    for kind in KINDS:
        directory = world / kind
        if not directory.is_dir():
            continue
        for child in directory.iterdir():
            manifest = child / "manifest.json"
            if linked(child) or linked(manifest) or not manifest.is_file():
                continue
            try:
                installed = read_pack(child)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if installed.pack_id not in required_ids:
                continue
            if installed.pack_id in existing:
                raise ValueError(f"地图内存在重复的包 UUID：{installed.pack_id}")
            existing[installed.pack_id] = installed

    edits = {}
    sources = []
    for number, pack in enumerate(packs, 1):
        if startup is not None:
            startup.prepare(2, f"{number}/{len(packs)} · {pack.folder.name}")
        installed = existing.get(pack.pack_id)
        if installed is not None:
            if (installed.folder.parent != world / pack.kind or installed.kind != pack.kind
                    or installed.version != pack.version):
                raise ValueError(f"地图已有同 UUID 的包 {installed.folder.name}（{display_version(installed.version)}），"
                                 f"所选的 {pack.folder.name} 为 {display_version(pack.version)} 或包类型不同")
        else:
            directory = world / pack.kind
            target = directory / pack.folder.name
            suffix = 0
            while target.exists():
                suffix += 1
                target = directory / (pack.pack_id if suffix == 1 else f"{pack.pack_id}_{suffix}")
            shutil.copytree(pack.folder, target, ignore=ignore_test_entries)
            sources.append((str(pack.folder), target.relative_to(world).as_posix()))
        for path in world_lists(world, pack.kind):
            if path not in edits:
                edits[path] = read_world_pack_rows(path)
            rows = edits[path]
            matches = [row for row in rows if str(row.get("pack_id", "")).lower() == pack.pack_id]
            if matches:
                for row in matches:
                    row["version"] = pack.version
            else:
                rows.append({"pack_id": pack.pack_id, "version": pack.version, "type": "Addon"})
    for path, rows in edits.items():
        write_json(path, rows)
    return sources


def prepare_game_test(project, executable, data_root, player, additional=(), debug=False,
                      pycharm_port=PYCHARM_PORT, world_options=None, *, startup=None):
    executable = executable.resolve(strict=True)
    if not executable.is_file() or executable.name.casefold() != EXE_NAME.casefold():
        raise ValueError(f"请选择网易基岩版的 {EXE_NAME}")
    if not player.strip():
        raise ValueError("请填写本地测试昵称")
    version = executable.parent.name
    breakpoint_supported = not VERSION.fullmatch(version) or tuple(map(int, version.split("."))) >= MIN_BREAKPOINT_VERSION
    attach_enabled = debug and breakpoint_supported
    if attach_enabled and (type(pycharm_port) is not int or not 1 <= pycharm_port <= 65535):
        raise ValueError("PyCharm 断点端口应为 1 到 65535")
    source = project.folder.resolve(strict=True)
    worlds = data_root.resolve() / "minecraftWorlds"
    if linked(worlds):
        raise ValueError("游戏存档目录是链接，请检查所选游戏数据目录")
    if worlds.is_relative_to(source) or source.is_relative_to(worlds):
        raise ValueError("游戏存档目录与原工程目录不能重叠")

    map_project = project.kind == "地图"
    if map_project and (not (source / "level.dat").is_file() or linked(source / "level.dat")):
        raise ValueError("地图缺少可读取的 level.dat")
    if startup is not None:
        startup.prepare(0, "检查地图、游戏版本和模组清单")
    packs = collect_test_packs(additional if map_project else (source, *additional))
    world_id = "ha_test_" + uuid4().hex[:16]
    studio = studio_test_config(source)
    config = cppconfig_options(world_id, world_options, studio)
    world_info = config["world_info"]
    if not map_project:
        world_info.setdefault("world_type", DEFAULT_WORLD_TYPE)
    seed_text = world_info.get("seed")
    seed = seed_number(seed_text) if seed_text is not None or not map_project else None
    if seed is not None:
        world_info["seed"] = str(seed)
    config.update({
        "room_info": {},
        "player_info": {"urs": "", "user_id": studio.get("player_info", {}).get("user_id", 0),
                        "user_name": player.strip()},
        "skin_info": {"slim": False, "skin": str(executable.parent / "data/skin_packs/vanilla/steve.png")},
    })
    worlds.mkdir(parents=True, exist_ok=True)
    final = worlds / world_id
    with tempfile.TemporaryDirectory(prefix=".ha-test-stage-", dir=worlds) as directory:
        staged = Path(directory) / "world"
        source_pairs = []
        pack_sources = []
        if startup is not None:
            startup.prepare(1, "复制地图存档" if map_project else "生成空白测试世界")
        if map_project:
            def ignore_map(parent, names):
                ignored = ignore_test_entries(parent, names)
                if Path(parent) == source:
                    ignored.update({"AI开发", "studio.json", "work.mcscfg", "launch_config.cppconfig", PYCHARM_ATTACH})
                return ignored

            shutil.copytree(source, staged, ignore=ignore_map)
            if not isinstance(project, ExternalTestMap) or project.temporary is None:
                if (staged / "behavior_packs").is_dir():
                    source_pairs.append((str(source / "behavior_packs"), "behavior_packs"))
                for kind in KINDS:
                    for manifest in (staged / kind).glob("*/manifest.json"):
                        relative = manifest.parent.relative_to(staged)
                        pack_sources.append((str(source / relative), relative.as_posix()))
        else:
            staged.mkdir()
            shutil.copyfile(ASSETS / "level.dat", staged / "level.dat")
            for kind in KINDS:
                write_json(staged / f"world_{kind}.json", [])
        configure_level(staged / "level.dat", generator=world_info.get("world_type"), seed=seed)
        if startup is not None:
            startup.prepare(2, f"共 {len(packs)} 个包")
        additional_sources = add_test_packs(staged, packs, startup)
        if startup is not None:
            startup.prepare(3, "配置本地调试和 PyCharm" if debug else "保存世界和启动参数")
        pack_sources.extend(additional_sources)
        source_pairs.extend((original, relative) for original, relative in additional_sources
                            if relative.startswith("behavior_packs/"))
        if debug:
            install_debug_pack(staged, ASSETS / "debug_bridge", source_pairs, pack_sources)
        (staged / "levelname.txt").write_text(f"[测试] {project.name}", encoding="utf-8")
        write_json(staged / "launch_config.cppconfig", config)
        if attach_enabled:
            mappings = [{"localRoot": Path(original).as_posix(), "remoteRoot": (final / relative).as_posix()}
                        for original, relative in source_pairs]
            attach = {
                "name": "Attach", "type": "python", "request": "attach", "redirectOutput": True,
                "connect": {"host": "127.0.0.1", "port": pycharm_port}, "pathMappings": mappings,
            }
            write_json(staged / PYCHARM_ATTACH, attach)
            if not isinstance(project, ExternalTestMap):
                for ide_project in pycharm_project_roots(source, source_pairs):
                    write_pycharm_run_config(ide_project, attach, source)
        if final.exists():
            raise FileExistsError(final)
        staged.rename(final)
    return executable, final


def start_game(executable, world, name, *, startup=None):
    startup = startup if startup is not None else GameStartup()
    startup.prepare(4, "创建游戏日志和本地调试通道")
    configuration = world / "launch_config.cppconfig"
    args = [str(executable), f"config={configuration}"]
    channel = None
    try:
        if (world / META_NAME).is_file():
            attach = world / PYCHARM_ATTACH
            if attach.is_file():
                port = json.loads(attach.read_text(encoding="utf-8"))["connect"]["port"]
                args.extend(("debug_ip=127.0.0.1", f"debug_port={port}"))
            channel = DebugChannel(world, LOG_ROOT.parent / "debug")
        environment = channel.environment() if channel else None
        if environment is not None:
            environment["HA_LOCAL_TEST_WORLD"] = str(world)
        if getattr(sys, "frozen", False):
            ctypes.windll.kernel32.SetDllDirectoryW(None)
        LOG_ROOT.mkdir(parents=True, exist_ok=True)
        path = LOG_ROOT / f"{world.name}.log"
        with open_game_log(path) as output:
            output.write((f"[INFO] {name} · {world.name}\n").encode("utf-8"))
            startup.prepare(4, "创建 Minecraft.Windows.exe")
            process = subprocess.Popen(args, cwd=executable.parent,
                                       stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW, env=environment)
        startup.spawned()
        return GameLogSession(name, world, path, process, channel, startup=startup)
    except Exception:
        if channel is not None:
            channel.close()
        raise
    finally:
        if getattr(sys, "frozen", False):
            ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)


class GameTestDialog:
    def __init__(self, owner, project, executable, addons, on_started, *, game_versions=()):
        self.owner = owner
        self.project = project
        self.on_started = on_started
        self.detected_executable = executable
        self.game_versions = game_versions
        external = isinstance(project, ExternalTestMap)
        self.preferences_source = project.source if external else project.folder
        preferences = read_test_preferences(self.preferences_source)
        saved_ids = preferences.get("addon_ids")
        saved_ids = {value.casefold() for value in saved_ids if isinstance(value, str)} if isinstance(saved_ids, list) else set()
        available = [addon for addon in addons if addon.folder != project.folder]
        available.sort(key=lambda addon: addon.folder.name.casefold() not in saved_ids)
        self.addons = {str(index): addon for index, addon in enumerate(available)}
        self.extra_ids = {key for key, addon in self.addons.items() if addon.folder.name.casefold() in saved_ids}
        missing_addons = saved_ids - {addon.folder.name.casefold() for addon in available}
        self.results = Queue()
        self.launch_preferences = None
        self.startup = None
        self.started_session = None
        self.busy = False
        self.window = CenteredDialog(owner, "启动游戏测试", animate=True)
        self.window.geometry("1000x630")
        self.window.minsize(880, 600)
        self.window.close_action = self.close
        self.window.bind("<Escape>", lambda _: self.close())
        preferred_executable = preferences.get("executable")
        if isinstance(preferred_executable, str) and preferred_executable and Path(preferred_executable).is_file():
            executable = preferred_executable
        data_root = preferences.get("data_root")
        player = preferences.get("player")
        debug = preferences.get("debug")
        port = preferences.get("pycharm_port")
        self.executable = tk.StringVar(value=str(executable) if executable else "")
        self.data_root = tk.StringVar(value=data_root if isinstance(data_root, str) and data_root else str(default_game_data_dir()))
        self.player = tk.StringVar(value=player if isinstance(player, str) else "开发测试")
        self.debug = tk.BooleanVar(value=debug if type(debug) is bool else not external)
        self.pycharm_port = tk.StringVar(value=port if isinstance(port, str) else str(PYCHARM_PORT))
        status = "每次启动会建立独立测试存档"
        if external:
            status += " · 使用外部地图"
        if missing_addons:
            status += f" · 有 {len(missing_addons)} 个上次选择的附加包未找到"
        self.status = tk.StringVar(value=status)
        panel = ttk.Frame(self.window, padding=18)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text=project.name, font=("Microsoft YaHei UI", 15, "bold")).pack(anchor="w", pady=(0, 10))
        footer = ttk.Frame(panel)
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        startup_area = ttk.Frame(footer)
        startup_area.pack(side="left", fill="x", expand=True, padx=(0, 14))
        ttk.Label(startup_area, textvariable=self.status, wraplength=620).pack(anchor="w")
        self.startup_bar = progress(startup_area, maximum=len(PREPARATION))
        self.dismiss_button = ttk.Button(footer, text="关闭", command=self.close)
        self.launch_button = ttk.Button(footer, text="启动测试", command=self.start)
        self.launch_button.pack(side="right")
        self.dismiss_button.pack(side="right", padx=(0, 8))
        settings = ttk.Frame(panel)
        settings.pack(side="left", fill="x", anchor="n")
        self.build_addon_picker(panel)
        self.build_game_picker(settings)
        self.path_row(settings, "游戏数据目录", self.data_root, self.choose_data)
        self.path_row(settings, "本地测试昵称", self.player)
        debug_row = ttk.Frame(settings)
        debug_row.pack(anchor="w", pady=7)
        ttk.Checkbutton(debug_row, text="启用本地调试", variable=self.debug,
                        command=self.update_debug_options).pack(side="left")
        ttk.Label(debug_row, text="PyCharm 端口").pack(side="left", padx=(8, 4))
        self.port_entry = ttk.Entry(debug_row, textvariable=self.pycharm_port, width=7)
        self.port_entry.pack(side="left")
        self.update_debug_options()
        self.build_world_options(settings)
        self.restore_world_options(preferences.get("world_options"))
        self.window.show()

    def update_debug_options(self):
        self.port_entry.state(["!disabled"] if self.debug.get() else ["disabled"])

    def build_world_options(self, parent):
        panel = ttk.LabelFrame(parent, text="世界设置", padding=(10, 6))
        panel.pack(fill="x", pady=(5, 0))
        for column in (1, 3):
            panel.columnconfigure(column, weight=1)
        inherited = "沿用存档"
        toggle_choices = {inherited: None, "开启": True, "关闭": False}
        launch_settings = [
            (key, label, choices if key == "world_type" and self.project.kind != "地图"
             else {inherited: None, **choices})
            for key, (label, choices) in WORLD_CHOICES.items()
        ]
        launch_settings.append(("seed", "世界种子", None))
        launch_settings.extend((key, label, toggle_choices) for key, label in WORLD_FLAGS.items())
        launch_settings.extend((key, label, toggle_choices) for key, label in RULE_FLAGS.items())
        launch_settings.append(("render_engine", "渲染引擎",
                                {"客户端默认": None, "沿用 MC Studio": "studio"}))
        self.world_inputs = {}
        for index, (key, label, choices) in enumerate(launch_settings):
            row, slot = divmod(index, 2)
            default = next(iter(choices)) if choices else ""
            variable = tk.StringVar(value=default)
            self.world_inputs[key] = (variable, choices, default)
            ttk.Label(panel, text=label).grid(row=row, column=slot * 2, sticky="w", padx=(8 * slot, 5), pady=2)
            if choices:
                control = dropdown(panel, textvariable=variable, values=tuple(choices), width=15)
            else:
                control = text_input(panel, textvariable=variable, width=17)
            control.grid(row=row, column=slot * 2 + 1, sticky="ew", pady=2)
        ttk.Button(panel, text="恢复默认", command=self.reset_world_options).grid(
            row=(len(launch_settings) + 1) // 2, column=0, columnspan=4, sticky="e", pady=(4, 0))

    def reset_world_options(self):
        for variable, _, default in self.world_inputs.values():
            variable.set(default)

    def restore_world_options(self, values):
        if not isinstance(values, dict):
            return
        rules = values.get("cheat_info")
        for key, (variable, choices, default) in self.world_inputs.items():
            saved = rules.get(key) if key in RULE_FLAGS and isinstance(rules, dict) else values.get(key)
            if choices:
                selected = next((label for label, option in choices.items()
                                 if type(saved) is type(option) and saved == option), default)
                variable.set(selected)
            elif isinstance(saved, str):
                variable.set(saved)

    def selected_world_options(self):
        world, rules = {}, {}
        for key, (variable, choices, _) in self.world_inputs.items():
            selected = variable.get()
            value = choices[selected] if choices else selected.strip() or None
            if value is not None:
                (rules if key in RULE_FLAGS else world)[key] = value
        if rules:
            world["cheat_info"] = rules
        return world

    def build_addon_picker(self, panel):
        box = ttk.Frame(panel, padding=(16, 0, 0, 0))
        box.pack(side="left", fill="both", expand=True)
        self.addon_count = tk.StringVar(value=f"同时加载的附加包 · 已选 {len(self.extra_ids)} 个")
        ttk.Label(box, textvariable=self.addon_count).pack(anchor="w")
        self.addon_query = tk.StringVar()
        text_input(box, search=True, textvariable=self.addon_query).pack(fill="x", pady=(6, 8))
        ttk.Label(box, text="按名称或 ID 搜索，点击一行或按空格勾选").pack(anchor="w", pady=(0, 7))
        if self.project.kind == "地图":
            ttk.Label(box, text="地图已配置的模组会一并加载，世界类型和种子只影响新生成区块。",
                      wraplength=290).pack(anchor="w", pady=(0, 7))
        scroll = ttk.Scrollbar(box)
        scroll.pack(side="right", fill="y", padx=(4, 0))
        self.addon_table = CheckList(box, "附加包", lambda key: key in self.extra_ids, self.toggle_addon,
                                     height=1, yscrollcommand=scroll.set)
        self.addon_table.pack(fill="both", expand=True)
        scroll.configure(command=self.addon_table.yview)
        self.addon_query.trace_add("write", self.filter_addons)
        self.filter_addons()

    def filter_addons(self, *_):
        query = self.addon_query.get().strip().casefold()
        self.addon_table.replace((key, addon.name) for key, addon in self.addons.items()
                                 if query in addon.name.casefold() or query in addon.folder.name.casefold())

    def toggle_addon(self, key):
        if self.busy:
            return
        if key in self.extra_ids:
            self.extra_ids.remove(key)
        else:
            self.extra_ids.add(key)
        self.addon_count.set(f"同时加载的附加包 · 已选 {len(self.extra_ids)} 个")

    def path_row(self, panel, name, variable, choose=None):
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text=name, width=14).pack(side="left")
        if choose:
            ttk.Button(row, text="浏览…", command=choose).pack(side="right", padx=(8, 0))
        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)

    def build_game_picker(self, panel):
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="游戏版本", width=14).pack(side="left")
        ttk.Button(row, text="浏览…", command=self.choose_game).pack(side="right", padx=(8, 0))
        self.game_choice = tk.StringVar(value="")
        self.game_picker = dropdown(row, textvariable=self.game_choice)
        self.game_picker.pack(side="left", fill="x", expand=True)
        self.game_picker.bind("<<ComboboxSelected>>", self.select_game_version)
        self.update_game_picker()

    def update_game_picker(self):
        self.game_choices = {path.parent.name: path for path in self.game_versions}
        value = self.executable.get()
        if value:
            chosen = Path(value)
            label = next((name for name, path in self.game_choices.items() if path == chosen), None)
            if label is None:
                label = f"自选 · {chosen.parent.name} / {chosen.name}"
                self.game_choices[label] = chosen
        else:
            label = "未检测到游戏程序"
        self.game_picker.configure(values=(*self.game_choices, "选择本地 EXE…"))
        self.game_choice.set(label)

    def select_game_version(self, _event):
        selected = self.game_choices.get(self.game_choice.get())
        if selected is None:
            self.choose_game()
        else:
            self.executable.set(str(selected))

    def choose_game(self):
        current = self.executable.get()
        options = {"initialdir": str(Path(current).parent)} if current else {}
        path = filedialog.askopenfilename(parent=self.window, title="选择网易基岩版游戏程序",
                                          filetypes=[("网易基岩版", EXE_NAME), ("程序", "*.exe")], **options)
        if path:
            self.executable.set(path)
        self.update_game_picker()

    def choose_data(self):
        path = filedialog.askdirectory(parent=self.window, title="选择 MinecraftPE_Netease 游戏数据目录")
        if path:
            self.data_root.set(path)

    def start(self):
        if self.busy:
            return
        executable, root = (value.get().strip().strip('"') for value in (self.executable, self.data_root))
        if not executable or not root:
            messagebox.showerror("启动游戏测试", "请选择游戏程序和游戏数据目录", parent=self.window)
            return
        debug = self.debug.get()
        pycharm_port = PYCHARM_PORT
        if debug:
            try:
                pycharm_port = int(self.pycharm_port.get())
            except ValueError:
                messagebox.showerror("启动游戏测试", "请输入有效的 PyCharm 端口", parent=self.window)
                return
        self.busy = True
        self.launch_button.state(["disabled"])
        self.addon_table.state(["disabled"])
        self.startup = GameStartup()
        self.started_session = None
        self.dismiss_button.state(["disabled"])
        self.startup_bar.configure(mode="determinate", value=1)
        self.startup_bar.pack(fill="x", pady=(5, 0))
        self.show_progress()
        executable = Path(executable)
        player = self.player.get()
        selected = [addon.folder for key, addon in self.addons.items() if key in self.extra_ids]
        world_options = self.selected_world_options()
        self.launch_preferences = {
            "addon_ids": [folder.name for folder in selected],
            "executable": str(executable.absolute()) if executable != self.detected_executable else "",
            "data_root": str(Path(root).absolute()),
            "player": player.strip(),
            "debug": debug,
            "pycharm_port": self.pycharm_port.get(),
            "world_options": world_options,
        }
        threading.Thread(target=self.run, args=(executable, Path(root), player, selected,
                                                 debug, pycharm_port, world_options)).start()
        self.window.after(100, self.finish)

    def run(self, executable, data_root, player, selected, debug, pycharm_port, world_options):
        world = None
        try:
            executable, world = prepare_game_test(self.project, executable, data_root, player, selected, debug,
                                                  pycharm_port=pycharm_port, world_options=world_options,
                                                  startup=self.startup)
            session = start_game(executable, world, self.project.name, startup=self.startup)
        except (OSError, ValueError, KeyError, TypeError) as error:
            detail = str(error) + (f"\n测试存档保存在 {world}" if world else "")
            self.results.put((None, detail))
        else:
            self.results.put((session, None))

    def show_progress(self):
        stage = self.startup.summary()
        if self.startup.process_started is None:
            number = self.startup.index + 1
            self.startup_bar.configure(value=number)
            stage = f"{number}/{len(PREPARATION)} · {stage}"
        self.status.set(stage)

    def finish(self):
        try:
            result, error = self.results.get_nowait()
        except Empty:
            self.show_progress()
            self.window.after(100, self.finish)
            return
        if error:
            self.busy = False
            self.launch_button.state(["!disabled"])
            self.addon_table.state(["!disabled"])
            self.dismiss_button.state(["!disabled"])
            self.startup_bar.pack_forget()
            self.status.set("测试启动失败")
            messagebox.showerror("启动游戏测试", error, parent=self.window)
            return
        self.started_session = result
        self.dismiss_button.configure(text="查看日志")
        self.dismiss_button.state(["!disabled"])
        self.startup_bar.configure(mode="indeterminate")
        self.startup_bar.start(30)
        try:
            save_test_preferences(self.preferences_source, self.launch_preferences)
        except OSError as save_error:
            messagebox.showwarning("测试配置", f"游戏已启动，保存本次设置失败：{save_error}", parent=self.window)
        self.poll_startup()

    def poll_startup(self):
        session = self.started_session
        if session is None:
            return
        self.startup.poll(session.path, session.process.poll())
        self.show_progress()
        if self.startup.finished is not None or monotonic() - self.startup.process_started >= 12:
            self.open_session_logs()
        else:
            self.window.after(150, self.poll_startup)

    def open_session_logs(self):
        session, self.started_session = self.started_session, None
        self.startup_bar.stop()

        def notify_started():
            self.busy = False
            if isinstance(self.project, ExternalTestMap):
                self.project.close()
            self.on_started(session)

        self.window.dismiss(notify_started)

    def close(self):
        if self.started_session is not None:
            self.open_session_logs()
        elif not self.busy:
            self.window.dismiss(self.project.close if isinstance(self.project, ExternalTestMap) else None)
