"网易模组打包所需的行为包和资源包目录。"
from pathlib import Path

from work_library.map_pack_import import linked, project_pack_roots


def required_pack_directories(folder, side):
    if side == "behavior_packs":
        return (folder / "entities",)
    candidates = (folder / "textures", folder / "shader")
    existing = tuple(path for path in candidates if path.is_dir() and not linked(path))
    return existing or candidates[:1]


def validate_pack_directory(path):
    if linked(path) or (path.exists() and not path.is_dir()):
        raise ValueError(f"模组必需目录被文件或链接占用：{path}")


def complete_pack_directories(folder, *, preview=False):
    folder = Path(folder)
    if linked(folder):
        raise ValueError("请选择实际作品目录")
    root = folder.resolve(strict=True)
    missing, created, errors = [], [], {}
    for pack, side in project_pack_roots(root):
        for path in required_pack_directories(pack, side):
            name = path.relative_to(root).as_posix()
            try:
                validate_pack_directory(path)
                if path.is_dir():
                    continue
                missing.append(name)
                if not preview:
                    if linked(pack) or not pack.resolve(strict=True).is_relative_to(root):
                        raise ValueError("模组包目录已移到作品之外")
                    try:
                        path.mkdir()
                    except FileExistsError:
                        validate_pack_directory(path)
                    else:
                        created.append(name)
            except (OSError, ValueError) as error:
                errors[name] = str(error)
    return {"missing": missing, "created": created, "errors": errors}
