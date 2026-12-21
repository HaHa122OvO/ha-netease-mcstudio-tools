# 模型工具

在作品的模组配置编辑器中打开工具菜单。「预览实体模型」使用所选实体的客户端几何和贴图，可拖动旋转和滚轮缩放。「网易方块转换」可将 BBModel 的方块几何及贴图写入选定的资源包。

预览显示静态模型，遇到动态渲染控制器时使用可解析的静态别名或默认模型和贴图。点击预览窗口右上角的「导出 PNG」，可按当前旋转角度导出居中、完整的 1024 × 1024 透明图片。

实体预览使用 OpenGL 加速拖动与缩放。透明 PNG 导出可在后台使用离屏 OpenGL，无需显示窗口。图形环境不可用，或贴图有半透明像素时，导出会使用 CPU 渲染。

| 功能 | 已有本机 MCP 中的工具 | 菜单命令行 |
| --- | --- | --- |
| 渲染透明 PNG | `render_model_png` | `model render` |
| 转换网易方块 | `convert_netease_block` | `model convert-block` |

```powershell
python .\menu_cli.py model render .\chair.bbmodel .\chair.png --size 512
python .\menu_cli.py model render .\mob.geo.json .\mob.png -t .\skin.png
python .\menu_cli.py model convert-block .\chair.bbmodel .\resource_pack --identifier demo:chair
```

使用打包版时，可以把 `python .\menu_cli.py` 换成菜单 EXE 的路径。MCP 沿用开发工具里已有的本机连接配置，`source`、`output`、`output_dir` 及 `textures` 中的文件都用本机绝对路径。命令行可重复使用 `-t`，MCP 用 `textures` 数组指定多张外部贴图。默认保护同名输出，命令行可用 `--overwrite`，MCP 可传 `overwrite: true`。
