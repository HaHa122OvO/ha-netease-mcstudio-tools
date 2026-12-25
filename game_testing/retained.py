"""管理菜单明确保留的本地游戏测试存档。"""
from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import pywintypes
import win32api
import win32event

from game_testing.log import LOG_ROOT
from work_library.map_pack_import import linked

MARKER = ".ha-retained-test.json"
REGISTRY = LOG_ROOT.parent / "retained_test_worlds"


@dataclass(frozen=True)
class RetainedTest:
    folder: Path
    name: str
    executable: Path
    updated: float
    pid: int | None = None

    @property
    def world_id(self):
        return self.folder.name


def write_record(target, data):
    """单独替换记录，避免读取时遇到写了一半的 JSON。"""
    with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as file:
        pending = Path(file.name)
    try:
        pending.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)


def retain_world(folder, name, executable):
    if linked(REGISTRY):
        raise ValueError("测试存档登记目录不能是链接")
    REGISTRY.mkdir(parents=True, exist_ok=True)
    data = {"world_id": folder.name, "folder": str(folder), "name": name, "executable": str(executable)}
    write_record(folder / MARKER, data)
    write_record(REGISTRY / (folder.name + ".json"), {"folder": str(folder)})


def read_retained(folder):
    from game_testing.launcher import EXE_NAME, TEST_STORAGE, is_menu_test_world

    if folder.parent.name != TEST_STORAGE or linked(folder.parent) or not is_menu_test_world(folder):
        return None
    path = folder / MARKER
    if linked(path):
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw["world_id"] != folder.name or Path(raw["folder"]) != folder:
            return None
        binary = Path(raw["executable"])
        name = raw["name"]
        if binary.name.casefold() != EXE_NAME.casefold() or not binary.is_absolute() or not isinstance(name, str):
            return None
        level = folder / "level.dat"
        if not level.is_file() or linked(level):
            return None
        return RetainedTest(folder, name, binary, max(level.stat().st_mtime, path.stat().st_mtime), raw.get("pid"))
    except (OSError, ValueError, TypeError, KeyError):
        return None


def retained_tests():
    if linked(REGISTRY) or not REGISTRY.is_dir():
        return ()
    records = []
    for file in REGISTRY.glob("ha_test_*.json"):
        if linked(file):
            continue
        try:
            raw = json.loads(file.read_text(encoding="utf-8"))
            folder = Path(raw["folder"])
            if folder.is_absolute() and file.stem == folder.name and (record := read_retained(folder)):
                records.append(record)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return tuple(sorted(records, key=lambda record: (-record.updated, record.world_id)))


def mark_running(folder, pid):
    target = folder / MARKER
    if linked(target):
        raise ValueError("测试存档登记文件不能是链接")
    data = json.loads(target.read_text(encoding="utf-8"))
    data["pid"] = pid
    write_record(target, data)


def save_is_running(record):
    if type(record.pid) is not int or record.pid <= 0:
        return False
    try:
        handle = win32api.OpenProcess(0x00100000, False, record.pid)
    except pywintypes.error as error:
        return error.winerror != 87
    try:
        return win32event.WaitForSingleObject(handle, 0) == win32event.WAIT_TIMEOUT
    finally:
        handle.Close()


def current_record(record):
    actual = read_retained(record.folder)
    if actual is None:
        raise ValueError("找不到这个已保留的测试存档")
    if save_is_running(actual):
        raise ValueError("此测试存档正在游戏中，请先退出该测试")
    return actual


def _forget_retained_world(folder):
    """仅注销仍指向此次删除目标的登记文件。"""
    entry = REGISTRY / (folder.name + ".json")
    if linked(REGISTRY) or linked(entry):
        return
    try:
        raw = json.loads(entry.read_text(encoding="utf-8"))
        if Path(raw["folder"]) == folder:
            entry.unlink(missing_ok=True)
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        pass


def _delete_test_copy(worlds, folder):
    from game_testing.launcher import TEST_STORAGE, is_menu_test_world, move_test_world_to_cleanup, remove_test_world

    if not is_menu_test_world(folder):
        raise ValueError("无法确认这是菜单创建的测试存档")
    pending = worlds.with_name(TEST_STORAGE) / ".cleanup"
    if folder.parent != pending:
        move_test_world_to_cleanup(worlds, folder)
    removed = pending / folder.name
    remove_test_world(removed)
    if folder.parent != worlds:
        _forget_retained_world(pending.parent / folder.name)


def delete_retained_test(record):
    """删除指定保留存档，并在同一目录锁内复核存档身份。"""
    from game_testing.launcher import game_process_running, test_world_lock

    worlds = record.folder.parent.with_name("minecraftWorlds")
    with test_world_lock(worlds), test_world_lock(record.folder.parent / ".cleanup"):
        actual = current_record(record)
        if game_process_running():
            raise ValueError("请退出正在运行的网易游戏后再删除测试存档")
        _delete_test_copy(worlds, actual.folder)


def _test_data_directories():
    from game_testing.launcher import TEST_PREFERENCES, default_game_data_dir

    yield default_game_data_dir()
    for record in retained_tests():
        yield record.folder.parent.parent
    if not linked(TEST_PREFERENCES) and TEST_PREFERENCES.is_dir():
        for file in TEST_PREFERENCES.glob("*.json"):
            if linked(file):
                continue
            try:
                raw = json.loads(file.read_text(encoding="utf-8"))
                root = Path(raw["data_root"])
                if root.is_absolute():
                    yield root
            except (OSError, ValueError, KeyError, TypeError):
                continue


def clear_test_worlds():
    """清理默认及已知测试目录下经验证的临时和保留存档。"""
    from game_testing.launcher import TEST_STORAGE, game_process_running, is_menu_test_world, test_world_lock

    removed, errors = 0, {}
    roots = dict.fromkeys(root.resolve() for root in _test_data_directories())
    if game_process_running():
        raise ValueError("请退出正在运行的网易游戏后再清理测试存档")
    for root in roots:
        worlds, storage = root / "minecraftWorlds", root / TEST_STORAGE
        pending = storage / ".cleanup"
        with test_world_lock(worlds), test_world_lock(pending):
            if any(linked(path) for path in (worlds, storage, pending)):
                errors[root] = "测试目录指向其他位置"
                continue
            if game_process_running():
                errors[root] = "网易游戏已启动，已停止清理"
                break
            for directory in (pending, storage, worlds):
                try:
                    candidates = tuple(directory.iterdir()) if directory.is_dir() else ()
                except OSError as error:
                    errors[directory] = str(error)
                    continue
                for folder in candidates:
                    if not is_menu_test_world(folder):
                        continue
                    try:
                        _delete_test_copy(worlds, folder)
                    except (OSError, ValueError) as error:
                        errors[folder] = str(error)
                    else:
                        removed += 1
    return removed, errors


def resume_test(record, download=None):
    from game_testing.launcher import create_test_world_entry, expected_test_target, find_game_exe, start_game, test_world_lock

    worlds = record.folder.parent.with_name("minecraftWorlds")
    with test_world_lock(worlds):
        current = current_record(record)
        executable = current.executable if current.executable.is_file() else find_game_exe(download)
        if executable is None:
            raise ValueError("找不到启动此存档的游戏版本")
        entry = worlds / current.world_id
        if entry.exists() or linked(entry):
            expected_test_target(entry)
        else:
            worlds.mkdir(parents=True, exist_ok=True)
            create_test_world_entry(entry, current.folder)
        return start_game(executable, entry, current.name, cleanup=False)


def convert_test(cpp, record, name):
    from game_testing.launcher import test_world_lock
    from work_library.project_import import import_project

    with test_world_lock(record.folder.parent.with_name("minecraftWorlds")):
        saved = current_record(record)
        return import_project(cpp, saved.folder, "map", name, retained_test=True)
