from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from tkinter import Tk, messagebox


def show_error(message: str) -> None:
    root = Tk()
    root.withdraw()
    messagebox.showerror("VANBAN AI", message)
    root.destroy()


def main() -> int:
    if sys.platform != "win32":
        show_error("Ứng dụng này chỉ hỗ trợ Windows.")
        return 1

    desktop = Path(sys.executable).resolve().parent
    settings_path = desktop / "VANBAN_AI.launch.json"
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8-sig"))
        project_root = Path(settings["project_root"]).resolve()
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        show_error(
            "Không tìm thấy cấu hình ứng dụng trên Desktop. "
            "Hãy chạy CaiDat_VANBAN_AI.bat trong thư mục VANBAN_AI.\n\n"
            f"Chi tiết: {exc}"
        )
        return 1

    launcher = project_root / "SETUP" / "KhoiDong_VanBan_AI.bat"
    python = project_root / ".venv" / "Scripts" / "python.exe"
    if not launcher.is_file() or not python.is_file():
        show_error(
            "Không tìm thấy bộ cài hoặc môi trường Python của VANBAN AI. "
            "Hãy chạy CaiDat_VANBAN_AI.bat trong thư mục VANBAN_AI."
        )
        return 1

    try:
        subprocess.Popen(
            ["cmd.exe", "/c", str(launcher)],
            cwd=str(project_root),
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )
    except OSError as exc:
        show_error(f"Không khởi chạy được VANBAN AI.\n\n{exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
