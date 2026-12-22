"使用独立的 Python 2.7 进程静态检查模组脚本。"
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


ARCHIVE_SUFFIXES = frozenset((".zip", ".mcaddon", ".mcpack", ".mcworld"))
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
MCP_NAME = "check_python_pylint"
MCP_TOOL = {
    "name": MCP_NAME,
    "description": "用 Python 2.7 Pylint 静态检查单个 .py、本地文件夹或 ZIP 格式压缩包。默认使用发布前检查，可选完整错误检查。",
    "inputSchema": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "本机绝对路径"},
            "timeout": {"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT, "default": DEFAULT_TIMEOUT},
            "strict": {"type": "boolean", "default": False, "description": "保留 Pylint 的完整错误诊断"},
        },
        "required": ["path"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True},
}

# 显式提供检查清单，包内脚本只参与 AST 推断，项目目录不会进入解释器的导入路径。
_WORKER = r"""
from __future__ import print_function

import json
import os
import sys

sys.path[:] = [path for path in sys.path if path]
request = json.load(sys.stdin)
dependency_dirs = request['dependency_dirs'] + [os.path.join(sys.prefix, 'Lib', 'site-packages')]
sys.path[:0] = [path for path in dependency_dirs if os.path.isdir(path)]
try:
    import pylint
    if pylint.__version__ != '1.9.5':
        raise ImportError(pylint.__version__)
    from astroid import MANAGER
    from astroid import modutils
    from astroid.interpreter._import.spec import ModuleSpec, ModuleType
    from pylint.checkers.utils import safe_infer
    from pylint.interfaces import UNDEFINED
    from pylint.lint import PyLinter
    from pylint.reporters import BaseReporter
except ImportError:
    sys.exit(32)

file_info_from_modpath = modutils.file_info_from_modpath
current_root = None
selected = set(path for files in request['groups'].values() for path, name in files)

def resolve_module(modpath, path=None, context_file=None):
    if path is None and current_root and all(part.replace('_', 'a').isalnum() for part in modpath):
        base = os.path.join(current_root, *modpath)
        for candidate in (os.path.join(base, '__init__.py'), base + '.py'):
            if candidate in selected:
                return ModuleSpec(name=modpath[-1], location=candidate, module_type=ModuleType.PY_SOURCE)
    # 旧版 imp 不能把 Unicode 模块名直接当作 Windows 文件系统路径。
    try:
        modpath = [part.encode('ascii') if isinstance(part, unicode) else part for part in modpath]
    except UnicodeEncodeError:
        raise ImportError('.'.join(modpath))
    return file_info_from_modpath(modpath, path)

modutils.file_info_from_modpath = resolve_module

class Reporter(BaseReporter):
    def __init__(self):
        BaseReporter.__init__(self)
        self.messages = []

    def handle_message(self, message):
        self.messages.append({
            'message': message.msg, 'obj': message.obj, 'column': message.column,
            'path': message.abspath, 'line': message.line, 'message-id': message.msg_id,
            'type': message.category, 'symbol': message.symbol, 'module': message.module,
        })

class FileLinter(PyLinter):
    def expand_files(self, files):
        # 避免默认包展开重复检查清单中已有的子模块。
        return [dict(path=path, name=name, isarg=True, basename=name) for path, name in files]

    def add_message(self, msg_descr, line=None, node=None, args=None, confidence=UNDEFINED):
        if not request['strict'] and msg_descr in ('assignment-from-no-return', 'assignment-from-none'):
            # SDK 的 Python 声明常用 pass 占位，实际返回值由游戏提供。
            function = safe_infer(node.value.func)
            if function is not None:
                module = function.root()
                if module.name.startswith(('mod.', 'Preset.')) and module.file not in selected:
                    return
        return PyLinter.add_message(self, msg_descr, line, node, args, confidence)

reporter = Reporter()
base_cache = MANAGER.astroid_cache.copy()
for current_root, files in sorted(request['groups'].items()):
    # 不同行为包可能有同名模块，当前包使用独立的 AST 缓存。
    MANAGER.astroid_cache.clear()
    MANAGER.astroid_cache.update(base_cache)
    MANAGER._mod_file_cache.clear()
    linter = FileLinter(reporter=reporter)
    linter.load_default_plugins()
    linter.error_mode()
    if not request['strict']:
        # 动态成员和回调重名留给完整检查，发布前优先报告确定性更高的问题。
        linter.disable('no-member')
        linter.disable('function-redefined')
    linter.check(files)
print(json.dumps(reporter.messages))
"""


def _linked(path):
    return path.is_symlink() or path.is_junction()


def _walk_error(error):
    raise error


def _stage_sources(source, folder):
    folder.mkdir()
    if source.is_dir():
        paths = {}
        for directory, subdirs, names in os.walk(source, onerror=_walk_error):
            parent = Path(directory)
            subdirs[:] = sorted(name for name in subdirs if name not in (".git", "__pycache__")
                                and not _linked(parent / name))
            for name in sorted(names):
                path = parent / name
                if path.suffix.lower() == ".py" and not _linked(path) and path.is_file():
                    target = folder / source.name / path.relative_to(source)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, target)
                    paths[target] = str(path)
        return paths
    if source.suffix.lower() == ".py":
        target = folder / source.name
        shutil.copyfile(source, target)
        return {target: str(source)}
    if source.suffix.lower() not in ARCHIVE_SUFFIXES:
        raise ValueError("请选择 .py 文件、文件夹或 ZIP 格式压缩包")

    paths = {}
    with ZipFile(source) as archive:
        for member in archive.infolist():
            relative = PurePosixPath(member.filename.replace("\\", "/"))
            if member.is_dir() or relative.suffix.lower() != ".py":
                continue
            if (relative.is_absolute() or any(part == ".." or ":" in part or os.path.isreserved(part)
                                              for part in relative.parts)
                    or stat.S_ISLNK(member.external_attr >> 16)):
                raise ValueError(f"压缩包包含不安全的脚本路径：{member.filename}")
            if any(part in (".git", "__pycache__", "__MACOSX") for part in relative.parts):
                continue
            target = folder.joinpath(*relative.parts)
            if target in paths:
                raise ValueError(f"压缩包包含重复的脚本路径：{member.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as content, target.open("xb") as output:
                shutil.copyfileobj(content, output)
            paths[target] = f"{source}!/{relative.as_posix()}"
    return paths


def _module_groups(paths, folder, source):
    packages = {path.parent for path in paths if path.name == "__init__.py"}
    groups = {}
    for path in sorted(paths):
        parent = path.parent
        parts = [] if path.name == "__init__.py" else [path.stem]
        if source.is_file() and source.suffix.lower() == ".py":
            original_parent = source.parent
            while (original_parent / "__init__.py").is_file():
                parts.append(original_parent.name)
                original_parent = original_parent.parent
        while parent != folder and parent in packages:
            parts.append(parent.name)
            parent = parent.parent
        groups.setdefault(str(parent), []).append((str(path), ".".join(reversed(parts)) or "__init__"))
    return groups


def _dependency_dirs():
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    override = os.environ.get("HA_MENU_PYLINT27_DIR")
    return [str(Path(path).resolve()) for path in (override, local / "HaDeveloperMenu" / "pylint27") if path]


def _run_linter(groups, folder, timeout, strict):
    launcher = shutil.which("py.exe")
    if not launcher:
        raise ValueError("找不到 Windows Python 启动器 py.exe，请安装 Python 2.7")
    options = {"cwd": folder.parent, "capture_output": True,
               "creationflags": subprocess.CREATE_NO_WINDOW}
    # 直接启动解释器，让超时能结束实际执行检查的进程。
    discovery = subprocess.run([launcher, "-2.7", "-E", "-S", "-c",
                                "import sys; print sys.executable.decode('mbcs').encode('utf-8')"],
                               timeout=10, **options)
    if discovery.returncode or not discovery.stdout.strip():
        raise ValueError("找不到 Python 2.7，请确认 py -2.7 可以启动")
    interpreter = discovery.stdout.decode("utf-8").strip()
    request = {"groups": groups, "dependency_dirs": _dependency_dirs(), "strict": strict}
    result = subprocess.run([interpreter, "-E", "-S", "-B", "-c", _WORKER],
                            input=json.dumps(request).encode("ascii"), timeout=timeout, **options)
    if result.returncode == 32:
        raise ValueError("缺少 Pylint 1.9.5 或依赖，请按 PYLINT_TOOLS.md 安装 Python 2.7 检查环境")
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise ValueError("Pylint 检查失败" + (f"：{detail[-1]}" if detail else ""))
    return json.loads(result.stdout)


def check_python(path, timeout=DEFAULT_TIMEOUT, *, strict=False):
    """返回网易式错误报告，路径对应原文件或压缩包成员。"""
    if type(timeout) is not int or not 1 <= timeout <= MAX_TIMEOUT:
        raise ValueError(f"timeout 应为 1 到 {MAX_TIMEOUT} 秒")
    if type(strict) is not bool:
        raise ValueError("strict 应为布尔值")
    try:
        source = Path(path).resolve(strict=True)
        if not (source.is_file() or source.is_dir()):
            raise ValueError("请选择本机文件或文件夹")
        with TemporaryDirectory(prefix="ha-pylint-") as directory:
            folder = Path(directory) / "source"
            paths = _stage_sources(source, folder)
            if not paths:
                raise ValueError("没有找到可检查的 .py 文件")
            messages = _run_linter(_module_groups(paths, folder, source), folder, timeout, strict)
            for message in messages:
                message["path"] = paths.get(Path(message["path"]), str(source))
            return [{"code_check": messages}]
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"Pylint 检查超时（{error.timeout} 秒）") from error
    except BadZipFile as error:
        raise ValueError("无法读取 ZIP 格式压缩包") from error
    except (OSError, RuntimeError, NotImplementedError) as error:
        raise ValueError(f"无法检查 Python 脚本：{error}") from error
