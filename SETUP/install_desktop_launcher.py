from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def desktop_directory() -> Path:
    if os.name == "nt":
        import winreg

        key_path = (
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        )
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, "Desktop")
        return Path(os.path.expandvars(value))
    return Path.home() / "Desktop"


def install_launcher(project_root: Path, desktop: Path | None = None) -> Path:
    project_root = project_root.resolve()
    desktop = (desktop or desktop_directory()).resolve()
    launcher_script = project_root / "SETUP" / "desktop_launcher.py"
    if not launcher_script.is_file():
        raise FileNotFoundError(f"Launcher source is missing: {launcher_script}")

    desktop.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".vanban-ai-launcher-",
        dir=project_root,
    ) as build_root:
        build = Path(build_root)
        command = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--windowed",
            "--name",
            "VANBAN_AI",
            "--distpath",
            str(build / "dist"),
            "--workpath",
            str(build / "work"),
            "--specpath",
            str(build),
            str(launcher_script),
        ]
        environment = os.environ.copy()
        environment["PYINSTALLER_CONFIG_DIR"] = str(build / "pyinstaller-config")
        subprocess.run(
            command,
            cwd=project_root,
            check=True,
            env=environment,
        )
        built_exe = build / "dist" / "VANBAN_AI.exe"
        desktop_exe = desktop / "VANBAN_AI.exe"
        shutil.copy2(built_exe, desktop_exe)

    settings_path = desktop / "VANBAN_AI.launch.json"
    temporary_path = settings_path.with_name(settings_path.name + ".tmp")
    try:
        temporary_path.write_text(
            json.dumps(
                {"project_root": str(project_root)},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        os.replace(temporary_path, settings_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return desktop_exe


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the VANBAN AI Windows launcher on the user's Desktop."
    )
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--desktop", type=Path)
    args = parser.parse_args()
    executable = install_launcher(args.project_root, args.desktop)
    print(f"Đã tạo ứng dụng Desktop: {executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
