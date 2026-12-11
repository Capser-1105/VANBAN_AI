from __future__ import annotations

import cgi
import ctypes
import datetime
import hmac
import json
import logging
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse


PROJECT_ROOT = Path(__file__).resolve().parent
OCR_SCRIPT = PROJECT_ROOT / "OCR.py"
DEFAULT_REPORT = PROJECT_ROOT / "ocr_test_results_layout.json"
SERVER_LOG = PROJECT_ROOT / "server.log"

jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()
update_cache_lock = threading.Lock()
update_cache: dict = {"checked_at": 0.0, "payload": None}
UPDATE_CHECK_TTL_SECONDS = 900


def _write_json_atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _job_state_path(report_path: Path) -> Path:
    return report_path.with_name(f"{report_path.stem}.job.json")


def _persist_job(job_id: str, updates: dict | None = None) -> None:
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return
        if updates:
            job.update(updates)
        state_path = Path(job["state_path"])
        state = {
            key: job.get(key)
            for key in (
                "job_id", "status", "report", "input_dir", "uploaded_files",
                "started_at", "finished_at", "heartbeat_at", "worker_pid", "error",
            )
        }
    try:
        _write_json_atomic(state_path, state)
    except OSError:
        logging.exception("Khong luu duoc trang thai cong viec %s", job_id)


def _write_report_outcome(
    report_path: Path,
    status: str,
    error: str,
    input_dir: Path,
) -> None:
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        report = {
            "report_version": 5,
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "input_directory": str(input_dir),
            "summary": {"input_files": 0},
            "files": [],
        }
    progress = report.get("progress")
    if not isinstance(progress, dict):
        progress = {"completed": len(report.get("files") or []), "total": 0}
    progress["phase"] = status
    report.update({
        "status": status,
        "progress": progress,
        "finished_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "error": error,
    })
    _write_json_atomic(report_path, report)


def _process_is_running(pid: int | None) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) can terminate a process on Windows; query its handle instead.
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x00100000 | 0x1000, 0, int(pid))
        if not handle:
            return ctypes.get_last_error() == 5  # Access denied means the PID exists.
        try:
            return kernel32.WaitForSingleObject(handle, 0) == 0x00000102
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
    except PermissionError:
        return True
    except (OSError, TypeError, ValueError):
        return False
    return True


def _recover_job(job_id: str) -> dict | None:
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        return None
    state_paths = list(PROJECT_ROOT.glob(f"vanban_upload_*/{job_id}.job.json"))
    report_paths = list(PROJECT_ROOT.glob(f"vanban_upload_*/{job_id}.json"))
    state_path = state_paths[-1] if state_paths else None
    report_path = report_paths[-1] if report_paths else None
    state = {}
    if state_path:
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            state = {}
    if not report_path and state.get("report"):
        report_path = Path(state["report"])
    if not report_path:
        return None
    try:
        report_path = report_path.resolve()
        if not report_path.is_relative_to(PROJECT_ROOT):
            return None
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None

    report_status = report.get("status")
    if report_status in {"completed", "completed_with_errors", "failed", "interrupted"}:
        status = report_status
    elif state.get("status") in {"failed", "interrupted"}:
        status = state["status"]
    elif _process_is_running(state.get("worker_pid")):
        status = "running"
    else:
        status = "interrupted"
        _write_report_outcome(
            report_path,
            status,
            "Tiến trình OCR đã dừng. Kết quả từng tệp đã lưu; có thể tiếp tục để xử lý phần còn lại.",
            Path(str(report.get("input_directory") or state.get("input_dir") or "")),
        )
        report["status"] = status
        report["progress"] = json.loads(
            report_path.read_text(encoding="utf-8")
        ).get("progress")
        report["error"] = (
            "Tiến trình OCR đã dừng. Kết quả từng tệp đã lưu; có thể tiếp tục để xử lý phần còn lại."
        )

    input_dir = str(report.get("input_directory") or state.get("input_dir") or "")
    job = {
        "job_id": job_id,
        "status": status,
        "report": str(report_path),
        "state_path": str(state_path or _job_state_path(report_path)),
        "input_dir": input_dir,
        "uploaded_files": state.get("uploaded_files", 0),
        "started_at": state.get("started_at"),
        "finished_at": state.get("finished_at"),
        "heartbeat_at": state.get("heartbeat_at"),
        "worker_pid": state.get("worker_pid") if status == "running" else None,
        "error": report.get("error") or state.get("error"),
    }
    with jobs_lock:
        jobs[job_id] = job
    _persist_job(job_id, {
        "status": status,
        "finished_at": time.time() if status != "running" else state.get("finished_at"),
        "worker_pid": job["worker_pid"],
        "error": job["error"],
    })
    return jobs[job_id]


def _create_ocr_job(job_id: str, input_dir: Path, uploaded_files: int) -> None:
    report_path = input_dir.parent / f"{job_id}.json"
    job = {
        "job_id": job_id,
        "status": "running",
        "report": str(report_path),
        "state_path": str(_job_state_path(report_path)),
        "input_dir": str(input_dir.resolve()),
        "uploaded_files": uploaded_files,
        "started_at": time.time(),
        "finished_at": None,
        "heartbeat_at": time.time(),
        "worker_pid": None,
        "error": None,
    }
    with jobs_lock:
        jobs[job_id] = job
    _persist_job(job_id)
    threading.Thread(
        target=run_ocr_job,
        args=(job_id, input_dir),
        daemon=True,
    ).start()


def _completed_report_data() -> list[tuple[Path, dict]]:
    candidates: dict[Path, float] = {}
    with jobs_lock:
        for job in jobs.values():
            if job.get("status") in {"completed", "completed_with_errors"}:
                report = Path(job.get("report", ""))
                if report.is_file():
                    candidates[report] = float(job.get("finished_at") or report.stat().st_mtime)
    for report in PROJECT_ROOT.glob("vanban_upload_*/*.json"):
        try:
            data = json.loads(report.read_text(encoding="utf-8"))
            if data.get("status") in {"completed", "completed_with_errors"} and isinstance(data.get("files"), list):
                candidates[report] = report.stat().st_mtime
        except (OSError, json.JSONDecodeError, AttributeError):
            continue
    if DEFAULT_REPORT.is_file():
        try:
            data = json.loads(DEFAULT_REPORT.read_text(encoding="utf-8"))
            if isinstance(data.get("files"), list):
                candidates[DEFAULT_REPORT] = DEFAULT_REPORT.stat().st_mtime
        except (OSError, json.JSONDecodeError, AttributeError):
            pass

    reports: list[tuple[Path, dict]] = []
    for report_path in sorted(candidates, key=candidates.get):
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(report, dict) and isinstance(report.get("files"), list):
            reports.append((report_path, report))
    return reports


def _merged_completed_report() -> dict:
    reports = _completed_report_data()
    if not reports:
        return {"status": "empty", "files": [], "summary": {"input_files": 0}}

    files_by_key: dict[str, dict] = {}
    for report_path, report in reports:
        for index, entry in enumerate(report["files"]):
            if not isinstance(entry, dict):
                continue
            digest = str(entry.get("sha256") or "").strip().lower()
            source = os.path.normcase(str(entry.get("source_path") or "").strip())
            relative = os.path.normcase(
                str(entry.get("relative_path") or entry.get("filename") or "").strip()
            )
            identity = f"{digest}:{relative}" if digest else source
            key = f"file:{identity}" if identity else f"entry:{report_path}:{index}"
            files_by_key[key] = entry

    merged = dict(reports[-1][1])
    merged["files"] = list(files_by_key.values())
    summary = dict(merged.get("summary") or {})
    summary["input_files"] = len(merged["files"])
    summary["processed_files"] = sum(
        entry.get("status") == "processed" for entry in merged["files"]
    )
    merged["summary"] = summary
    if any(report.get("status") == "completed_with_errors" for _, report in reports):
        merged["status"] = "completed_with_errors"
    return merged


def _latest_completed_report() -> Path | None:
    reports = _completed_report_data()
    return reports[-1][0] if reports else None


def _client_updater_path() -> Path | None:
    for candidate in (
        PROJECT_ROOT / "client_updater.py",
        PROJECT_ROOT / "SETUP" / "client_package" / "client_updater.py",
    ):
        if candidate.is_file():
            return candidate
    return None


def _run_client_updater(action: str) -> dict:
    updater = _client_updater_path()
    if updater is None:
        return {"status": "UP_TO_DATE", "current_version": "dev", "is_dev": True}
    if not (PROJECT_ROOT / "client_version.json").is_file():
        return {"status": "UP_TO_DATE", "current_version": "dev", "is_dev": True}
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    completed = subprocess.run(
        [
            sys.executable,
            str(updater),
            "--install-root",
            str(PROJECT_ROOT),
            action,
        ],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=flags,
        timeout=300 if action == "update" else 20,
        check=False,
    )
    lines = [line for line in completed.stdout.strip().splitlines() if line.strip()]
    result = json.loads(lines[-1]) if lines else {}
    if completed.returncode and not result:
        raise RuntimeError(completed.stderr.strip() or f"Updater exited with {completed.returncode}")
    return result


def _check_update_cached(force: bool = False) -> dict:
    now = time.monotonic()
    with update_cache_lock:
        if (
            not force
            and update_cache["payload"] is not None
            and (now - float(update_cache["checked_at"])) < UPDATE_CHECK_TTL_SECONDS
        ):
            return dict(update_cache["payload"])
    try:
        result = _run_client_updater("check")
    except Exception as exc:
        logging.warning("Khong kiem tra duoc cap nhat: %s", exc)
        return {"status": "CHECK_FAILED", "error": str(exc)}
    with update_cache_lock:
        update_cache["checked_at"] = now
        update_cache["payload"] = dict(result)
    return result


def _restart_server_later(server) -> None:
    time.sleep(0.4)
    flags = (
        (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
        if sys.platform == "win32"
        else 0
    )
    subprocess.Popen(
        [sys.executable, "-u", str(PROJECT_ROOT / "app_server.py")],
        cwd=str(PROJECT_ROOT),
        env=os.environ.copy(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    server.shutdown()

logging.basicConfig(
    filename=SERVER_LOG,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    encoding="utf-8",
)


def read_report_metadata(report_path: Path) -> dict:
    decoder = json.JSONDecoder()
    try:
        with report_path.open("r", encoding="utf-8") as report_file:
            content = report_file.read(65536)
    except (OSError, UnicodeDecodeError):
        return {}

    index = 0
    while index < len(content) and content[index].isspace():
        index += 1
    if index >= len(content) or content[index] != "{":
        return {}
    index += 1
    metadata = {}

    while index < len(content):
        while index < len(content) and (
            content[index].isspace() or content[index] == ","
        ):
            index += 1
        if index >= len(content) or content[index] == "}":
            return metadata
        try:
            key, index = decoder.raw_decode(content, index)
            while index < len(content) and content[index].isspace():
                index += 1
            if index >= len(content) or content[index] != ":":
                return metadata
            index += 1
            while index < len(content) and content[index].isspace():
                index += 1
            value, index = decoder.raw_decode(content, index)
        except json.JSONDecodeError:
            return metadata
        if key in {"status", "progress", "error", "finished_at"}:
            metadata[key] = value
        if key == "progress":
            return metadata

    return metadata


def safe_relative_name(raw_name: str) -> str:
    name = raw_name.replace("\\", "/")
    parts = [part for part in name.split("/") if part not in {"", ".", ".."}]
    return "/".join(parts) if parts else "document"


def report_json(job_id: str) -> dict:
    job = jobs[job_id]
    report_path = Path(job["report"])
    if job["status"] == "running":
        metadata = read_report_metadata(report_path)
        report_status = metadata.get("status")
        if report_status not in {
            "completed", "completed_with_errors", "failed", "interrupted",
        }:
            progress = metadata.get("progress")
            progress = progress if isinstance(progress, dict) else None
            return {
                "status": job["status"],
                "processed_files": (progress or {}).get("completed", 0),
                "total_files": (progress or {}).get("total", 0),
                "uploaded_files": job.get("uploaded_files", 0),
                "error_files": 0,
                "ocr_error_files": 0,
                "progress": progress,
                "error": job.get("error"),
            }
        _persist_job(job_id, {
            "status": report_status,
            "finished_at": time.time(),
            "worker_pid": None,
            "error": metadata.get("error"),
        })
        job = jobs[job_id]

    if report_path.is_file():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
            summary = report.get("summary") or {}
            entries = report.get("files")
            entries = entries if isinstance(entries, list) else []
            progress = report.get("progress")
            if not isinstance(progress, dict):
                classified = sum(
                    isinstance(entry, dict) and "file_operation" in entry
                    for entry in entries
                )
                phase = "classification" if classified else "ocr"
                progress = {
                    "phase": phase,
                    "completed": classified or len(entries),
                    "total": summary.get("input_files", len(entries)),
                }
            report_status = report.get("status") or job["status"]
            if (
                job.get("status") in {"failed", "interrupted"}
                and report_status == "running"
            ):
                report_status = job["status"]
            return {
                "status": report_status,
                "processed_files": summary.get("processed_files", 0),
                "total_files": summary.get("input_files", len(entries)),
                "uploaded_files": job.get("uploaded_files", 0),
                "error_files": summary.get("error_files", 0),
                "ocr_error_files": summary.get("ocr_error_files", 0),
                "unsupported_file_count": summary.get(
                    "unsupported_file_count", 0
                ),
                "unsupported_files": (
                    (report.get("input_inventory") or {}).get("unsupported_files", [])
                ),
                "progress": progress,
                "error": report.get("error") or job.get("error"),
            }
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "status": job["status"],
        "processed_files": 0,
        "total_files": 0,
        "uploaded_files": job.get("uploaded_files", 0),
        "error_files": 0,
        "ocr_error_files": 0,
        "progress": None,
        "error": job.get("error"),
    }


def run_ocr_job(job_id: str, input_dir: Path) -> None:
    report_path = input_dir.parent / f"{job_id}.json"
    log_path = input_dir.parent / f"{job_id}.log"
    command = [
        sys.executable,
        str(OCR_SCRIPT),
        "--input-dir",
        str(input_dir),
        "--report",
        str(report_path),
        "--apply-copies",
    ]
    try:
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                command,
                cwd=str(PROJECT_ROOT),
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            _persist_job(job_id, {
                "worker_pid": process.pid,
                "heartbeat_at": time.time(),
            })
            while True:
                try:
                    return_code = process.wait(timeout=10)
                    break
                except subprocess.TimeoutExpired:
                    _persist_job(job_id, {"heartbeat_at": time.time()})

        report = json.loads(report_path.read_text(encoding="utf-8"))
        report_status = report.get("status")
        if (
            report_status not in {"completed", "completed_with_errors"}
            or (
                return_code != 0
                and report_status != "completed_with_errors"
            )
        ):
            with log_path.open("rb") as log:
                log.seek(max(0, log.seek(0, os.SEEK_END) - 4096))
                detail = log.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                detail[-1000:] or f"OCR thoat voi ma {return_code}"
            )

        _persist_job(job_id, {
            "status": report_status,
            "finished_at": time.time(),
            "heartbeat_at": time.time(),
            "worker_pid": None,
            "error": None,
        })
    except Exception as exc:
        try:
            _write_report_outcome(report_path, "failed", str(exc), input_dir)
        except OSError:
            logging.exception("Khong ghi duoc loi vao bao cao %s", report_path)
        _persist_job(job_id, {
            "status": "failed",
            "error": str(exc),
            "finished_at": time.time(),
            "heartbeat_at": time.time(),
            "worker_pid": None,
        })
        logging.exception("OCR job %s failed", job_id)


class VanBanHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PROJECT_ROOT), **kwargs)

    def send_json(self, value: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path == "/api/health":
            with jobs_lock:
                active_jobs = sum(
                    job.get("status") == "running"
                    for job in jobs.values()
                )
            self.send_json({"status": "ok", "active_jobs": active_jobs})
            return

        if path == "/api/update/status":
            query = urlparse(self.path).query
            force = "force=1" in query or "force=true" in query.lower()
            self.send_json(_check_update_cached(force=force))
            return

        if path == "/api/report":
            self.send_json(_merged_completed_report())
            return

        if path == "/api/document":
            requested = parse_qs(urlparse(self.path).query).get("source", [""])[0]
            try:
                entries = _merged_completed_report().get("files", [])
                approved = next((entry for entry in entries if isinstance(entry, dict) and str(entry.get("source_path") or "") == requested), None)
                if not approved or not requested:
                    self.send_json({"error": "Không tìm thấy tệp gốc trong báo cáo hiện tại."}, HTTPStatus.NOT_FOUND)
                    return
                source = Path(requested).resolve(strict=True)
                if not source.is_file():
                    raise FileNotFoundError
                payload = source.read_bytes()
                mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Content-Disposition", f"inline; filename*=UTF-8''{quote(source.name)}")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(payload)
            except (OSError, ValueError, json.JSONDecodeError):
                self.send_json({"error": "Không mở được tệp gốc."}, HTTPStatus.NOT_FOUND)
            return

        if path.startswith("/api/status/"):
            job_id = path.rsplit("/", 1)[-1]
            with jobs_lock:
                job = jobs.get(job_id)
            if not job:
                job = _recover_job(job_id)
            if not job:
                self.send_json({"error": "Khong tim thay tien trinh."}, HTTPStatus.NOT_FOUND)
                return
            self.send_json(report_json(job_id))
            return

        if path == "/":
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/index/")
            self.end_headers()
            return

        index_root = (PROJECT_ROOT / "index").resolve()
        try:
            resolved_static = (PROJECT_ROOT / path.lstrip("/\\")).resolve()
            allowed_static = (
                (path == "/index" or path.startswith("/index/"))
                and (
                    resolved_static == index_root
                    or resolved_static.is_relative_to(index_root)
                )
            )
        except (OSError, ValueError):
            allowed_static = False
        if not allowed_static:
            self.send_json(
                {"error": "Truy cập không được phép."},
                HTTPStatus.FORBIDDEN,
            )
            return

        super().do_GET()

    def do_POST(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path.startswith("/api/resume/"):
            previous_id = path.rsplit("/", 1)[-1]
            with jobs_lock:
                previous_job = jobs.get(previous_id)
            if not previous_job:
                previous_job = _recover_job(previous_id)
            if not previous_job:
                self.send_json(
                    {"error": "Không tìm thấy lô xử lý cần tiếp tục."},
                    HTTPStatus.NOT_FOUND,
                )
                return
            if previous_job.get("status") == "running":
                self.send_json(
                    {"error": "Lô này vẫn đang chạy.", "job_id": previous_id},
                    HTTPStatus.CONFLICT,
                )
                return
            if previous_job.get("status") in {"completed", "completed_with_errors"}:
                self.send_json(
                    {"error": "Lô này đã hoàn tất.", "job_id": previous_id},
                    HTTPStatus.CONFLICT,
                )
                return

            input_dir = Path(str(previous_job.get("input_dir") or "")).resolve()
            upload_root = input_dir.parent
            if (
                input_dir.name != "input"
                or upload_root.parent != PROJECT_ROOT
                or not upload_root.name.startswith("vanban_upload_")
                or not input_dir.is_dir()
            ):
                self.send_json(
                    {"error": "Không tìm thấy thư mục nguồn để tiếp tục."},
                    HTTPStatus.NOT_FOUND,
                )
                return
            uploaded_files = int(previous_job.get("uploaded_files") or sum(
                path.is_file() for path in input_dir.rglob("*")
            ))
            job_id = uuid.uuid4().hex
            _create_ocr_job(job_id, input_dir, uploaded_files)
            self.send_json({
                "job_id": job_id,
                "uploaded_files": uploaded_files,
                "resumed_from": previous_id,
            })
            return

        if path == "/api/open-document":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(min(length, 16384)).decode("utf-8"))
                requested = str(body.get("source") or "")
                entries = _merged_completed_report().get("files", [])
                approved = any(isinstance(entry, dict) and str(entry.get("source_path") or "") == requested for entry in entries)
                source = Path(requested).resolve(strict=True)
                if not approved or not source.is_file():
                    raise FileNotFoundError
                if sys.platform != "win32":
                    raise OSError("Mở trực tiếp chỉ được hỗ trợ trên Windows.")
                os.startfile(str(source))
                self.send_json({"status": "opened"})
            except (OSError, ValueError, json.JSONDecodeError, AttributeError):
                self.send_json({"error": "Không thể mở tệp gốc trên máy tính."}, HTTPStatus.NOT_FOUND)
            return

        if path == "/api/update/install":
            with jobs_lock:
                active_jobs = sum(
                    job.get("status") == "running"
                    for job in jobs.values()
                )
            if active_jobs:
                self.send_json(
                    {
                        "error": "Đang có tác vụ OCR chạy. Vui lòng đợi hoàn tất trước khi cập nhật.",
                        "active_jobs": active_jobs,
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            try:
                result = _run_client_updater("update")
            except Exception as exc:
                self.send_json(
                    {"status": "UPDATE_FAILED", "error": str(exc)},
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                )
                return
            if result.get("status") == "UPDATE_FAILED":
                self.send_json(result, HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            with update_cache_lock:
                update_cache["checked_at"] = 0.0
                update_cache["payload"] = None
            restarting = result.get("status") == "UPDATED"
            payload = {**result, "restarting": restarting}
            self.send_json(payload, HTTPStatus.OK)
            if restarting:
                threading.Thread(
                    target=_restart_server_later,
                    args=(self.server,),
                    daemon=True,
                ).start()
            return

        if path == "/api/shutdown":
            expected_token = os.environ.get("VANBAN_AI_CONTROL_TOKEN", "")
            supplied_token = self.headers.get("X-VANBAN-AI-Control", "")
            if not expected_token or not hmac.compare_digest(
                expected_token, supplied_token
            ):
                self.send_json(
                    {"error": "Không được phép dừng máy chủ."},
                    HTTPStatus.FORBIDDEN,
                )
                return
            with jobs_lock:
                active_jobs = sum(
                    job.get("status") == "running"
                    for job in jobs.values()
                )
            if active_jobs:
                self.send_json(
                    {
                        "error": "Không thể dừng khi OCR đang chạy.",
                        "active_jobs": active_jobs,
                    },
                    HTTPStatus.CONFLICT,
                )
                return
            self.send_json(
                {"status": "shutting_down"},
                HTTPStatus.ACCEPTED,
            )
            threading.Thread(
                target=self.server.shutdown,
                daemon=True,
            ).start()
            return

        if path == "/api/run-existing":
            job_id = uuid.uuid4().hex
            input_dir = PROJECT_ROOT / "ThuMucVanBan"
            if not input_dir.is_dir():
                self.send_json({"error": "Khong tim thay thu muc ThuMucVanBan."}, HTTPStatus.BAD_REQUEST)
                return
            existing_files = sum(p.is_file() for p in input_dir.rglob("*"))
            _create_ocr_job(job_id, input_dir, existing_files)
            self.send_json({"job_id": job_id, "uploaded_files": existing_files})
            return

        if path == "/api/upload":
            form = cgi.FieldStorage(
                fp=self.rfile,
                headers=self.headers,
                environ={
                    "REQUEST_METHOD": "POST",
                    "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                    "CONTENT_LENGTH": self.headers.get("Content-Length", "0"),
                },
            )
            fields = form["files"] if "files" in form else []
            if not isinstance(fields, list):
                fields = [fields]
            expected_files = form.getfirst("expected_files")
            try:
                expected_files = (
                    int(expected_files) if expected_files is not None else None
                )
            except (TypeError, ValueError):
                self.send_json(
                    {"error": "Số tệp gửi lên không hợp lệ."},
                    HTTPStatus.BAD_REQUEST,
                )
                return

            upload_root = Path(tempfile.mkdtemp(prefix="vanban_upload_", dir=str(PROJECT_ROOT)))
            input_dir = upload_root / "input"
            input_dir.mkdir(parents=True, exist_ok=True)
            saved = 0
            try:
                for field in fields:
                    if not getattr(field, "filename", None):
                        continue
                    relative = safe_relative_name(field.filename)
                    target = input_dir / relative
                    if target.exists():
                        raise ValueError(
                            f"Đường dẫn tệp bị trùng khi tải lên: {relative}"
                        )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("wb") as handle:
                        shutil.copyfileobj(field.file, handle)
                    saved += 1
                if not saved:
                    shutil.rmtree(upload_root)
                    self.send_json({"error": "Khong co tep duoc tai len."}, HTTPStatus.BAD_REQUEST)
                    return
                discovered = sum(
                    path.is_file() for path in input_dir.rglob("*")
                )
                if discovered != saved or (
                    expected_files is not None and saved != expected_files
                ):
                    raise ValueError(
                        "Số tệp lưu được không khớp số tệp đã chọn "
                        f"(đã chọn {expected_files if expected_files is not None else saved}, "
                        f"đã nhận {saved}, đã quét thấy {discovered})."
                    )
                job_id = uuid.uuid4().hex
                _create_ocr_job(job_id, input_dir, saved)
                self.send_json({"job_id": job_id, "uploaded_files": saved})
            except Exception as exc:
                shutil.rmtree(upload_root, ignore_errors=True)
                status = (
                    HTTPStatus.BAD_REQUEST
                    if isinstance(exc, ValueError)
                    else HTTPStatus.INTERNAL_SERVER_ERROR
                )
                self.send_json({"error": str(exc)}, status)
            return

        self.send_json({"error": "Duong dan khong ton tai."}, HTTPStatus.NOT_FOUND)


if __name__ == "__main__":
    port = int(os.environ.get("VANBAN_AI_PORT", "8765"))
    server = None
    for attempt in range(12):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), VanBanHandler)
            break
        except OSError:
            if attempt == 11:
                logging.exception("Khong khoi dong duoc may chu tai 127.0.0.1:%s", port)
                raise
            time.sleep(0.35)
    logging.info("May chu VANBAN_AI san sang tai http://127.0.0.1:%s", port)
    print(f"VANBAN_AI giao dien: http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logging.info("May chu VANBAN_AI da dung boi nguoi dung")
        pass
    finally:
        server.server_close()
