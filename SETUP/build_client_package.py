from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_TEMPLATE = Path(__file__).resolve().parent / "client_package"
DEFAULT_PACKAGE_DIR = PROJECT_ROOT / "GÓI CÀI ĐẶT MÁY KHÁCH"
DEFAULT_ARCHIVE_DIR = PROJECT_ROOT / "dist-client"
REPOSITORY = "Capser-1105/VANBAN_AI"
UPDATE_ARCHIVE_NAME = "VANBAN_AI-client-update.zip"
UPDATE_CHECKSUM_NAME = f"{UPDATE_ARCHIVE_NAME}.sha256"
PACKAGE_ARCHIVE_NAME = "CAI_DAT_AU.zip"
PACKAGE_MANIFEST_NAME = "PACKAGE_MANIFEST.json"
RELEASE_MANIFEST_NAME = "release_manifest.json"
APPLICATION_FILES = ("OCR.py", "app_server.py")
APPLICATION_DIRECTORIES = (
    "administrative_units",
    "assets",
    "index",
    "models",
)
EXCLUDED_NAMES = {
    ".git",
    ".hg",
    ".svn",
    ".cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "cache",
    "caches",
    "ket_qua",
    "results",
    "thumucvanban",
}
EXCLUDED_SUFFIXES = {".db", ".log", ".pyc", ".pyo", ".tmp"}
PRIVATE_CONFIG_PATTERN = re.compile(
    r"(?im)^\s*(?:api[_-]?key|access[_-]?token|password|secret)\s*:\s*"
    r"[^#\r\n]*\S"
)
USER_PATH_PATTERN = re.compile(r"(?i)(?:[A-Z]:\\Users\\[^\\\s]+|/Users/[^/\s]+)")


def _validate_version(value: str) -> str:
    value = value.strip().removeprefix("client-").removeprefix("v")
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", value):
        raise ValueError(f"Version must be numeric, such as 1.0.0: {value!r}")
    return value


def _excluded(relative_path: Path) -> bool:
    parts = relative_path.parts
    for part in parts:
        folded = part.casefold()
        if (
            folded in EXCLUDED_NAMES
            or folded.startswith(".venv")
            or folded.startswith("vanban_upload_")
            or folded in {".env", ".env.local", "thumbs.db", ".ds_store"}
        ):
            return True
    if relative_path.suffix.casefold() in EXCLUDED_SUFFIXES:
        return True
    if relative_path.name.casefold() in {
        "server.log",
        "setup.log",
        "ocr_test_results_layout.json",
        "ocr_test_results_layout.csv",
    }:
        return True
    return False


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def _copy_tree(source_root: Path, relative_directory: str, destination_root: Path) -> None:
    source = source_root / relative_directory
    if not source.is_dir():
        raise FileNotFoundError(f"Required application directory is missing: {source}")
    for item in source.rglob("*"):
        relative = item.relative_to(source_root)
        if _excluded(relative):
            continue
        if item.is_symlink():
            raise ValueError(f"Application payload must not contain symlinks: {relative}")
        if item.is_file():
            _copy_file(item, destination_root / relative)


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _copy_runtime_payload(source_root: Path, payload_root: Path) -> list[str]:
    for filename in APPLICATION_FILES:
        source = source_root / filename
        if not source.is_file():
            raise FileNotFoundError(f"Required application file is missing: {source}")
        _copy_file(source, payload_root / filename)
    for directory in APPLICATION_DIRECTORIES:
        _copy_tree(source_root, directory, payload_root)

    config_source = source_root / "config.yaml.example"
    if not config_source.is_file():
        config_source = source_root / "config.yaml"
    if not config_source.is_file():
        raise FileNotFoundError(
            "Required application configuration is missing: "
            f"{source_root / 'config.yaml.example'}"
        )
    config_text = config_source.read_text(encoding="utf-8-sig")
    if PRIVATE_CONFIG_PATTERN.search(config_text) or USER_PATH_PATTERN.search(config_text):
        raise ValueError(
            "The application config contains a credential or user-specific absolute path; "
            "remove it or create a safe distributable config before building."
        )
    (payload_root / "config.yaml.example").write_text(
        config_text,
        encoding="utf-8",
    )

    for required_model in (
        Path("models/paddleocr/PP-DocLayout_plus-L_infer/inference.pdiparams"),
        Path("models/paddleocr/PP-OCRv5_mobile_det/inference.pdiparams"),
        Path("models/paddleocr/latin_PP-OCRv5_mobile_rec/inference.pdiparams"),
        Path("models/vietocr/vgg_seq2seq.pth"),
    ):
        if not (payload_root / required_model).is_file():
            raise FileNotFoundError(
                f"Required OCR model is missing from package: {required_model}"
            )
    return sorted(
        path.relative_to(payload_root).as_posix()
        for path in payload_root.rglob("*")
        if path.is_file()
    )


def _write_release_archive(
    payload_root: Path,
    updater_source: Path,
    version: str,
    archive_path: Path,
) -> dict:
    release_root = archive_path.parent / f".{archive_path.stem}-stage"
    if release_root.exists():
        raise FileExistsError(f"Release staging directory already exists: {release_root}")
    release_root.mkdir(parents=True)
    try:
        for source in payload_root.rglob("*"):
            if source.is_file():
                relative = source.relative_to(payload_root)
                _copy_file(source, release_root / relative)
        _copy_file(updater_source, release_root / "client_updater.py")
        _write_json(release_root / "client_version.json", {
            "version": version,
            "repository": REPOSITORY,
        })

        files = []
        for source in sorted(
            path for path in release_root.rglob("*") if path.is_file()
        ):
            relative = source.relative_to(release_root).as_posix()
            files.append({
                "path": relative,
                "size": source.stat().st_size,
                "sha256": _sha256_file(source),
            })
        manifest = {
            "version": version,
            "repository": REPOSITORY,
            "files": files,
        }
        _write_json(release_root / RELEASE_MANIFEST_NAME, manifest)

        archive_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(
            archive_path,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
        ) as archive:
            for source in sorted(
                path for path in release_root.rglob("*") if path.is_file()
            ):
                relative = source.relative_to(release_root).as_posix()
                archive.write(source, relative)
        checksum = _sha256_file(archive_path)
        archive_path.with_name(UPDATE_CHECKSUM_NAME).write_text(
            f"{checksum}  {UPDATE_ARCHIVE_NAME}\n",
            encoding="ascii",
        )
        return manifest
    finally:
        shutil.rmtree(release_root)


def _write_package_archive(package_root: Path, archive_path: Path) -> None:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        archive_path,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
    ) as archive:
        for source in sorted(path for path in package_root.rglob("*") if path.is_file()):
            if source.name == PACKAGE_MANIFEST_NAME:
                continue
            relative = source.relative_to(package_root).as_posix()
            archive.write(source, relative)


def _remove_previous_generated_files(package_root: Path) -> None:
    if not package_root.exists():
        return
    manifest_path = package_root / PACKAGE_MANIFEST_NAME
    if not manifest_path.is_file():
        raise FileExistsError(
            f"Refusing to overwrite an untracked folder: {package_root}"
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for relative in manifest.get("files", []):
        if not isinstance(relative, str) or "\\" in relative:
            raise ValueError("Existing client package manifest contains an unsafe path.")
        path = PurePosixPath(relative)
        if (
            path.is_absolute()
            or not path.parts
            or ":" in path.parts[0]
            or any(part in {"", ".", ".."} for part in path.parts)
        ):
            raise ValueError("Existing client package manifest contains an unsafe path.")
        target = package_root.joinpath(*path.parts)
        try:
            target.resolve().relative_to(package_root.resolve())
        except ValueError as exc:
            raise ValueError(
                "Existing client package manifest points outside its folder."
            ) from exc
        if target.is_file():
            target.unlink()
    manifest_path.unlink(missing_ok=True)


def build_client_package(
    source_root: Path,
    package_root: Path,
    archive_directory: Path,
    version: str,
) -> dict:
    source_root = source_root.resolve()
    package_root = package_root.resolve()
    archive_directory = archive_directory.resolve()
    version = _validate_version(version)
    if package_root == source_root or package_root in source_root.parents:
        raise ValueError("The package output must not contain the source project.")

    package_root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".vanban-ai-client-package-",
        dir=str(package_root.parent),
    ) as temporary_directory:
        stage = Path(temporary_directory) / "package"
        stage.mkdir()
        payload_root = stage / "payload"
        payload_root.mkdir()
        payload_files = _copy_runtime_payload(source_root, payload_root)

        for filename in (
            "CAI_DAT_AU.bat",
            "CAI_DAT_AU.ps1",
            "HUONG_DAN.txt",
            "client_updater.py",
        ):
            source = PACKAGE_TEMPLATE / filename
            if not source.is_file():
                raise FileNotFoundError(f"Client installer source is missing: {source}")
            _copy_file(source, stage / filename)
        launcher_source = PACKAGE_TEMPLATE / "desktop_launcher.py"
        if not launcher_source.is_file():
            raise FileNotFoundError(f"Client launcher source is missing: {launcher_source}")
        _copy_file(launcher_source, stage / "client_launcher.py")
        requirements = source_root / "SETUP" / "requirements-windows.txt"
        if not requirements.is_file():
            raise FileNotFoundError(f"Windows requirements are missing: {requirements}")
        _copy_file(requirements, stage / "requirements-windows.txt")
        _write_json(stage / "client_version.json", {
            "version": version,
            "repository": REPOSITORY,
        })
        package_manifest = {
            "version": version,
            "repository": REPOSITORY,
            "payload_files": payload_files,
            "files": sorted(
                path.relative_to(stage).as_posix()
                for path in stage.rglob("*")
                if path.is_file()
            ),
        }
        _write_json(stage / PACKAGE_MANIFEST_NAME, package_manifest)

        release_archive = archive_directory / UPDATE_ARCHIVE_NAME
        archive_directory.mkdir(parents=True, exist_ok=True)
        _write_release_archive(
            payload_root,
            PACKAGE_TEMPLATE / "client_updater.py",
            version,
            release_archive,
        )
        package_archive = archive_directory / PACKAGE_ARCHIVE_NAME
        _write_package_archive(stage, package_archive)

        _remove_previous_generated_files(package_root)
        for source in stage.rglob("*"):
            if source.is_file():
                _copy_file(source, package_root / source.relative_to(stage))

    return {
        "version": version,
        "package_directory": str(package_root),
        "installer_archive": str(archive_directory / PACKAGE_ARCHIVE_NAME),
        "update_archive": str(archive_directory / UPDATE_ARCHIVE_NAME),
        "update_sha256": str(
            archive_directory / UPDATE_CHECKSUM_NAME
        ),
        "payload_file_count": len(payload_files),
        "payload_size_bytes": sum(
            path.stat().st_size for path in package_root.joinpath("payload").rglob("*")
            if path.is_file()
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a clean Windows VANBAN AI client install and update package."
    )
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--source-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_PACKAGE_DIR)
    parser.add_argument("--archive-dir", type=Path, default=DEFAULT_ARCHIVE_DIR)
    args = parser.parse_args(argv)
    result = build_client_package(
        args.source_root,
        args.output_dir,
        args.archive_dir,
        args.version,
    )
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
