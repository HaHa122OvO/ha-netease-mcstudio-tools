"""为命令行与 MCP 提供相同的输入、输出和写入行为。"""

from math import isfinite
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
from typing import Any

from structure_preview.concurrency import exclusive_structure_change

from .bbmodel_to_netease_block import convert_bbmodel


def output_lock(target):
    return exclusive_structure_change(target, "blockbench", busy_message="此模型输出正在写入，请稍后重试")


def render_model_png(
    source: str,
    output: str,
    textures: list[str] | None = None,
    *,
    identifier: str | None = None,
    yaw: float = 28,
    pitch: float = 14,
    size: int = 512,
    padding: float = 0.06,
    aa: int = 2,
    shade: bool = True,
    hidden: list[str] | None = None,
    trim: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """将 BBModel、Bedrock 几何 JSON 或网易方块模型渲染为透明 PNG。

    source 为模型路径，output 为 PNG 输出路径。几何 JSON 需提供 textures，
    BBModel 可以读取内嵌贴图。角度用度数，hidden 填隐藏的骨骼名称。
    """
    target = Path(output).resolve()
    if target.suffix.lower() != ".png":
        raise ValueError("输出文件需要 .png 后缀")
    if target == Path(source).resolve() or any(Path(path).resolve() == target for path in textures or []):
        raise ValueError("输出路径不能与模型或贴图相同")
    if not all(isfinite(angle) for angle in (yaw, pitch)):
        raise ValueError("yaw 和 pitch 必须为有限数值")
    from .model_renderer import render_entity

    with output_lock(target):
        if target.exists() and not overwrite:
            raise FileExistsError(f"PNG 已存在：{target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".bb-render-", dir=target.parent) as directory:
            staged = Path(directory) / "render.png"
            result = render_entity(source, textures, staged, identifier=identifier, yaw=yaw, pitch=pitch,
                                   size=size, padding=padding, aa=aa, shade=shade, hidden=hidden or (), trim=trim)
            staged.replace(target)
    result["path"] = str(target)
    return result


def replace_outputs(pairs, backup_dir):
    """先备份所有旧文件，再用同卷替换写入结果。"""
    backups = {}
    for index, (_, target) in enumerate(pairs):
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            backup = backup_dir / str(index)
            copy2(target, backup)
            backups[target] = backup
    written = []
    try:
        for source, target in pairs:
            source.replace(target)
            written.append(target)
    except BaseException:
        for target in reversed(written):
            if target in backups:
                backups[target].replace(target)
            else:
                target.unlink(missing_ok=True)
        raise


def convert_netease_block(
    source: str,
    output_dir: str,
    identifier: str,
    textures: list[str] | None = None,
    *,
    offset: tuple[float, float, float] | None = None,
    use_ao: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """将静态 BBModel 方块导出为网易模型、贴图和资源包索引。

    identifier 使用 namespace:name。textures 可按模型顺序覆盖贴图。
    offset 为导出前的 XYZ 平移，省略时沿用原脚本的原点规则。
    """
    if offset is not None and not all(isfinite(value) for value in offset):
        raise ValueError("offset 必须为三个有限数值")
    target = Path(output_dir).resolve()
    with output_lock(target):
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".bb-convert-", dir=target.parent) as directory:
            stage = Path(directory) / "output"
            backups = Path(directory) / "previous"
            backups.mkdir()
            for name in ("blocks.json", "textures/terrain_texture.json"):
                current = target / name
                if current.exists():
                    staged = stage / name
                    staged.parent.mkdir(parents=True, exist_ok=True)
                    copy2(current, staged)
            result = convert_bbmodel(source, stage, identifier, textures=textures, offset=offset,
                                     use_ao=use_ao, overwrite=overwrite)
            assets = [result["model"], *result["textures"]]
            indexes = [result["terrain"], result["blocks"]]
            pairs = []
            destinations = {}
            inputs = {Path(source).resolve(), *(Path(path).resolve() for path in textures or [])}
            for filename in [*assets, *indexes]:
                staged = Path(filename)
                destination = target / staged.relative_to(stage)
                resolved = destination.resolve()
                if resolved in inputs or not resolved.is_relative_to(target):
                    raise ValueError(f"输出路径与输入冲突或离开了资源包：{destination}")
                if filename in assets and destination.exists() and not overwrite:
                    raise FileExistsError(f"资源已存在：{destination}")
                pairs.append((staged, destination))
                destinations[filename] = str(destination)
            replace_outputs(pairs, backups)
    for key in ("model", "terrain", "blocks"):
        result[key] = destinations[result[key]]
    result["textures"] = [destinations[name] for name in result["textures"]]
    return result
