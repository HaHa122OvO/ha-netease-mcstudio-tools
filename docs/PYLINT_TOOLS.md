# Python 2.7 静态检查

开发工具中的 **Pylint 静态检查** 可以选单个 `.py` 文件、文件夹或 ZIP 格式压缩包。`.mcaddon`、`.mcpack` 和 `.mcworld` 也按 ZIP 读取。文件夹和包内的子目录会递归查找 `.py`。包内另存的压缩包需要单独选择。

检查在后台运行，结果可以直接复制为 JSON。Pylint 1.9.5 在独立的 Python 2.7 进程中分析脚本，只读取原文件，不运行模组或加载作品自己的 Pylint 配置。报告字段沿用网易的 `code_check` 格式。

默认的发布前检查保留语法错误、`E1136` 不可下标访问、本地函数无返回值等诊断。SDK 存根的无返回值报告（`E1111`、`E1128`）会被省略，缺失成员（`E1101`）和函数重名（`E0102`）可以勾选 **完整 Pylint 检查** 查看。这个检查使用本机 SDK 和规则，正式审核结果以网易平台为准。检查同一个包中互相导入的模块时，可以选整个文件夹。

## Windows 安装

确认 `py -2.7 --version` 可用，在含 `requirements-pylint27.txt` 的源码目录运行以下 PowerShell 命令。已在本机 Python 2.7 安装 Pylint 1.9.5 及全部依赖时，可以直接使用。

```powershell
py -2.7 -m pip install --target "$env:LOCALAPPDATA\HaDeveloperMenu\pylint27" -r requirements-pylint27.txt
```

## 命令行

```powershell
python menu_cli.py pylint "C:\mods\example.py"
python menu_cli.py pylint "C:\mods\behavior_packs" --timeout 180
python menu_cli.py pylint "C:\mods\example.zip"
python menu_cli.py pylint "C:\mods\example.zip" --strict
```

EXE 使用相同的参数。检查结果输出到标准输出。没有错误时退出码为 0，发现错误或检查失败时为非零。检查失败的提示写入标准错误。

## MCP

调用 `check_python_pylint`，`path` 填本机绝对路径。可选的 `timeout` 以秒为单位，默认 120。指定 `"strict": true` 可运行完整 Pylint 检查。

```json
{"path": "C:\\mods\\example.zip"}
```

报告形如 `[{"code_check": []}]`。有错误时包含消息、错误编号、模块、行号和列号。压缩包成员以 `example.zip!/behavior_packs/example/main.py` 的形式定位。
