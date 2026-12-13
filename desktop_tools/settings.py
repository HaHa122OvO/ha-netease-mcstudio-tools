"菜单共享的 JSON 设置。"
import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def read_settings(path):
    "读取所有菜单设置。"
    try:
        settings = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(settings, dict):
        raise ValueError("菜单设置必须是 JSON 对象")
    return settings


def write_setting(path, key, value):
    "保留其他设置并原子更新指定设置。"
    settings = read_settings(path)
    settings[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".settings-", suffix=".tmp",
                                mode="w", encoding="utf-8", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(settings, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
