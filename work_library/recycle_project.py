"通过 Windows Shell 将选定的本地工程移到回收站"
from pathlib import Path
import sys

import pythoncom
from win32com.shell import shell, shellcon


def recycle_project(folder, workspace):
    workspace = workspace.resolve(strict=True)
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("无法删除链接类型的工程目录")
    folder = folder.resolve(strict=True)
    if folder.parent != workspace or not folder.is_dir():
        raise ValueError("所选目录不是当前作品库下的工程")
    if not any((folder / name).is_file() for name in ("studio.json", "work.mcscfg")):
        raise ValueError("工程目录缺少 MC Studio 配置")
    application = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    if application.is_relative_to(folder):
        raise ValueError("当前运行的工具位于此工程内，请从其他目录启动工具后再删除")
    recycle_path(folder)


def recycle_path(path):
    pythoncom.CoInitialize()
    try:
        operation = pythoncom.CoCreateInstance(
            shell.CLSID_FileOperation, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IFileOperation
        )
        recycle_on_delete = 0x00080000
        operation.SetOperationFlags(recycle_on_delete | shellcon.FOF_ALLOWUNDO | shellcon.FOF_SILENT
                                    | shellcon.FOF_NOCONFIRMATION | shellcon.FOF_NOERRORUI)
        item = shell.SHCreateItemFromParsingName(str(path), None, shell.IID_IShellItem)
        operation.DeleteItem(item, None)
        operation.PerformOperations()
        if operation.GetAnyOperationsAborted() or path.exists():
            raise OSError(f"Windows 未能将 {path.name} 移到回收站")
    except pythoncom.com_error as error:
        raise OSError(f"Windows 未能将 {path.name} 移到回收站：{error.strerror}") from error
    finally:
        pythoncom.CoUninitialize()
