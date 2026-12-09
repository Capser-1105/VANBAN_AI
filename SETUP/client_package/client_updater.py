from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath


REPOSITORY = "Capser-1105/VANBAN_AI"
RELEASES_API = f"https://api.github.com/repos/{REPOSITORY}/releases"
TAGS_API = f"https://api.github.com/repos/{REPOSITORY}/tags"
UPDATE_ARCHIVE = "VANBAN_AI-client-update.zip"
UPDATE_CHECKSUM = f"{UPDATE_ARCHIVE}.sha256"
MAX_ARCHIVE_BYTES = 1_500_000_000
MAX_UNPACKED_BYTES = 1_000_000_000
MAX_FILE_COUNT = 20_000
RELEASES_PER_PAGE = 100
MAX_RELEASE_PAGES = 20
CLIENT_VERSION_FILE = Path(__file__).resolve().with_name("client_version.json")
RESERVED_ROOTS = {
    ".venv",
    ".vanban_ai_ocr_cache",
    "config.yaml",
    "ket_qua",
    "server.log",
    "setup.log",
    "thumucvanban",
}


def _data_root() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "VANBAN_AI"
    return Path.home() / ".vanban_ai"


def _configure_logging() -> None:
    log_path = _data_root() / "update.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=log_path,
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
            encoding="utf-8",
        )
    except OSError:
        logging.basicConfig(level=logging.INFO)


def parse_version(value: str) -> tuple[int, ...]:
    match = re.fullmatch(r"(?:client-)?v?(\d+(?:\.\d+){1,3})", str(value).strip())
    if not match:
        raise ValueError(f"Phiên bản không hợp lệ: {value!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def _version_key(value: str) -> tuple[int, int, int, int]:
    parts = parse_version(value)
    return (parts + (0, 0, 0, 0))[:4]


def _latest_stable_release(releases: list) -> dict | None:
    latest = None
    latest_key = None
    for release in releases:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        tag = str(release.get("tag_name") or "")
        try:
            version_key = _version_key(tag)
        except ValueError:
            logging.warning("Bỏ qua release có tag không phải phiên bản: %s", tag)
            continue
        published_at = str(release.get("published_at") or "")
        latest_published_at = str((latest or {}).get("published_at") or "")
        if (
            latest is None
            or version_key > latest_key
            or (version_key == latest_key and published_at > latest_published_at)
        ):
            latest = release
            latest_key = version_key
    return latest


def _fetch_latest_stable_release() -> dict | None:
    latest = None
    latest_key = None
    for page in range(1, MAX_RELEASE_PAGES + 1):
        url = f"{RELEASES_API}?per_page={RELEASES_PER_PAGE}&page={page}"
        with _request(url) as response:
            releases = json.load(response)
        if not isinstance(releases, list):
            raise ValueError("Danh sách GitHub Releases không đúng định dạng.")
        page_latest = _latest_stable_release(releases)
        if page_latest is not None:
            page_key = _version_key(str(page_latest["tag_name"]))
            published_at = str(page_latest.get("published_at") or "")
            latest_published_at = str((latest or {}).get("published_at") or "")
            if (
                latest is None
                or page_key > latest_key
                or (page_key == latest_key and published_at > latest_published_at)
            ):
                latest = page_latest
                latest_key = page_key
        if len(releases) < RELEASES_PER_PAGE:
            return latest
    raise ValueError(
        "Quá nhiều GitHub Releases để xác định phiên bản mới nhất an toàn."
    )


def _fetch_latest_version_tag() -> str | None:
    latest = None
    latest_key = None
    for page in range(1, MAX_RELEASE_PAGES + 1):
        url = f"{TAGS_API}?per_page={RELEASES_PER_PAGE}&page={page}"
        with _request(url) as response:
            tags = json.load(response)
        if not isinstance(tags, list):
            raise ValueError("Danh sách GitHub tags không đúng định dạng.")
        for item in tags:
            if not isinstance(item, dict):
                continue
            tag = str(item.get("name") or "")
            try:
                key = _version_key(tag)
            except ValueError:
                continue
            if latest is None or key > latest_key:
                latest, latest_key = tag, key
        if len(tags) < RELEASES_PER_PAGE:
            return latest
    raise ValueError("Quá nhiều GitHub tags để xác định phiên bản mới nhất an toàn.")


def _require_newer_version(version: str, latest_version: str | None) -> str:
    normalized = ".".join(str(part) for part in parse_version(version))
    if latest_version is not None and _version_key(normalized) <= _version_key(latest_version):
        raise ValueError(
            f"Phiên bản phát hành {normalized} phải lớn hơn bản ổn định mới nhất "
            f"{latest_version}."
        )
    return normalized


def next_release_version(client_version: str | None = None) -> dict:
    if client_version is None:
        client_payload = json.loads(CLIENT_VERSION_FILE.read_text(encoding="utf-8"))
        client_version = str(client_payload["version"])

    latest_release = _fetch_latest_stable_release()
    latest_release_tag = str(latest_release.get("tag_name") or "") if latest_release else None
    latest_git_tag = _fetch_latest_version_tag()
    candidates = [client_version]
    if latest_release_tag:
        candidates.append(latest_release_tag)
    if latest_git_tag:
        candidates.append(latest_git_tag)
    base_version = max(candidates, key=_version_key)

    parts = list(parse_version(base_version))
    while len(parts) < 3:
        parts.append(0)
    parts = parts[:3]
    parts[2] += 1
    next_version = ".".join(str(part) for part in parts)
    _require_newer_version(next_version, latest_release_tag)
    return {
        "version": next_version,
        "base_version": ".".join(str(part) for part in parse_version(base_version)),
        "latest_version": (
            ".".join(str(part) for part in parse_version(latest_release_tag))
            if latest_release_tag else None
        ),
        "latest_tag_version": (
            ".".join(str(part) for part in parse_version(latest_git_tag))
            if latest_git_tag else None
        ),
    }


def validate_release_version(version: str) -> dict:
    latest_release = _fetch_latest_stable_release()
    latest_tag = str(latest_release.get("tag_name") or "") if latest_release else None
    normalized = _require_newer_version(version, latest_tag)
    return {
        "status": "VERSION_VALID",
        "version": normalized,
        "latest_version": (
            ".".join(str(part) for part in parse_version(latest_tag))
            if latest_tag else None
        ),
    }


def _safe_update_path(value: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise ValueError("Đường dẫn trong gói cập nhật không hợp lệ.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"Đường dẫn cập nhật vượt phạm vi: {value!r}")
    if not path.parts:
        raise ValueError("Đường dẫn cập nhật rỗng.")
    root = path.parts[0].casefold()
    if (
        root in RESERVED_ROOTS
        or root.startswith(".venv")
        or root.startswith("vanban_upload_")
        or root in {".env", ".git", "results", "outputs"}
    ):
        raise ValueError(f"Gói cập nhật không được thay đổi dữ liệu cục bộ: {value}")
    if path.name.casefold() in {".env", ".env.local"}:
        raise ValueError(f"Gói cập nhật không được chứa bí mật cục bộ: {value}")
    return path.as_posix()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_release_archive(
    archive_path: Path,
    staging_root: Path,
    expected_version: str,
) -> dict:
    expected_tuple = parse_version(expected_version)
    with zipfile.ZipFile(archive_path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILE_COUNT:
            raise ValueError("Gói cập nhật có quá nhiều tệp.")
        files_by_name = {}
        unpacked_size = 0
        for info in infos:
            if info.is_dir():
                continue
            safe_name = _safe_update_path(info.filename)
            if safe_name in files_by_name:
                raise ValueError(f"Gói cập nhật có tệp trùng: {safe_name}")
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ValueError(f"Gói cập nhật không được chứa liên kết: {safe_name}")
            unpacked_size += info.file_size
            if unpacked_size > MAX_UNPACKED_BYTES:
                raise ValueError("Gói cập nhật vượt giới hạn kích thước giải nén.")
            files_by_name[safe_name] = info

        manifest_info = files_by_name.get("release_manifest.json")
        if not manifest_info or manifest_info.file_size > 2_000_000:
            raise ValueError("Gói cập nhật thiếu manifest hợp lệ.")
        manifest = json.loads(archive.read(manifest_info).decode("utf-8"))
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
            raise ValueError("Manifest cập nhật không đúng định dạng.")
        if parse_version(str(manifest.get("version") or "")) != expected_tuple:
            raise ValueError("Phiên bản manifest không khớp bản phát hành.")

        expected_files = {}
        for item in manifest["files"]:
            if not isinstance(item, dict):
                raise ValueError("Manifest chứa mục tệp không hợp lệ.")
            name = _safe_update_path(item.get("path"))
            digest = item.get("sha256")
            size = item.get("size")
            if (
                name == "release_manifest.json"
                or not isinstance(digest, str)
                or not re.fullmatch(r"[a-f0-9]{64}", digest)
                or not isinstance(size, int)
                or size < 0
            ):
                raise ValueError(f"Thông tin manifest không hợp lệ: {name}")
            if name in expected_files:
                raise ValueError(f"Manifest có tệp trùng: {name}")
            expected_files[name] = (digest, size)

        if not expected_files:
            raise ValueError("Bản cập nhật không có tệp ứng dụng.")
        actual_files = set(files_by_name) - {"release_manifest.json"}
        if actual_files != set(expected_files):
            raise ValueError("Danh sách tệp trong ZIP không khớp manifest.")

        for name, (digest, size) in expected_files.items():
            info = files_by_name[name]
            if info.file_size != size:
                raise ValueError(f"Kích thước tệp không khớp manifest: {name}")
            destination = staging_root.joinpath(*PurePosixPath(name).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            hasher = hashlib.sha256()
            written = 0
            with archive.open(info) as source, destination.open("wb") as target:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    written += len(chunk)
                    if written > size:
                        raise ValueError(f"Tệp cập nhật vượt kích thước khai báo: {name}")
                    hasher.update(chunk)
                    target.write(chunk)
            if written != size or hasher.hexdigest() != digest:
                raise ValueError(f"Kiểm tra SHA-256 thất bại: {name}")
    return manifest


def _release_asset(release: dict, name: str) -> str:
    for asset in release.get("assets", []):
        if isinstance(asset, dict) and asset.get("name") == name:
            url = asset.get("browser_download_url")
            if isinstance(url, str) and url.startswith("https://"):
                return url
    raise ValueError(f"Bản phát hành thiếu tài sản {name}.")


def _request(url: str, *, accept: str = "application/vnd.github+json"):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": accept,
            "User-Agent": "VANBAN-AI-Client-Updater",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    return urllib.request.urlopen(request, timeout=30)


def _download(url: str, destination: Path, maximum: int) -> int:
    written = 0
    with _request(url, accept="application/octet-stream") as response:
        length = response.headers.get("Content-Length")
        if length and int(length) > maximum:
            raise ValueError("Tệp tải cập nhật vượt giới hạn cho phép.")
        with destination.open("wb") as target:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > maximum:
                    raise ValueError("Tệp tải cập nhật vượt giới hạn cho phép.")
                target.write(chunk)
    if not written:
        raise ValueError("GitHub trả về gói cập nhật rỗng.")
    return written


def _read_installed_version(install_root: Path) -> tuple[str, tuple[int, ...]]:
    version_path = install_root / "client_version.json"
    payload = json.loads(version_path.read_text(encoding="utf-8"))
    version = str(payload["version"])
    return version, parse_version(version)


def check_for_update(install_root: Path) -> dict:
    install_root = install_root.resolve()
    current_version, current_tuple = _read_installed_version(install_root)
    latest_release = _fetch_latest_stable_release()
    if latest_release is None:
        return {
            "status": "UP_TO_DATE",
            "current_version": current_version,
            "latest_version": current_version,
        }

    latest_tag = str(latest_release.get("tag_name") or "")
    latest_version = ".".join(str(part) for part in parse_version(latest_tag))
    latest_key = _version_key(latest_tag)
    if latest_key <= current_tuple:
        return {
            "status": "UP_TO_DATE",
            "current_version": current_version,
            "latest_version": latest_version,
        }

    assets = {
        str(asset.get("name") or ""): asset
        for asset in latest_release.get("assets") or []
        if isinstance(asset, dict)
    }
    if UPDATE_ARCHIVE not in assets or UPDATE_CHECKSUM not in assets:
        return {
            "status": "RELEASE_NOT_READY",
            "current_version": current_version,
            "latest_version": latest_version,
            "message": f"Bản phát hành {latest_tag} chưa hoàn tất gói cập nhật.",
        }

    return {
        "status": "UPDATE_AVAILABLE",
        "current_version": current_version,
        "latest_version": latest_version,
        "release_name": str(latest_release.get("name") or latest_tag),
        "published_at": str(latest_release.get("published_at") or ""),
        "html_url": str(latest_release.get("html_url") or ""),
    }


def prepare_update(install_root: Path) -> dict:
    install_root = install_root.resolve()
    current_version, _ = _read_installed_version(install_root)
    current_key = _version_key(current_version)
    update_root = _data_root() / "updates"
    update_root.mkdir(parents=True, exist_ok=True)
    pending_archive = update_root / "pending.zip"
    pending_manifest = update_root / "pending.json"
    if pending_archive.is_file() != pending_manifest.is_file():
        pending_archive.unlink(missing_ok=True)
        pending_manifest.unlink(missing_ok=True)

    try:
        release = _fetch_latest_stable_release()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            logging.info("Chưa có GitHub Release; giữ nguyên phiên bản %s.", current_version)
            return {
                "status": "NO_RELEASE",
                "current_version": current_version,
                "message": "Chưa có bản phát hành mới trên GitHub.",
            }
        raise

    if release is None:
        logging.info("Chưa có GitHub Release ổn định; giữ nguyên phiên bản %s.", current_version)
        return {
            "status": "NO_RELEASE",
            "current_version": current_version,
            "message": "Chưa có bản phát hành ổn định trên GitHub.",
        }

    tag = str(release.get("tag_name") or "")
    latest_tuple = parse_version(tag)
    latest_version = ".".join(str(part) for part in latest_tuple)
    latest_key = _version_key(tag)
    if latest_key <= current_key:
        pending_archive.unlink(missing_ok=True)
        pending_manifest.unlink(missing_ok=True)
        return {
            "status": "UP_TO_DATE",
            "current_version": current_version,
            "latest_version": latest_version,
        }

    try:
        archive_url = _release_asset(release, UPDATE_ARCHIVE)
        checksum_url = _release_asset(release, UPDATE_CHECKSUM)
    except ValueError as exc:
        pending_archive.unlink(missing_ok=True)
        pending_manifest.unlink(missing_ok=True)
        logging.warning("Release %s chưa có đủ tài sản cập nhật.", tag)
        return {
            "status": "RELEASE_NOT_READY",
            "current_version": current_version,
            "latest_version": latest_version,
            "message": (
                f"Bản {latest_version} chưa có đủ tệp cập nhật trên GitHub. "
                "Hãy thử lại sau khi quy trình phát hành hoàn tất."
            ),
        }

    if pending_archive.is_file() and pending_manifest.is_file():
        try:
            pending = json.loads(pending_manifest.read_text(encoding="utf-8"))
            pending_version = str(pending.get("version") or "")
            pending_digest = str(pending.get("sha256") or "")
            if (
                _version_key(pending_version) == latest_key
                and re.fullmatch(r"[a-f0-9]{64}", pending_digest)
                and _sha256_file(pending_archive) == pending_digest
            ):
                return {
                    "status": "UPDATE_PREPARED",
                    "current_version": current_version,
                    "latest_version": latest_version,
                }
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            logging.warning("Bỏ qua gói cập nhật chờ bị lỗi hoặc đã cũ.")
        pending_archive.unlink(missing_ok=True)
        pending_manifest.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(
        prefix="vanban-ai-update-", dir=str(update_root)
    ) as temporary_directory:
        temporary = Path(temporary_directory)
        downloaded_archive = temporary / UPDATE_ARCHIVE
        downloaded_checksum = temporary / UPDATE_CHECKSUM
        _download(archive_url, downloaded_archive, MAX_ARCHIVE_BYTES)
        _download(checksum_url, downloaded_checksum, 4096)
        checksum_text = downloaded_checksum.read_text(encoding="ascii").strip()
        expected_digest = checksum_text.split()[0].lower() if checksum_text else ""
        if not re.fullmatch(r"[a-f0-9]{64}", expected_digest):
            raise ValueError("Tệp SHA-256 của bản phát hành không hợp lệ.")
        if _sha256_file(downloaded_archive) != expected_digest:
            raise ValueError("SHA-256 gói cập nhật không khớp.")
        with tempfile.TemporaryDirectory(
            prefix="vanban-ai-verify-", dir=str(update_root)
        ) as verification_directory:
            manifest = _read_release_archive(
                downloaded_archive,
                Path(verification_directory),
                latest_version,
            )
        if manifest.get("repository") != REPOSITORY:
            raise ValueError("Gói cập nhật không thuộc repository VANBAN AI.")
        os.replace(downloaded_archive, pending_archive)
        pending_payload = {
            "version": latest_version,
            "sha256": expected_digest,
        }
        temporary_manifest = pending_manifest.with_suffix(".json.tmp")
        temporary_manifest.write_text(
            json.dumps(pending_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temporary_manifest, pending_manifest)

    logging.info("Đã tải và kiểm tra bản cập nhật %s.", latest_version)
    return {
        "status": "UPDATE_PREPARED",
        "current_version": current_version,
        "latest_version": latest_version,
    }


def install_pending_update(install_root: Path) -> dict:
    install_root = install_root.resolve()
    update_root = _data_root() / "updates"
    pending_archive = update_root / "pending.zip"
    pending_manifest = update_root / "pending.json"
    if not pending_archive.is_file() or not pending_manifest.is_file():
        return {"status": "NO_PENDING_UPDATE"}

    pending = json.loads(pending_manifest.read_text(encoding="utf-8"))
    version = str(pending.get("version") or "")
    current_version, current_tuple = _read_installed_version(install_root)
    if _version_key(version) <= _version_key(current_version):
        pending_archive.unlink(missing_ok=True)
        pending_manifest.unlink(missing_ok=True)
        return {"status": "UP_TO_DATE", "current_version": current_version}
    if _sha256_file(pending_archive) != pending.get("sha256"):
        raise ValueError("Gói cập nhật chờ cài đã thay đổi sau khi tải.")

    with tempfile.TemporaryDirectory(
        prefix="vanban-ai-apply-", dir=str(update_root)
    ) as temporary_directory:
        staging_root = Path(temporary_directory) / "staging"
        staging_root.mkdir()
        release = _read_release_archive(pending_archive, staging_root, version)
        if release.get("repository") != REPOSITORY:
            raise ValueError("Gói cập nhật không thuộc repository VANBAN AI.")

        backup_root = Path(temporary_directory) / "backup"
        changed = []
        try:
            for item in release["files"]:
                relative = _safe_update_path(item["path"])
                source = staging_root.joinpath(*PurePosixPath(relative).parts)
                target = install_root.joinpath(*PurePosixPath(relative).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                backup = backup_root.joinpath(*PurePosixPath(relative).parts)
                existed = target.is_file()
                if existed:
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, backup)
                changed.append((target, backup, existed))
                temporary_target = target.with_name(
                    target.name + f".{os.getpid()}.update"
                )
                shutil.copyfile(source, temporary_target)
                os.replace(temporary_target, target)
        except Exception:
            for target, backup, existed in reversed(changed):
                if existed and backup.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(backup, target)
                elif target.is_file():
                    target.unlink()
            raise

    pending_archive.unlink(missing_ok=True)
    pending_manifest.unlink(missing_ok=True)
    logging.info("Đã cài bản cập nhật %s thay cho %s.", version, current_version)
    return {
        "status": "UPDATED",
        "previous_version": current_version,
        "current_version": version,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VANBAN AI client updater.")
    parser.add_argument("--install-root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--version")
    parser.add_argument(
        "action",
        choices=(
            "check",
            "prepare",
            "install-pending",
            "update",
            "validate-release-version",
            "next-release-version",
        ),
        help="Check/apply updates, validate a release version, or calculate the next patch version.",
    )
    args = parser.parse_args(argv)
    _configure_logging()
    try:
        if args.action == "next-release-version":
            result = next_release_version()
            print(result["version"])
            return 0
        if args.action == "validate-release-version":
            if not args.version:
                parser.error("--version is required for validate-release-version.")
            result = validate_release_version(args.version)
        elif args.action == "check":
            result = check_for_update(args.install_root)
        elif args.action == "prepare":
            result = prepare_update(args.install_root)
        elif args.action == "install-pending":
            result = install_pending_update(args.install_root)
        else:
            result = prepare_update(args.install_root)
            if result["status"] == "UPDATE_PREPARED":
                result = install_pending_update(args.install_root)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError,
            urllib.error.URLError, zipfile.BadZipFile) as exc:
        logging.exception("Cập nhật VANBAN AI thất bại.")
        print(json.dumps({
            "status": "UPDATE_FAILED",
            "error": f"{type(exc).__name__}: {exc}",
        }, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
