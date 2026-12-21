# 结构文件的 MCP 与命令行

结构工具处理行为包 structures 目录下的基岩版小端 NBT 文件。MCP 的 id 使用作品 ID，path 使用作品目录内的相对路径。CLI 的 project 可以填作品 ID 或作品目录的绝对路径。区域坐标使用结构内的 XYZ，from 和 to 都包含在操作范围内。

## 常用入口

| 功能 | MCP | CLI 子命令 |
| --- | --- | --- |
| 尺寸、方块与实体统计 | get_structure_info | structure-info |
| 读取 NBT JSON | read_structure_file | structure-read |
| 读取区域、切片、筛选方块、查看调色板 | get_structure_region / get_structure_slice / find_structure_blocks / get_structure_palette | structure-region / structure-slice / structure-find / structure-palette |
| 创建和写回 | create_structure_file / write_structure_file | structure-create / structure-write |
| 批量方块和 NBT 编辑 | edit_structure_blocks / edit_structure_entities / edit_structure_block_entities | structure-edit / structure-entities / structure-block-entities |
| 移动、旋转、镜像和组合 | transform_structure / copy_structure_region / move_structure_region / resize_structure / merge_structures / split_structure | structure-transform / structure-copy-region / structure-move-region / structure-resize / structure-merge / structure-split |
| 比较、替换材料和校验 | compare_structures / replace_structure_palette / validate_structure | structure-compare / structure-replace-palette / structure-validate |
| 预览、切面、布局、模型和批量渲染 | render_structure_file / render_structure_region / render_structure_layout / get_custom_block_info / render_structure_batch | structure-render / structure-render-region / structure-render-layout / structure-custom-block / structure-render-batch |
| 备份及还原 | backup_structure / restore_structure | structure-backup / structure-restore |
| 会话、撤销及重做 | open_structure_session / apply_structure_operations / preview_structure_session / undo_structure_operations / redo_structure_operations / save_structure_session / close_structure_session | structure-session-open / structure-session-apply / structure-session-preview / structure-session-undo / structure-session-redo / structure-session-save / structure-session-close |

CLI 子命令放在 files 下面。以下是三个常用命令。

    python menu_cli.py files structure-create <作品ID> behavior/structures/ha/example.mcstructure --size 32 16 32
    python menu_cli.py files structure-slice <作品ID> behavior/structures/ha/example.mcstructure --axis y --coordinate 5 --format png --output floor.png
    python menu_cli.py files structure-edit <作品ID> behavior/structures/ha/example.mcstructure --operations "@operations.json" --dry-run

在 operations.json 里写 JSON 数组，依次列出要执行的操作。

    [
      {"type": "fill", "from": [0, 0, 0], "to": [31, 0, 31], "block": "minecraft:stone"},
      {"type": "set", "position": [5, 1, 5], "block": "minecraft:chain_command_block",
       "states": {"facing_direction": 2}}
    ]

同一批操作通过校验后才写入。去掉 --dry-run 即可保存。用 --revision 或 MCP 的 revision 指定读到的版本，可以避免覆盖后来保存的改动。带 $nbt 的 JSON 字段保存 byte、short、long 及各类数组等标签类型。区域结果中的 next_offset 是下一次请求的 offset。layer 为 0 或 1，分别读取主方块层和第二层。

结构会话带有独立 ID，改变只会在调用 save_structure_session 后写回结构。撤销与重做针对每次批量操作。关闭会话会释放暂存数据。批量备份可继续使用通用项目文件备份接口。

## 图片导出

结构编辑器可在后台导出当前视角或三视图。导出当前视角会采用当前的旋转、缩放、平移和剖切设置。

MCP 可以返回 PNG，也可写入本机绝对路径。CLI 可用 `--params` 读入与 MCP 相同的 JSON 参数，CLI 选项优先。同一进程连续渲染结构时，范围与资源相同的视角可以复用已生成的场景网格。

离线渲染支持静态几何、可解析的骨骼和关键帧、贴图与材质。动态 Molang、Python 控制的外观和游戏着色器可能使用静态替代，以返回的 `warnings` 和 `missing_textures` 为准。
