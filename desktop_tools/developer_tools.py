"哈哈开发菜单的原版工具入口"
from copy import copy
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import shutil
import tempfile
from tkinter import ttk
import zipfile

from PIL import Image
import pystray

from bedrock_ui.dialogs import filedialog, messagebox

TITLE = "哈哈开发菜单"
ICON = Path(__file__).resolve().parents[1] / "ha_apk.ico"
def removable_entries(archive):
    entries = archive.infolist()
    pack_roots = {
        entry.filename.split("/", 1)[0]
        for entry in entries
        if "/" in entry.filename and entry.filename.rsplit("/", 1)[1].lower() == "manifest.json"
    }
    if any(entry.filename.lower() == "manifest.json" for entry in entries):
        return []
    if not pack_roots:
        raise ValueError("ZIP 内找不到模组 manifest.json，无法识别要保留的目录")
    return [entry for entry in entries if entry.filename.split("/", 1)[0] not in pack_roots]


def rewrite_zip(path, expected_names):
    backup_fd, backup_name = tempfile.mkstemp(prefix=path.stem + "-备份-", suffix=".zip", dir=path.parent)
    os.close(backup_fd)
    backup = Path(backup_name)
    temporary = None
    backup_complete = False
    try:
        shutil.copy2(path, backup)
        backup_complete = True
        with zipfile.ZipFile(backup) as source:
            removed = removable_entries(source)
            if [entry.filename for entry in removed] != expected_names:
                raise ValueError("压缩包内容已变更，请重新预览")
            removed = set(removed)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
            with zipfile.ZipFile(temporary, "w") as target:
                target.comment = source.comment
                for entry in source.infolist():
                    if entry not in removed:
                        with source.open(entry) as original, target.open(copy(entry), "w") as destination:
                            shutil.copyfileobj(original, destination)
        if path.stat().st_mtime_ns != backup.stat().st_mtime_ns or path.stat().st_size != backup.stat().st_size:
            raise ValueError("原压缩包已变更，请重新预览")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        if not backup_complete:
            backup.unlink(missing_ok=True)
    return backup


class DeveloperTools:
    def __init__(self, ui, panel):
        self.ui = ui
        self.window = ui.window
        self.tray = None
        self.tray_error = None
        self.tray_actions = SimpleQueue()
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(0, 6))
        self.clean_zip_button = ttk.Button(row, text="清理模组 ZIP", command=self.clean_zip)
        self.clean_zip_button.pack(side="left", padx=(0, 6))
        ttk.Button(row, text="最小化到托盘", command=self.hide).pack(side="left")

    def clean_zip(self):
        if self.ui.busy:
            return
        selected = filedialog.askopenfilename(parent=self.window, title="选择模组 ZIP",
                                               filetypes=[("ZIP 压缩包", "*.zip")])
        if not selected:
            return
        path = Path(selected)
        try:
            with zipfile.ZipFile(path) as archive:
                names = [entry.filename for entry in removable_entries(archive)]
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            messagebox.showerror("清理模组 ZIP", str(error), parent=self.window)
            return
        self.ui.write_log("\n".join(names) if names else "没有需要清理的条目")
        if names and messagebox.askyesno("清理模组 ZIP", f"将先备份原包，再清理日志中列出的 {len(names)} 个条目。继续吗？",
                                         parent=self.window):
            self.ui.start_job(self.run_zip, path, names)

    def run_zip(self, path, names):
        try:
            backup = rewrite_zip(path, names)
        except Exception as error:
            self.ui.results.put(("", str(error)))
        else:
            self.ui.results.put((f"已清理 {len(names)} 个条目\n原包备份 {backup}", None))

    def start_tray(self):
        if self.tray is not None:
            return
        try:
            with Image.open(ICON) as image:
                tray_image = image.convert("RGBA")
            menu = pystray.Menu(
                pystray.MenuItem("打开", lambda: self.tray_actions.put(self.show), default=True),
                pystray.MenuItem("关闭", lambda: self.tray_actions.put(self.ui.close)),
            )
            self.tray = pystray.Icon("ha_19", tray_image, TITLE, menu)
            self.tray_error = None
            self.tray.run_detached(self.setup_tray)
        except (OSError, RuntimeError) as error:
            self.tray = None
            self.tray_error = str(error)

    def setup_tray(self, icon):
        try:
            if self.tray is icon:
                icon.visible = True
        except (OSError, RuntimeError, ValueError) as error:
            self.tray_error = str(error)
        finally:
            # pystray 完成启动后才能调用 stop() 停止托盘。
            if self.tray is not icon:
                icon.stop()

    def poll_tray(self):
        try:
            action = self.tray_actions.get_nowait()
        except Empty:
            return
        if not self.ui.closing:
            action()

    def hide(self):
        self.start_tray()
        if self.tray is not None and self.tray.visible:
            self.window.withdraw()
        elif self.tray_error:
            messagebox.showerror("最小化到托盘", self.tray_error, parent=self.window)

    def show(self):
        self.window.deiconify()
        self.window.lift()

    def stop(self):
        tray, self.tray = self.tray, None
        if tray is not None:
            tray.stop()
