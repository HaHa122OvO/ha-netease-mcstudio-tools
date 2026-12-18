# 哈哈开发菜单

面向网易 Minecraft Studio 的 Windows 本地开发工具。可以集中管理地图和附加包，编辑模组配置，实时预览 JSON UI 和 `.mcstructure` 结构，并查看本地游戏测试日志。

## 下载与运行

1. 打开 [GitHub Releases](https://github.com/HaHa122OvO/ha-netease-mcstudio-tools/releases)，在对应版本的 **Assets** 中下载公开版 Windows EXE。
2. 双击运行，进入「作品库」。如果没有自动找到作品，手动选择 `MCStudioDownload` 下载目录。有多个账号时，可在作品库切换。
3. 从作品的菜单进入「编辑模组」或「启动游戏测试」。模组编辑区可切换到「JSON UI」和「结构预览」。

## 界面实拍

以下截图均为公开版 Windows 程序运行时的画面，工程数据来自演示附加包。

### 作品库

浏览本机地图和附加包，通过作品菜单进入编辑、导出或游戏测试。行为包已有嵌套 Git 仓库时，作品菜单会隐藏初始化入口。

实体、物品、方块和状态效果的列表支持显示和搜索中文名称。行为包缺少 Python 包入口时，作品右键菜单可补全带 UTF-8 声明的 `__init__.py`。

![公开版作品库，显示三个演示附加包](screenshots/work-library.png)

### JSON UI 编辑

查看界面文件和控件树，实时预览界面。可以在属性检查器编辑控件，或直接调整 JSON 源码。图片控件支持去色、裁剪、UV、旋转、平铺和两种九宫格设置。注册清单可在模组配置的「界面配置」查看，也可用「注册界面」写入。

![JSON UI 编辑器，显示示例菜单、控件树和属性检查器](screenshots/json-ui-editor.png)

### 结构预览

预览行为包中的 `.mcstructure` 文件，支持旋转、缩放、剖切和三视图导出。选中方块可查看 ID、坐标和材质。包含方块实体数据时，可查看和编辑对应的 NBT。

![结构预览，显示示例建筑及右侧选中方块信息](screenshots/structure-preview.png)

## 本地测试与 MCP

- **临时测试地图**可以从「作品库 → 测试本地地图」选择 ZIP、MCWORLD 或文件夹。校验通过后会打开原有测试窗口，保留地图启用的模组，并创建独立测试存档。
- **游戏测试**使用本机安装的网易 Minecraft Studio 和游戏开发端。可以在「游戏日志」查看测试输出。退出当前存档后，可通过「加入游戏」选择同一游戏数据目录下的其他存档。
- **本机 MCP**在「开发工具」中启用，再点「复制 MCP 连接配置」。MCP 客户端可查询作品和读写受支持的游戏文件。补全 Python 包使用 `complete_python_packages`，传入作品 ID，加上 `preview: true` 可预览。
- **执行 Python**可以运行本地脚本并查看输出。性能监测的 Tracy 采样需要本机的 `tracy-capture.exe` 和 `tracy-csvexport.exe`，可把所在目录加入 PATH，或设置 `MCSTUDIO_TRACY_DIR`。 [Tracy Profiler 0.11.1](https://github.com/wolfpld/tracy/releases/tag/v0.11.1)

从命令行测试指定地图可运行：

~~~powershell
.\哈哈开发菜单-公开版.exe launch --source "D:\地图.zip"
~~~

MCP 的 `launch_game_test` 接受 `source`，可传入 ZIP、MCWORLD 或地图文件夹的绝对路径。使用作品 ID 则传入 `id`。MCP 与命令行也支持按文件备份、查看备份和还原，覆盖前会自动备份当前版本。

## 从源码运行与构建

在 Windows 安装 Python 3.13。从仓库根目录在 PowerShell 执行以下命令。

~~~powershell
py -3.13 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe cleaner_gui.py
& .\.venv\Scripts\python.exe build_windows.py --output dist
~~~

命令行可用 `python menu_cli.py complete-python-packages <作品ID> --preview` 列出缺失的包入口。去掉 `--preview` 即可补全。

构建生成的 EXE 位于 `dist`。原版资源预览会使用本机的游戏资源。开发者平台联动需要单独安装 `mcdev_income` 配套组件，并放在程序旁边。

## 第三方材料

测试用的 `level.dat` 来自 MCStudioHelper，原许可随文件提供。其他许可见 [third_party](third_party)。 [MCStudioHelper 测试世界资源](https://github.com/TartaricAcid/MCStudioHelper/blob/main/src/main/resources/data/level.dat)

## 贡献者

- HaHa122OvO 发起并维护项目。
- OpenAI Codex 协助整理公开版源码、构建脚本和打包验证。
