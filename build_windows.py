"构建公开版 Windows 单文件程序。"
import argparse
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    source = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="构建公开版 Windows EXE")
    parser.add_argument("--output", type=Path, default=source / "dist")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="ha-menu-pack-") as directory:
        build = Path(directory)
        env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(build / "cache"))
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noconfirm",
            "--name", "哈哈开发菜单-公开版", "--distpath", str(args.output.resolve()),
            "--workpath", str(build / "work"), "--specpath", str(build / "spec"),
            "--icon", str(source / "ha_apk.ico"), "--collect-all", "fissix",
            "--hidden-import", "win32timezone",
            "--exclude-module", "tkinter", "--exclude-module", "_tkinter", "--exclude-module", "PIL.ImageTk",
            "--add-data", f"{source / 'bedrock_textures'}:bedrock_textures",
            "--add-data", f"{source / 'bedrock_sounds'}:bedrock_sounds",
            "--add-data", f"{source / 'ha_apk.ico'}:.",
            "--add-data", f"{source / 'game_test_assets'}:game_test_assets",
            "--add-data", f"{source / 'docs' / 'third_party'}:docs/third_party",
            str(source / "cleaner_gui.py"),
        ], cwd=source, env=env, check=True)


if __name__ == "__main__":
    main()
