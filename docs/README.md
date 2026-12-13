# 哈哈开发菜单

面向网易 Minecraft Studio 的 Windows 本地开发工具。适用于管理本机作品、编辑附加包资源、预览 JSON UI 和结构文件，以及查看测试日志。

## 功能

- 自动识别本地作品账号，浏览地图和附加包。
- 编辑模组配置、JSON UI、Python 源码和基岩版结构。可以选中结构中的方块，读写该坐标的方块实体数据。
- 导出作品、启动本地测试、查看游戏日志和使用本地调试功能。
- 使用本机 MCP 查询作品、读写游戏文件和操作已启动的测试会话。连接信息可在开发工具页面复制。

## 运行与构建

使用 Windows 和 Python 3.13。从源码根目录执行下面的 PowerShell 命令。

 ~~~powershell
py -3.13 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe cleaner_gui.py
& .\.venv\Scripts\python.exe build_windows.py --output dist
 ~~~

单文件程序位于指定的输出目录。程序使用随源码提供的图标、界面贴图和点击音效。

## 本机组件

- 游戏测试与原版资源预览会使用本机安装的 Minecraft Studio 和对应的开发端。
- Tracy 函数采样需要本机的 tracy-capture.exe 与 tracy-csvexport.exe。可把两者所在目录加入 PATH，或设置 MCSTUDIO_TRACY_DIR。 [Tracy Profiler 0.11.1](https://github.com/wolfpld/tracy/releases/tag/v0.11.1)
- 开发者平台联动使用程序旁的 mcdev_income 配套组件。这个组件需要单独安装。

## 第三方材料

测试用 level.dat 来自 MCStudioHelper，随附原许可说明。 [MCStudioHelper 测试世界资源](https://github.com/TartaricAcid/MCStudioHelper/blob/main/src/main/resources/data/level.dat)

其他第三方引用说明见 docs/third_party。

## 贡献者

- HaHa122OvO 发起并维护项目。
- OpenAI Codex 协助整理公开版源码、构建脚本和打包验证。
