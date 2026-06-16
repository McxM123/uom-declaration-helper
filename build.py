import os
import sys
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"


def clean():
    for d in (DIST, BUILD):
        if d.exists():
            shutil.rmtree(d)
    print("Cleaned dist/ and build/")


def build_gui():
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onefile", "--windowed",
        "--name", "UoM_GUI",
        "--add-data", f"config{os.pathsep}config",
        "--hidden-import", "PIL._tkinter_finder",
        "main.py",
    ]
    subprocess.run(cmd, check=True)
    print("Built UoM_GUI.exe")


def build_script():
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onefile", "--console",
        "--name", "UoM_Script",
        "--add-data", f"config{os.pathsep}config",
        "main.py",
    ]
    subprocess.run(cmd, check=True)
    print("Built UoM_Script.exe")


def copy_assets():
    (DIST / "config").mkdir(exist_ok=True)
    shutil.copy2(ROOT / "config" / "config.json", DIST / "config" / "config.json")
    print("Copied assets")


if __name__ == "__main__":
    clean()
    build_gui()
    build_script()
    copy_assets()
    print("All done.")
