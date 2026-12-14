"补齐网易行为包的 Python 包入口。"
import os
from pathlib import Path
import re

from work_library.map_pack_import import linked, project_pack_roots

PACKAGE_NAME = re.compile(r"[A-Za-z_]\w*", re.ASCII)
INITIALIZER = b"# -*- coding: utf-8 -*-\n"


def complete_python_packages(folder, *, preview=False):
    if not isinstance(preview, bool):
        raise ValueError("preview 应为布尔值")
    folder = Path(folder)
    if linked(folder):
        raise ValueError("请选择实际作品目录")
    root = folder.resolve(strict=True)
    missing, errors = set(), {}

    def on_scan_error(error):
        path = Path(error.filename).relative_to(root)
        errors[path.as_posix()] = error.strerror or str(error)

    for pack, side in project_pack_roots(root):
        if side != "behavior_packs":
            continue
        for folder, children, files in os.walk(pack, onerror=on_scan_error):
            parent = Path(folder)
            children[:] = [name for name in children if PACKAGE_NAME.fullmatch(name)
                           and name.casefold() not in ("__pycache__", "node_modules") and not linked(parent / name)]
            if parent == pack or not any(
                    PACKAGE_NAME.fullmatch(Path(name).stem) and Path(name).suffix.casefold() == ".py"
                    and not linked(parent / name) for name in files):
                continue
            for directory in (parent, *parent.parents):
                if directory == pack:
                    break
                path = directory / "__init__.py"
                if path.is_file() or linked(path):
                    continue
                name = path.relative_to(root).as_posix()
                if path.exists():
                    errors[name] = "该路径已有目录，无法创建文件"
                else:
                    missing.add(name)

    missing = sorted(missing)
    created = []
    if not preview:
        for name in missing:
            path = root / name
            try:
                if not path.parent.resolve(strict=True).is_relative_to(root):
                    raise ValueError("软件包目录已移到作品之外")
                with path.open("xb") as stream:
                    stream.write(INITIALIZER)
            except FileExistsError:
                continue
            except (OSError, ValueError) as error:
                errors[name] = str(error)
            else:
                created.append(name)
    return {"missing": missing, "created": created, "errors": errors}
