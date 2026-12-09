from __future__ import annotations

import json
import os
import queue
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import Tk, messagebox, ttk


PORTS = range(8765, 8796)
STARTUP_TIMEOUT_SECONDS = 35


def install_root() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "app_server.py").is_file():
            return exe_dir
        launch_config = Path(sys.executable).with_name("VANBAN_AI.launch.json")
        if launch_config.is_file():
            try:
                data = json.loads(launch_config.read_text(encoding="utf-8"))
                configured = Path(str(data.get("install_root") or data.get("project_root") or ""))
                if configured.is_dir() and (configured / "app_server.py").is_file():
                    return configured
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                pass
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            default_root = Path(local_app_data) / "Programs" / "VANBAN_AI"
            if (default_root / "app_server.py").is_file():
                return default_root
        return exe_dir
    return Path(__file__).resolve().parent


def _show_windows_notification(title: str, message: str) -> None:
    if sys.platform != "win32":
        return
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.Visible = $true; "
        "$n.ShowBalloonTip(7000, $env:VB_TITLE, $env:VB_MSG, [System.Windows.Forms.ToolTipIcon]::Info); "
        "Start-Sleep -Seconds 7; "
        "$n.Dispose()"
    )
    env = os.environ.copy()
    env["VB_TITLE"] = title
    env["VB_MSG"] = message
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError:
        pass


def _request_health(port: int) -> dict | None:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/health",
        headers={"Cache-Control": "no-cache"},
    )
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=1.5) as response:
            result = json.load(response)
        return result if isinstance(result, dict) and result.get("status") == "ok" else None
    except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError):
        return None


def _running_server() -> tuple[int, dict] | None:
    for port in PORTS:
        health = _request_health(port)
        if health is not None:
            return port, health
    return None


def _run_updater(root: Path, action: str) -> dict:
    python = root / ".venv" / "Scripts" / "python.exe"
    updater = root / "client_updater.py"
    if not python.is_file() or not updater.is_file():
        raise FileNotFoundError("Không tìm thấy môi trường Python hoặc bộ cập nhật.")
    completed = subprocess.run(
        [
            str(python),
            str(updater),
            "--install-root",
            str(root),
            action,
        ],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )
    output = completed.stdout.strip().splitlines()
    result = json.loads(output[-1]) if output else {}
    if completed.returncode or result.get("status") == "UPDATE_FAILED":
        raise RuntimeError(result.get("error") or completed.stderr.strip() or "Cập nhật thất bại.")
    return result


def _shutdown_idle_server(root: Path, port: int) -> bool:
    token_file = _control_token_path()
    try:
        token = token_file.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not token:
        return False
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/shutdown",
        data=b"",
        headers={"X-VANBAN-AI-Control": token},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=3) as response:
            result = json.load(response)
        return result.get("status") == "shutting_down"
    except (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError):
        return False


def _control_token_path() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "VANBAN_AI" / "control.token"
    return Path.home() / ".vanban_ai" / "control.token"


def _wait_for_port_to_close(port: int, timeout: float = 12) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _request_health(port) is None:
            return True
        time.sleep(0.25)
    return False


def _allocate_port() -> int:
    for port in PORTS:
        if _request_health(port) is not None:
            return port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
            try:
                connection.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise OSError("Không tìm thấy cổng trống từ 8765 đến 8795.")


def _start_server(root: Path) -> tuple[subprocess.Popen, int]:
    python = root / ".venv" / "Scripts" / "python.exe"
    server = root / "app_server.py"
    if not python.is_file() or not server.is_file():
        raise FileNotFoundError("Thiếu Python hoặc app_server.py trong bộ cài.")
    port = _allocate_port()
    token = secrets.token_urlsafe(32)
    token_path = _control_token_path()
    token_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_token = token_path.with_name(token_path.name + ".tmp")
    temporary_token.write_text(token, encoding="utf-8")
    os.replace(temporary_token, token_path)
    environment = os.environ.copy()
    environment["VANBAN_AI_PORT"] = str(port)
    environment["VANBAN_AI_CONTROL_TOKEN"] = token
    process = subprocess.Popen(
        [str(python), "-u", str(server)],
        cwd=str(root),
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"Máy chủ dừng ngay sau khi khởi động (mã {process.returncode}). "
                f"Kiểm tra log: {root / 'server.log'}"
            )
        if _request_health(port) is not None:
            return process, port
        time.sleep(0.25)
    raise TimeoutError(
        f"Máy chủ không sẵn sàng sau {STARTUP_TIMEOUT_SECONDS} giây. "
        f"Kiểm tra log: {root / 'server.log'}"
    )


def _open_dashboard(port: int) -> None:
    if not webbrowser.open_new_tab(f"http://127.0.0.1:{port}/"):
        raise RuntimeError(
            f"Không mở được trình duyệt. Truy cập thủ công: http://127.0.0.1:{port}/"
        )


def _boot(root: Path) -> tuple[int, str | None]:
    warning = None
    existing = _running_server()
    if existing is not None:
        port, health = existing
        try:
            update = _run_updater(root, "prepare")
        except Exception as exc:
            _open_dashboard(port)
            return port, f"Không kiểm tra được cập nhật: {exc}\nĐang mở bản hiện có."
        if update.get("status") == "UPDATE_PREPARED":
            active_jobs = health.get("active_jobs")
            if not isinstance(active_jobs, int) or active_jobs:
                _open_dashboard(port)
                return port, (
                    "Đã tải bản cập nhật, nhưng OCR đang chạy hoặc máy chủ cũ "
                    "không xác nhận trạng thái tác vụ. Hãy đợi OCR hoàn tất; "
                    "bản cập nhật sẽ được áp dụng ở lần mở kế tiếp."
                )
            if not _shutdown_idle_server(root, port):
                _open_dashboard(port)
                return port, (
                    "Đã tải bản cập nhật nhưng không thể dừng an toàn máy chủ hiện tại. "
                    "Đang tiếp tục dùng bản đang chạy."
                )
            if not _wait_for_port_to_close(port):
                _open_dashboard(port)
                return port, (
                    "Máy chủ chưa dừng; không áp dụng cập nhật để tránh gián đoạn."
                )
            applied = _run_updater(root, "install-pending")
            if applied.get("status") != "UPDATED":
                warning = "Không áp dụng được bản cập nhật đã tải."
            else:
                _show_windows_notification(
                    "VANBAN AI đã cập nhật",
                    f"Đã tự động nâng cấp lên phiên bản {applied.get('current_version', '')}.",
                )
        else:
            _open_dashboard(port)
            warning = (
                update.get("message")
                if update.get("status") == "RELEASE_NOT_READY"
                else None
            )
            return port, warning
    else:
        try:
            update = _run_updater(root, "update")
            if update.get("status") == "UPDATED":
                _show_windows_notification(
                    "VANBAN AI đã cập nhật",
                    f"Đã tự động nâng cấp lên phiên bản {update.get('current_version', '')}.",
                )
            elif update.get("status") == "UPDATE_FAILED":
                warning = update.get("error")
            elif update.get("status") == "RELEASE_NOT_READY":
                warning = update.get("message")
        except Exception as exc:
            warning = f"Không kiểm tra/cài được cập nhật: {exc}"

    _, port = _start_server(root)
    _open_dashboard(port)
    return port, warning


def main() -> int:
    if sys.platform != "win32":
        return 1
    root = install_root()
    if not (root / "app_server.py").is_file():
        messagebox.showerror("VANBAN AI", "Không tìm thấy app_server.py trong thư mục cài đặt.")
        return 1

    window = Tk()
    window.title("VANBAN AI")
    window.resizable(False, False)
    window.geometry("390x120")
    window.eval("tk::PlaceWindow . center")
    ttk.Label(
        window,
        text="Đang kiểm tra cập nhật và khởi động VANBAN AI…",
        padding=(18, 18, 18, 8),
    ).pack()
    progress = ttk.Progressbar(window, mode="indeterminate", length=340)
    progress.pack(padx=18, pady=(0, 14))
    progress.start(10)

    result_queue: queue.Queue = queue.Queue()

    def worker() -> None:
        try:
            result_queue.put((True, _boot(root)))
        except Exception as exc:
            result_queue.put((False, exc))

    threading.Thread(target=worker, daemon=True).start()

    def poll() -> None:
        try:
            succeeded, result = result_queue.get_nowait()
        except queue.Empty:
            window.after(150, poll)
            return
        progress.stop()
        window.destroy()
        if not succeeded:
            messagebox.showerror("VANBAN AI", str(result))
            return
        _, warning = result
        if warning:
            messagebox.showwarning("VANBAN AI", warning)

    window.after(150, poll)
    window.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
