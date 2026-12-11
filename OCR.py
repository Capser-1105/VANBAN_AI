"""Inspect document header/signature zones with bounded OCR and native-text paths.

When layout analysis is needed, the full page image is sent to layout
detection only, never to an OCR recognizer.
Clean native PDF and Office text can bypass rendering/OCR while remaining
clearly labeled in the report. Classified-file copies require --apply-copies;
source files are never renamed, moved, or overwritten. Successful OCR results
are cached locally by file content and configuration between runs.
"""

from __future__ import annotations

import argparse
import copy
import csv
from difflib import SequenceMatcher
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import shutil
import sys
import subprocess
import tempfile
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path

import yaml
from rapidfuzz import fuzz, process

PROJECT_ROOT = Path(__file__).resolve().parent


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


INPUT_DIR = PROJECT_ROOT / "ThuMucVanBan"
REPORT_PATH = PROJECT_ROOT / "ocr_test_results_layout.json"
CONFIG_PATH = PROJECT_ROOT / "config.yaml"
OCR_CACHE_ROOT = PROJECT_ROOT / ".vanban_ai_ocr_cache"
OCR_CACHE_VERSION = 1
CLASSIFICATION_CACHE_VERSION = 8
METADATA_OCR_VERSION = 3
_YAML_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _safe_yaml_load(contents):
    """Use libyaml's safe parser when available for larger organization catalogs."""
    return yaml.load(contents, Loader=_YAML_SAFE_LOADER)
LAYOUT_BLOCK_LIMIT = 10
DEFAULT_LAYOUT_MAX_PAGES = 3
LAYOUT_DPI = 180
MIN_INK_RATIO = 0.001
MAX_REGION_PIXELS = 3_000_000
IMAGE_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".jpe", ".jfif",
    ".tif", ".tiff", ".bmp", ".gif", ".webp", ".avif",
    ".heic", ".heif", ".ico",
})
SUPPORTED_EXTENSIONS = {
    ".pdf", ".docx", ".doc", ".xlsx", ".xlsm", ".xltx", ".xls",
    ".csv", ".tsv", ".pptx", ".ppt", ".odt", ".rtf", ".txt", ".md",
    ".html", ".htm",
} | IMAGE_EXTENSIONS
DOCUMENT_TYPE_LABELS = {
    "VAN BAN HOP NHAT": "VĂN BẢN HỢP NHẤT",
    "HOP DONG LAO DONG": "HỢP ĐỒNG LAO ĐỘNG",
    "HOP DONG": "HỢP ĐỒNG",
    "HIEN PHAP": "HIẾN PHÁP",
    "NGHI QUYET": "NGHỊ QUYẾT",
    "QUYET DINH": "QUYẾT ĐỊNH",
    "THONG TU": "THÔNG TƯ",
    "NGHI DINH": "NGHỊ ĐỊNH",
    "CHI THI": "CHỈ THỊ",
    "THONG BAO": "THÔNG BÁO",
    "HUONG DAN": "HƯỚNG DẪN",
    "KE HOACH": "KẾ HOẠCH",
    "BAO CAO": "BÁO CÁO",
    "CONG VAN": "CÔNG VĂN",
    "QUY CHE": "QUY CHẾ",
    "QUY DINH": "QUY ĐỊNH",
    "TO TRINH": "TỜ TRÌNH",
    "BIEN BAN": "BIÊN BẢN",
    "KET LUAN": "KẾT LUẬN",
    "PHUONG AN": "PHƯƠNG ÁN",
    "GIAY MOI": "GIẤY MỜI",
    "GIAY PHEP": "GIẤY PHÉP",
    "LENH": "LỆNH",
    "DIEU LE": "ĐIỀU LỆ",
}
_BASE_DOCUMENT_TYPE_LABELS = dict(DOCUMENT_TYPE_LABELS)
_LAYOUT_MODEL = None
_PADDLE_INSTANCES = {}
_PADDLE_GUARD = threading.RLock()
_VIETOCR_INSTANCES = {}
_VIETOCR_GUARD = threading.RLock()


def _configured_layout_max_pages(config: dict) -> int:
    try:
        configured = int(
            config.get("ocr_layout", {}).get(
                "max_pages", DEFAULT_LAYOUT_MAX_PAGES
            )
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("ocr_layout.max_pages must be an integer.") from exc
    # Multi-page documents always include page 1 and the final page; page 2 is
    # reserved for the cover-page fallback.
    return max(2, min(3, configured))


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFD", str(text or ""))
    text = "".join(
        character
        for character in text
        if unicodedata.category(character) != "Mn"
    )
    return text.replace("đ", "d").replace("Đ", "D").upper()


def _document_type_labels_from_config(config: dict) -> dict[str, str]:
    labels = dict(_BASE_DOCUMENT_TYPE_LABELS)
    ambiguous = set()
    for name, variants in (config.get("document_types") or {}).items():
        official = str(name or "").strip().upper()
        if not official:
            continue
        values = [name, *(variants if isinstance(variants, list) else [variants])]
        for value in values:
            term = str(value or "").strip()
            key = _normalize(term)
            if not key or key in {"VE VIEC"}:
                continue
            previous = labels.get(key)
            if previous and _normalize(previous) != _normalize(official):
                ambiguous.add(key)
            else:
                labels[key] = official
    for key in ambiguous:
        labels.pop(key, None)
    return labels


def _atomic_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(9):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 8:
                    raise
                time.sleep(min(0.05 * (2 ** attempt), 1.0))
    finally:
        temporary.unlink(missing_ok=True)


_CLASSIFICATION_CONFIG_KEYS = (
    "_administrative_hierarchy",
    "_administrative_unit_yaml_sources",
    "_apply_classification_copies",
    "organizations",
    "document_types",
    "organization",
    "classification",
    "output_dir",
    "filename_template",
)


def _ocr_cache_namespace(config: dict) -> str:
    cache_config = copy.deepcopy(config)
    for key in _CLASSIFICATION_CONFIG_KEYS:
        cache_config.pop(key, None)
    encoded = json.dumps(
        cache_config,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(
        f"{OCR_CACHE_VERSION}:{encoded}".encode("utf-8")
    ).hexdigest()


def _classification_cache_signature(config: dict) -> str:
    payload = {key: config.get(key) for key in _CLASSIFICATION_CONFIG_KEYS}
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(
        f"{CLASSIFICATION_CACHE_VERSION}:{encoded}".encode("utf-8")
    ).hexdigest()


def _ocr_cache_path(namespace: str, source_hash: str, source_path: Path) -> Path:
    source_identity = f"{source_path.suffix.casefold()}:{source_hash}"
    source_key = hashlib.sha256(source_identity.encode("utf-8")).hexdigest()
    return OCR_CACHE_ROOT / namespace / f"{source_key}.json"


def _load_cached_ocr_entry(
    cache_path: Path,
    source_hash: str,
    source_path: Path,
    relative_path: str,
    classification_mode: bool,
    classification_signature: str | None = None,
) -> dict | None:
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (UnicodeError, json.JSONDecodeError) as exc:
        print(
            f"CẢNH BÁO: Bỏ qua cache OCR hỏng {cache_path}: {exc}",
            file=sys.stderr,
        )
        return None

    entry = cached.get("entry") if isinstance(cached, dict) else None
    if (
        not isinstance(cached, dict)
        or cached.get("version") != OCR_CACHE_VERSION
        or cached.get("sha256") != source_hash
        or not isinstance(entry, dict)
        or entry.get("sha256") != source_hash
        or entry.get("ocr_status") not in {"processed", "skipped"}
        or not isinstance(entry.get("diagnostics"), dict)
        or not isinstance(entry["diagnostics"].get("layout_ocr"), dict)
    ):
        print(
            f"CẢNH BÁO: Bỏ qua cache OCR không hợp lệ {cache_path}; "
            "tệp sẽ được xử lý lại.",
            file=sys.stderr,
        )
        return None

    layout_report = entry["diagnostics"]["layout_ocr"]
    try:
        metadata_ocr_version = int(
            layout_report.get("metadata_ocr_version") or 0
        )
    except (TypeError, ValueError):
        metadata_ocr_version = 0
    if (
        metadata_ocr_version < METADATA_OCR_VERSION
        and _cached_ocr_metadata_recheck_needed(layout_report)
    ):
        print(
            f"CẬP NHẬT OCR siêu dữ liệu còn thiếu: {source_path.name}"
        )
        return None

    file_operation = entry.get("file_operation")
    file_operation_status = (
        file_operation.get("status") if isinstance(file_operation, dict) else None
    )
    if file_operation_status in {
        "copied",
        "already_copied",
        "copied_for_review",
        "already_copied_for_review",
    }:
        destination = Path(str(file_operation.get("destination_path") or ""))
        output_is_current = (
            destination.is_file()
            and _file_sha256(destination) == source_hash
        )
    else:
        output_is_current = file_operation_status in {"dry_run", "not_applied"}
    classification_cache_hit = (
        cached.get("classification_mode") is classification_mode
        and cached.get("classification_version")
        == CLASSIFICATION_CACHE_VERSION
        and cached.get("classification_signature")
        == classification_signature
        and entry.get("relative_path") == relative_path
        and isinstance(file_operation, dict)
        and output_is_current
        and isinstance(layout_report.get("temporary_classification"), dict)
    )
    result = copy.deepcopy(entry)
    result.update(
        status=result["ocr_status"],
        source_path=str(source_path),
        relative_path=relative_path,
        sha256=source_hash,
        ocr_cache_hit=True,
        classification_cache_hit=classification_cache_hit,
    )
    result.pop("error", None)
    return result


def _save_cached_ocr_entry(
    cache_path: Path,
    entry: dict,
    classification_mode: bool | None = None,
    classification_signature: str | None = None,
) -> None:
    if entry.get("ocr_status") not in {"processed", "skipped"}:
        return
    cached_entry = copy.deepcopy(entry)
    cached_entry.pop("ocr_cache_hit", None)
    cached_entry.pop("classification_cache_hit", None)
    cache_record = {
        "version": OCR_CACHE_VERSION,
        "sha256": entry["sha256"],
        "entry": cached_entry,
    }
    if classification_mode is not None:
        cache_record["classification_mode"] = classification_mode
        cache_record["classification_version"] = CLASSIFICATION_CACHE_VERSION
        cache_record["classification_signature"] = classification_signature
    _atomic_json(cache_path, cache_record)


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _discover_all_files(
    source: Path,
    output: Path | None,
    sorted_root: Path | None,
) -> list[Path]:
    source = source.resolve()
    if not source.is_dir():
        return []
    excluded = [
        path.resolve()
        for path in (output, sorted_root)
        if path is not None and _is_relative_to(path.resolve(), source)
    ]
    return sorted(
        (
            path
            for path in source.rglob("*")
            if path.is_file()
            and not any(
                _is_relative_to(path.resolve(), folder) for folder in excluded
            )
        ),
        key=lambda path: str(path).casefold(),
    )


def _discover_inputs(source: Path, output: Path | None, sorted_root: Path | None):
    return [
        path for path in _discover_all_files(source, output, sorted_root)
        if path.suffix.lower() in SUPPORTED_EXTENSIONS
    ]


def _merge_organization_catalog(config_path: Path, organizations: list) -> list:
    merged = []
    index = {}
    for organization in organizations:
        if (
            not isinstance(organization, dict)
            or not isinstance(organization.get("name"), str)
            or not organization["name"].strip()
        ):
            continue
        name = organization["name"].strip()
        existing = dict(organization)
        if not isinstance(existing.get("aliases"), list):
            existing["aliases"] = []
        index.setdefault(name, existing)
        if index[name] is existing:
            merged.append(existing)

    units_dir = config_path.parent / "administrative_units"
    if not units_dir.is_dir():
        return merged

    sources = sorted(
        (
            path for path in units_dir.iterdir()
            if path.is_file() and path.suffix.lower() in {".yaml", ".yml"}
        ),
        key=lambda path: path.name.casefold(),
    )
    for source in sources:
        try:
            data = _safe_yaml_load(
                source.read_text(encoding="utf-8-sig")
            ) or {}
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            print(f"[ocr_test] Không đọc được catalog {source.name}: {exc}")
            continue
        if not isinstance(data, dict):
            print(f"[ocr_test] Bỏ qua catalog không phải mapping: {source.name}")
            continue
        source_organizations = data.get("organizations", [])
        if not isinstance(source_organizations, list):
            print(
                "[ocr_test] Bỏ qua mục organizations không phải danh sách: "
                f"{source.name}"
            )
            continue
        for organization in source_organizations:
            if (
                not isinstance(organization, dict)
                or not isinstance(organization.get("name"), str)
                or not organization["name"].strip()
            ):
                continue
            name = organization["name"].strip()
            existing = index.get(name)
            if existing is None:
                existing = dict(organization)
                existing["name"] = name
                if not isinstance(existing.get("aliases"), list):
                    existing["aliases"] = []
                index[name] = existing
                merged.append(existing)
            provisional_aliases = organization.get("provisional_aliases", [])
            if isinstance(provisional_aliases, list) and provisional_aliases:
                existing_provisional = existing.get("provisional_aliases")
                if not isinstance(existing_provisional, list):
                    existing_provisional = []
                    existing["provisional_aliases"] = existing_provisional
                known_provisional = {
                    _identity_key(str(alias))
                    for alias in existing_provisional
                    if isinstance(alias, str) and alias.strip()
                }
                for alias in provisional_aliases:
                    if not isinstance(alias, str) or not alias.strip():
                        continue
                    alias_key = _identity_key(alias)
                    if alias_key not in known_provisional:
                        existing_provisional.append(alias)
                        known_provisional.add(alias_key)
            aliases = organization.get("aliases", [])
            if not isinstance(aliases, list):
                continue
            known_aliases = {
                " ".join(alias.split()).casefold()
                for alias in existing.get("aliases", [])
                if isinstance(alias, str) and alias.strip()
            }
            name_key = " ".join(name.split()).casefold()
            for alias in aliases:
                if not isinstance(alias, str) or not alias.strip():
                    continue
                alias_key = " ".join(alias.split()).casefold()
                if alias_key != name_key and alias_key not in known_aliases:
                    existing["aliases"].append(alias)
                    known_aliases.add(alias_key)
    return merged


def _load_administrative_hierarchy(config_path: Path) -> dict:
    units_dir = config_path.resolve().parent / "administrative_units"
    metadata_path = units_dir / "jurisdictions.yaml"
    if not metadata_path.is_file():
        if any(units_dir.glob("[0-9][0-9]_*.yaml")):
            print(
                "CẢNH BÁO: Thiếu jurisdictions.yaml; các đơn vị cấp xã "
                "sẽ cần xác nhận tỉnh/thành."
            )
        return {"jurisdictions": [], "parents_by_organization": {}}
    try:
        metadata = _safe_yaml_load(
            metadata_path.read_text(encoding="utf-8-sig")
        )
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(
            f"Không đọc được dữ liệu phân cấp hành chính "
            f"{metadata_path}: {exc}"
        ) from exc
    if not isinstance(metadata, dict) or not isinstance(
        metadata.get("jurisdictions"), dict
    ):
        raise ValueError(
            f"Dữ liệu {metadata_path} phải có mục jurisdictions dạng mapping."
        )
    jurisdiction_rows = list(metadata["jurisdictions"].values())
    province_count = sum(
        isinstance(row, dict) and row.get("level") == "province"
        for row in jurisdiction_rows
    )
    city_count = sum(
        isinstance(row, dict) and row.get("level") == "city"
        for row in jurisdiction_rows
    )
    declared_meta = metadata.get("meta") or {}
    if (
        not isinstance(declared_meta, dict)
        or declared_meta.get("province_count") != province_count
        or declared_meta.get("city_count") != city_count
        or province_count + city_count != len(metadata["jurisdictions"])
    ):
        raise ValueError(
            f"Số tỉnh/thành trong {metadata_path} không khớp với dữ liệu "
            f"khai báo: {province_count} tỉnh, {city_count} thành phố."
        )

    jurisdictions = []
    parents_by_organization = {}
    for source_name, jurisdiction in metadata["jurisdictions"].items():
        if (
            not isinstance(source_name, str)
            or not isinstance(jurisdiction, dict)
            or not isinstance(jurisdiction.get("name"), str)
            or jurisdiction.get("level") not in {"province", "city"}
        ):
            raise ValueError(
                f"Mục phân cấp hành chính không hợp lệ trong {metadata_path}: "
                f"{source_name!r}"
            )
        source = units_dir / source_name
        if not source.is_file():
            raise ValueError(
                f"Thiếu catalog đơn vị cấp xã được khai báo trong "
                f"{metadata_path}: {source_name}"
            )
        try:
            data = _safe_yaml_load(
                source.read_text(encoding="utf-8-sig")
            ) or {}
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise ValueError(
                f"Không đọc được catalog {source}: {exc}"
            ) from exc
        if not isinstance(data, dict) or not isinstance(
            data.get("organizations"), list
        ):
            raise ValueError(
                f"Catalog cấp xã không hợp lệ: {source}"
            )

        region = {
            "name": jurisdiction["name"].strip(),
            "level": jurisdiction["level"],
        }
        jurisdictions.append(region)
        for organization in data["organizations"]:
            if not isinstance(organization, dict):
                continue
            parent = {
                "name": region["name"],
                "level": region["level"],
            }
            names = [organization.get("name"), *(
                organization.get("aliases")
                if isinstance(organization.get("aliases"), list) else []
            )]
            for name in names:
                if not isinstance(name, str) or not name.strip():
                    continue
                key = _identity_key(name)
                candidates = parents_by_organization.setdefault(key, [])
                if parent not in candidates:
                    candidates.append(parent)

    mapped_sources = set(metadata["jurisdictions"])
    unmapped_sources = sorted(
        source.name
        for source in units_dir.glob("[0-9][0-9]_*.yaml")
        if source.name not in mapped_sources
    )
    if unmapped_sources:
        print(
            "CẢNH BÁO: Chưa có quan hệ tỉnh/thành cho các catalog: "
            + ", ".join(unmapped_sources)
        )

    jurisdictions.sort(key=lambda row: row["name"].casefold())
    return {
        "jurisdictions": jurisdictions,
        "parents_by_organization": parents_by_organization,
    }


def _load_local_config(path: Path = CONFIG_PATH) -> dict:
    global DOCUMENT_TYPE_LABELS
    defaults = {
        "ocr": {
            "tesseract_cmd": "",
            "tessdata_dir": "",
            "languages": "vie+eng",
            "region_dpi": 350,
            "region_psm": 6,
            "timeout_seconds": 35,
            "word_box_timeout_seconds": 4,
            "model_version": "",
        },
        "ocr_layout": {
            "model_name": "PP-DocLayout_plus-L",
            "model_dir": "",
            "max_pages": DEFAULT_LAYOUT_MAX_PAGES,
        },
        "hybrid_ocr": {
            "max_region_pixels": MAX_REGION_PIXELS,
            "max_vietocr_regions_per_document": 3,
        },
        "backends": {
            "paddleocr": {"enabled": False},
            "vietocr": {
                "enabled": True,
                "model_version": "vgg_seq2seq-local",
                "config_path": "models/vietocr/vgg-seq2seq.yml",
                "base_config_path": "models/vietocr/base.yml",
                "checkpoint": "models/vietocr/vgg_seq2seq.pth",
                "cpu_threads": 2,
                "max_region_pixels": MAX_REGION_PIXELS,
            },
        },
        "handwriting_ocr": {
            "enabled": True,
            "scan_header_fields": ["number", "date"],
            "region_dpi": 320,
            "tesseract_psm": 7,
            "max_region_side": 1800,
            "min_blue_ink_ratio": 0.00004,
            "require_independent_agreement": True,
        },
        "organizations": [],
        "organization": {"sorted_folder_name": "ĐÃ PHÂN LOẠI"},
        "output_dir": "ket_qua",
        "filename_template": "{date} - {number} - {summary}",
    }
    if path.is_file():
        try:
            loaded = _safe_yaml_load(
                path.read_text(encoding="utf-8-sig")
            ) or {}
        except yaml.YAMLError as exc:
            raise ValueError(f"YAML cấu hình OCR không hợp lệ: {path}") from exc
        if not isinstance(loaded, dict):
            raise ValueError("Gốc YAML cấu hình OCR phải là mapping.")
    else:
        loaded = {}

    config = copy.deepcopy(defaults)
    for key, value in loaded.items():
        if key == "backends" and isinstance(value, dict):
            merged_backends = dict(config["backends"])
            for backend_name, backend_val in value.items():
                if isinstance(backend_val, dict) and isinstance(
                    merged_backends.get(backend_name), dict
                ):
                    merged_backends[backend_name] = {
                        **merged_backends[backend_name],
                        **backend_val,
                    }
                else:
                    merged_backends[backend_name] = backend_val
            config["backends"] = merged_backends
        elif isinstance(value, dict) and isinstance(config.get(key), dict):
            config[key] = {**config[key], **value}
        else:
            config[key] = value
    DOCUMENT_TYPE_LABELS = _document_type_labels_from_config(config)
    organizations = config.get("organizations")
    if not isinstance(organizations, list):
        raise ValueError("organizations trong cấu hình phải là danh sách.")
    config["organizations"] = _merge_organization_catalog(path, organizations)
    units_dir = path.resolve().parent / "administrative_units"
    config["_administrative_hierarchy"] = _load_administrative_hierarchy(path)
    config["_administrative_unit_yaml_sources"] = (
        sum(
            source.suffix.lower() in {".yaml", ".yml"}
            and source.name != "jurisdictions.yaml"
            for source in units_dir.iterdir()
            if source.is_file()
        )
        if units_dir.is_dir() else 0
    )

    for section, key in (
        ("ocr", "tesseract_cmd"),
        ("ocr", "tessdata_dir"),
        ("ocr_layout", "model_dir"),
    ):
        value = os.path.expandvars(
            str(config.get(section, {}).get(key) or "")
        ).strip()
        if value:
            config[section][key] = value
        if value and not Path(value).is_absolute():
            config[section][key] = str((path.resolve().parent / value).resolve())
    paddle_settings = config.get("backends", {}).get("paddleocr", {})
    if not isinstance(paddle_settings, dict):
        raise ValueError("backends.paddleocr trong cấu hình phải là mapping.")
    for key in ("text_detection_model_dir", "text_recognition_model_dir"):
        value = os.path.expandvars(
            str(paddle_settings.get(key) or "")
        ).strip()
        if value:
            paddle_settings[key] = value
        if value and not Path(value).is_absolute():
            paddle_settings[key] = str((path.resolve().parent / value).resolve())
    vietocr_settings = config.get("backends", {}).get("vietocr", {})
    if not isinstance(vietocr_settings, dict):
        raise ValueError("backends.vietocr trong cấu hình phải là mapping.")
    for key in ("config_path", "base_config_path", "checkpoint"):
        value = os.path.expandvars(
            str(vietocr_settings.get(key) or "")
        ).strip()
        if value:
            vietocr_settings[key] = value
        if value and not Path(value).is_absolute():
            vietocr_settings[key] = str(
                (path.resolve().parent / value).resolve()
            )
    output_dir = Path(os.path.expandvars(
        str(config.get("output_dir") or "ket_qua")
    ))
    config["output_dir"] = str(
        output_dir.resolve()
        if output_dir.is_absolute()
        else (path.resolve().parent / output_dir).resolve()
    )
    return config


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _generic_authority(name: str) -> bool:
    folded = _normalize(name)
    return bool(re.search(
        r"\bCAP\s+(?:XA|PHUONG|HUYEN|THI XA|TINH|THANH PHO)\b", folded
    ))


_ISSUER_HEADER_PREFIX = re.compile(
    r"^(?:BO\b|UY BAN\b|UBND\b|HOI DONG\b|HDND\b|BAN CHI DAO\b|"
    r"DANG CONG SAN\b|TINH UY\b|THANH UY\b|QUOC HOI\b|CHINH PHU\b|"
    r"BAN\b|SO\b|PHONG\b|"
    r"CUC\b|CHI CUC\b|TONG CUC\b|VAN PHONG\b|CONG AN\b|QUAN DOI\b|"
    r"TOA AN\b|VIEN KIEM SAT\b|TRUONG\b|DAI HOI\b|DANG UY\b|"
    r"TRUNG TAM\b|HOC VIEN\b|BENH VIEN\b|LIEN DOAN\b|HOI\b|CONG TY\b|"
    r"DOAN\b|BAN QUAN LY\b|SO GIAO DICH\b|THUE\b|BAO HIEM XA HOI\b|"
    r"BHXH\b|KHO BAC NHA NUOC\b|KBNN\b|THONG KE\b|THI HANH AN DAN SU\b|"
    r"THADS\b|TAND\b|VKSND\b|TRAM Y TE\b|TYT\b|CHI NHANH\b)"
)


def _is_issuer_header_query(query: str) -> bool:
    source = unicodedata.normalize("NFC", str(query or "")).strip()
    folded = _normalize(source)
    if re.match(r"^số(?=\s|[:.]|$)", source, re.I):
        return False
    if re.match(r"^sơ(?=\s|[:.]|$)", source, re.I):
        return False
    if re.match(r"^SO(?:\s*[:.]|\s+\d|\s+[A-Z0-9]{1,5}\s*/)", folded):
        return False
    return len(folded) >= 10 and bool(_ISSUER_HEADER_PREFIX.match(folded))


def _issuer_header_combinations(text: str):
    lines = str(text or "").splitlines()[:32]
    for index, line in enumerate(lines[:-1]):
        columns = [
            column.strip(" -–:;")
            for column in re.split(r"\s*\|\s*|\s{2,}", line.strip())
        ]
        if not columns:
            continue
        following = [
            column.strip(" -–:;")
            for column in re.split(r"\s*\|\s*|\s{2,}", lines[index + 1].strip())
        ]
        parent = _normalize(columns[0])
        unit = _normalize(following[0]) if following else ""
        if (
            (
                parent in {
                    "UY BAN NHAN DAN", "UBND",
                    "HOI DONG NHAN DAN", "HDND",
                }
                or parent.startswith("UY BAN NHAN")
                or parent.startswith("HOI DONG NHAN")
            )
            and re.match(
                r"^(?:XA|PHUONG|TINH|THANH PHO|HUYEN|DAC KHU)\b",
                unit,
            )
        ):
            parent_prefix = (
                "HỘI ĐỒNG NHÂN DÂN"
                if parent.startswith(("HOI DONG", "HDND"))
                else "ỦY BAN NHÂN DÂN"
            )
            yield f"{parent_prefix} {following[0]}"
        elif (
            re.match(r"^(?:UBND|UY BAN NHAN DAN)\s+(?:TINH|THANH PHO|TP)\b", parent)
            and re.match(r"^(?:SO|PHONG|VAN PHONG)\b", unit)
        ):
            location = re.sub(
                r"^(?:UBND|ỦY BAN NHÂN DÂN|UY BAN NHAN DAN)\s*",
                "",
                columns[0],
                flags=re.I,
            )
            yield f"{following[0]} {location}"

    # A service center is sometimes printed on the line below its commune
    # authority. Join the center label with the one unambiguous commune found
    # in the header so a common acronym cannot identify another commune's
    # center by itself.
    localities = set()
    for line in lines[:10]:
        folded = _normalize(line)
        for match in re.finditer(
            r"\b(?:XA|PHUONG|DAC KHU)\s+[A-Z]+(?:\s+[A-Z]+){0,2}",
            folded,
        ):
            locality_text = match.group(0)
            if (
                locality_text.endswith(" TRUNG")
                and re.match(r"\s*TAM\b", folded[match.end():])
            ):
                locality_text = locality_text[:-len(" TRUNG")]
            locality = re.split(
                r"\b(?:TRUNG TAM|UY BAN|HOI DONG|DANG UY|"
                r"TRAM Y TE|TRUONG|PHONG|VAN PHONG)\b",
                locality_text,
                maxsplit=1,
            )[0].strip()
            if locality:
                localities.add(locality)
    if len(localities) == 1:
        locality = next(iter(localities))
        for line in lines[:10]:
            for column in re.split(r"\s*\|\s*|\s{2,}", line.strip()):
                for match in re.finditer(
                    r"(?i)\bTRUNG\s+T(?:ÂM|AM)\b.*", column
                ):
                    center = match.group(0).strip(" -–:;")
                    if locality not in _normalize(center):
                        yield f"{center} {locality}"


def _issuer_header_queries(text: str):
    all_lines = str(text or "").splitlines()
    lines = all_lines[:32]
    for line in lines:
        for column in re.split(r"\s*\|\s*|\s{2,}", line.strip()):
            query = column.strip(" -–:;")
            if _is_issuer_header_query(query):
                yield query
            # Some commune letterheads put the parent UBND and the issuing
            # service center on the same OCR line with only a single space.
            # Preserve the full query, but also inspect the center portion.
            for match in re.finditer(r"(?i)\bTRUNG\s+TÂM\b", query):
                center_query = query[match.start():].strip(" -–:;")
                if _is_issuer_header_query(center_query):
                    yield center_query
    for query in _issuer_header_combinations(text):
        if _is_issuer_header_query(query):
            yield query
    # Issuer titles are often printed beside the director's signature at the
    # end of a letter rather than in the top header.
    for line in all_lines[-40:]:
        match = re.match(
            r"^\s*(?:GIÁM ĐỐC|PHÓ GIÁM ĐỐC|CHỦ TỊCH|PHÓ CHỦ TỊCH|"
            r"BÍ THƯ|PHÓ BÍ THƯ|THỦ TRƯỞNG|NGƯỜI ĐỨNG ĐẦU)\s+(.+?)\s*$",
            line,
            re.I,
        )
        if match and _is_issuer_header_query(match.group(1)):
            yield match.group(1)


def _identity_key(value: str) -> str:
    text = unicodedata.normalize("NFC", str(value or "")).casefold()
    text = re.sub(r"[–—−]", "-", text)
    return re.sub(r"\s+", " ", text).strip(" \t,.;:")


_ISSUER_CATALOG_EXACT_INDEXES = {}
_ISSUER_CATALOG_FUZZY_INDEXES = {}
_ISSUER_CATALOG_BY_KEY_INDEXES = {}


def _ensure_issuer_catalog_indexes(organizations: list[dict]):
    cache_key = (id(organizations), len(organizations))
    exact_index = _ISSUER_CATALOG_EXACT_INDEXES.get(cache_key)
    if exact_index is None:
        exact_index = {}
        fuzzy_choices = []
        fuzzy_records = []
        organizations_by_key = {}
        for organization in organizations:
            if not isinstance(organization, dict):
                continue
            official = str(organization.get("name") or "").strip()
            if not official:
                continue
            key = _identity_key(official)
            organizations_by_key.setdefault(key, organization)
            aliases = organization.get("aliases") or []
            if not isinstance(aliases, list):
                aliases = []
            provisional_aliases = organization.get("provisional_aliases") or []
            if not isinstance(provisional_aliases, list):
                provisional_aliases = []
            for candidate in [official, *aliases, *provisional_aliases]:
                normalized_candidate = _normalize(str(candidate or "")).strip()
                if len(normalized_candidate) < 8:
                    continue
                exact_index.setdefault(normalized_candidate, {})[key] = (
                    official, str(candidate)
                )
                fuzzy_choices.append(normalized_candidate)
                fuzzy_records.append((official, str(candidate), key))
        _ISSUER_CATALOG_EXACT_INDEXES.clear()
        _ISSUER_CATALOG_EXACT_INDEXES[cache_key] = exact_index
        _ISSUER_CATALOG_FUZZY_INDEXES.clear()
        _ISSUER_CATALOG_FUZZY_INDEXES[cache_key] = (
            fuzzy_choices, fuzzy_records
        )
        _ISSUER_CATALOG_BY_KEY_INDEXES.clear()
        _ISSUER_CATALOG_BY_KEY_INDEXES[cache_key] = organizations_by_key
    return (
        exact_index,
        _ISSUER_CATALOG_FUZZY_INDEXES.get(cache_key),
        _ISSUER_CATALOG_BY_KEY_INDEXES.get(cache_key, {}),
    )


def _match_issuer_from_catalog(query: str, organizations: list[dict]):
    normalized_query = _normalize(str(query or "")).strip()
    if len(normalized_query) < 10 or not organizations:
        return None

    exact_index, fuzzy_index, _ = _ensure_issuer_catalog_indexes(organizations)
    exact_matches = exact_index.get(normalized_query, {})
    exact_matches = {
        key: (official, alias)
        for key, (official, alias) in exact_matches.items()
        if not (
            (locality := re.search(
                r"\b(?:XA|PHUONG|DAC KHU)\s+[A-Z]+(?:\s+[A-Z]+){0,2}",
                _normalize(official),
            ))
            and _normalize(official).startswith("TRUNG TAM ")
            and locality.group(0) not in normalized_query
        )
    }
    if len(exact_matches) == 1:
        official, alias = next(iter(exact_matches.values()))
        return official, 100.0, alias
    if len(exact_matches) > 1:
        return None
    if "TRUNG TAM" in normalized_query and (
        not normalized_query.startswith("TRUNG TAM")
        or not re.search(r"\b(?:XA|PHUONG|DAC KHU)\b", normalized_query)
    ):
        # Do not scan the whole national catalog for a generic service-center
        # label; without its commune it cannot identify a unique local issuer.
        return None

    scores = {}
    if fuzzy_index is None:
        return None
    fuzzy_choices, fuzzy_records = fuzzy_index
    near_matches = process.extract(
        normalized_query,
        fuzzy_choices,
        scorer=fuzz.ratio,
        score_cutoff=80.0,
        limit=256,
    )
    for _candidate_text, similarity, candidate_index in near_matches:
        official, candidate, key = fuzzy_records[candidate_index]
        official_normalized = _normalize(official)
        locality = re.search(
            r"\b(?:XA|PHUONG|DAC KHU)\s+[A-Z]+(?:\s+[A-Z]+){0,2}",
            official_normalized,
        )
        if (
            official_normalized.startswith("TRUNG TAM ")
            and locality
            and locality.group(0) not in normalized_query
        ):
            continue
        previous = scores.get(key)
        if previous is None or similarity > previous[1]:
            scores[key] = (official, float(similarity), candidate)

    ranked = sorted(scores.values(), key=lambda row: row[1], reverse=True)
    if not ranked or ranked[0][1] < 80.0:
        return None
    if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < 4.0:
        return None
    return ranked[0]


def _generic_issuer_template(query: str) -> str | None:
    """Recognize common issuer-name families without inventing a local office.

    These matches preserve the text from the document and always require
    review. They are a fallback for named agencies that are not yet present in
    the verified YAML catalog (for example, schools and numbered regional
    offices whose boundaries vary by province).
    """
    normalized = _normalize(str(query or "")).strip()
    templates = (
        (
            "regional_court",
            r"^(?:TOA AN NHAN DAN|VIEN KIEM SAT NHAN DAN|TAND|VKSND) "
            r"KHU VUC\s+\d+\b.*$",
        ),
        (
            "regional_civil_judgment_enforcement",
            r"^(?:(?:PHONG\s+)?THI HANH AN DAN SU|THADS) KHU VUC\s+\d+\b.*$",
        ),
        ("local_tax_office", r"^THUE CO SO\s+\d+\b.*$"),
        (
            "local_social_insurance_office",
            r"^(?:BAO HIEM XA HOI|BHXH) CO SO\s+\d+\b.*$",
        ),
        (
            "regional_treasury_office",
            r"^KHO BAC NHA NUOC KHU VUC\s+\d+\b.*$",
        ),
        (
            "educational_institution",
            r"^TRUONG\s+(?:MAM NON|TIEU HOC|THCS|THPT|TRUNG HOC CO SO|"
            r"TRUNG HOC PHO THONG|PHO THONG DAN TOC NOI TRU|LIEN CAP|"
            r"CAO DANG|DAI HOC|TRUNG CAP)\s+.+$",
        ),
        (
            "continuing_education_center",
            r"^TRUNG TAM (?:GIAO DUC THUONG XUYEN|GDNN|GDNN-GDTX|GDTX)\b.+$",
        ),
        (
            "healthcare_institution",
            r"^(?:TRAM Y TE|TYT|TRUNG TAM Y TE|BENH VIEN|PHONG KHAM|"
            r"TRUNG TAM KIEM SOAT BENH TAT|TRUNG TAM Y HOC)\b.+$",
        ),
        (
            "land_registration_office",
            r"^(?:VAN PHONG DANG KY DAT DAI|CHI NHANH VAN PHONG DANG KY DAT DAI)\b.+$",
        ),
        (
            "agriculture_service_unit",
            r"^(?:TRAM CHAN NUOI VA THU Y|TRAM TRONG TROT VA BAO VE THUC VAT|"
            r"TRUNG TAM DICH VU NONG NGHIEP)\b.+$",
        ),
        (
            "public_service_center",
            r"^TRUNG TAM (?:CUNG UNG DICH VU SU NGHIEP CONG|DICH VU TONG HOP|"
            r"CONG ICH|DICH VU CONG ICH|VAN HOA|VAN HOA - THE THAO)\b.+$",
        ),
        (
            "project_management_unit",
            r"^BAN QUAN LY DU AN(?: DAU TU XAY DUNG)?\b.+$",
        ),
        (
            "named_government_or_sectoral_unit",
            r"^(?:SO|CUC|CHI CUC|PHONG|VAN PHONG|BAN QUAN LY|TRUNG TAM)\s+.{5,}$",
        ),
    )
    for template_type, pattern in templates:
        if re.fullmatch(pattern, normalized):
            return template_type
    return None


def _catalog_matches(
    text: str, organizations: list[dict], context_label: str | None = None
) -> list[dict]:
    matches = []
    seen_queries = set()
    queries = list(_issuer_header_queries(text))
    if str(context_label or "").strip().lower() == "seal":
        full_text_query = re.sub(r"\s+", " ", str(text or "")).strip(" -–:;")
        if len(_normalize(full_text_query)) >= 10:
            queries.append(full_text_query)
    for query in queries:
        if query in seen_queries:
            continue
        seen_queries.add(query)
        match = _match_issuer_from_catalog(query, organizations)
        template_type = _generic_issuer_template(query)
        if template_type and (not match or match[1] < 89.0):
            matches.append({
                "query": query,
                "evidence_text": query,
                "official_name": query,
                "similarity": 100.0,
                "matched_alias": query,
                "surface_match_preserving_diacritics": True,
                "similarity_basis": "recognized_issuer_name_pattern",
                "candidate_scope": "generic_template",
                "review_status": "needs_review",
                "template_type": template_type,
                "auto_replaced": False,
            })
            continue
        if not match:
            continue
        official, similarity, matched_alias = match
        generic = _generic_authority(official)
        _, _, organizations_by_key = _ensure_issuer_catalog_indexes(organizations)
        catalog_row = organizations_by_key.get(_identity_key(official), {})
        provisional_alias = (
            catalog_row.get("verification_status")
            == "model_alias_requires_local_confirmation"
        )
        provisional_alias = provisional_alias or any(
            _identity_key(str(alias)) == _identity_key(matched_alias)
            for alias in catalog_row.get("provisional_aliases", [])
            if isinstance(alias, str)
        )
        surface_match = (
            _text_key(query) == _text_key(matched_alias)
            or _text_key(query) == _text_key(official)
        )
        matches.append({
            "query": query,
            "evidence_text": query,
            "official_name": official,
            "similarity": round(similarity, 2),
            "matched_alias": matched_alias,
            "surface_match_preserving_diacritics": surface_match,
            "similarity_basis": "accent_insensitive_catalog_normalization",
            "candidate_scope": (
                "generic_template" if generic else
                "provisional_authority" if provisional_alias else
                "specific_authority"
            ),
            "review_status": (
                "needs_review"
                if generic or provisional_alias or similarity < 90 or not surface_match
                else "proposed_candidate"
            ),
            "auto_replaced": False,
        })
    return matches


def _compare_catalog_matches(candidate_reports: list[dict]) -> dict:
    grouped = {}
    engine_names = []
    for report in candidate_reports:
        engine = str(report.get("engine") or "unknown")
        if engine not in engine_names:
            engine_names.append(engine)
        for match in report.get("catalog_matches", []):
            official_name = str(match.get("official_name") or "").strip()
            if not official_name:
                continue
            key = _identity_key(official_name)
            group = grouped.setdefault(key, {
                "official_name": official_name,
                "candidate_scope": match.get("candidate_scope"),
                "evidence_by_engine": {},
            })
            evidence = {
                **match,
                "engine": engine,
                "block_order": report.get("block_order"),
                "page_number": report.get("page_number", 1),
                "ocr_quality": report.get("quality"),
                "recognized_text": report.get("recognized_text"),
            }
            engine_evidence = group["evidence_by_engine"].setdefault(engine, [])
            evidence_key = (
                _identity_key(str(match.get("query") or "")),
                report.get("block_order"),
            )
            if not any(
                (
                    _identity_key(str(existing.get("query") or "")),
                    existing.get("block_order"),
                ) == evidence_key
                for existing in engine_evidence
            ):
                engine_evidence.append(evidence)

    candidates = []
    for group in grouped.values():
        supporting_engines = list(group["evidence_by_engine"])
        all_evidence = [
            evidence
            for items in group["evidence_by_engine"].values()
            for evidence in items
        ]
        candidates.append({
            "official_name": group["official_name"],
            "candidate_scope": group["candidate_scope"],
            "supporting_engines": supporting_engines,
            "engine_agreement_count": len(supporting_engines),
            "similarity": max(
                float(item.get("similarity") or 0) for item in all_evidence
            ),
            "evidence_by_engine": group["evidence_by_engine"],
        })
    candidates.sort(key=lambda item: (
        item["candidate_scope"] != "specific_authority",
        -item["engine_agreement_count"],
        -item["similarity"],
        item["official_name"].casefold(),
    ))
    return {
        "engines_compared": engine_names,
        "candidate_only": True,
        "ocr_text_modified": False,
        "candidates": candidates,
    }


def _region_priority(row: dict, page_size: tuple[int, int]) -> tuple[float, list[str]]:
    """Rank likely header/metadata/title regions before incidental page content."""
    width, height = page_size
    x0, y0, x1, y1 = row["bbox_pixels"]
    label = row["label"].strip().lower()
    label_scores = {
        "number": 12.0,
        "header": 10.0,
        "doc_title": 10.0,
        "paragraph_title": 9.0,
        "figure_title": 7.0,
        "title_fallback": 11.0,
        "text": 6.0,
        "table": 2.0,
        "footnote": 1.0,
    }
    score = label_scores.get(label, 4.0)
    reasons = [f"layout_label:{label or 'unknown'}"]
    top = y0 / max(height, 1)
    left = x0 / max(width, 1)
    center_x = ((x0 + x1) / 2) / max(width, 1)
    width_fraction = (x1 - x0) / max(width, 1)
    area_fraction = row["area"] / max(width * height, 1)

    if top <= 0.35:
        score += 3.0
        reasons.append("upper_page_metadata_zone")
    elif top >= 0.78:
        score -= 4.0
        reasons.append("lower_page_penalty")
    if label in {"header", "number"} and top <= 0.45:
        score += 2.0
        reasons.append("issuer_or_document_number_label")
    if label in {"doc_title", "paragraph_title", "figure_title"}:
        score += 1.5
        reasons.append("title_label")
    if (
        label == "text"
        and top <= 0.30
        and 0.34 <= center_x <= 0.66
        and width_fraction <= 0.75
    ):
        score += 4.0
        reasons.append("centered_upper_title_zone")
    if label in {"header", "text"} and left >= 0.45 and top <= 0.28:
        score += 1.0
        reasons.append("upper_right_date_zone")
    if label == "header" and left >= 0.45 and top < 0.09:
        score -= 2.0
        reasons.append("national_motto_zone_penalty")
    if area_fraction > 0.25:
        score -= 2.0
        reasons.append("large_region_penalty")
    if area_fraction > 0.50:
        score -= 2.0
    return score, reasons


def _region_ink_ratio(image, bbox_pixels: list[int], np) -> float:
    x0, y0, x1, y1 = bbox_pixels
    gray = np.asarray(image.crop((x0, y0, x1, y1)).convert("L"))
    if not gray.size:
        return 0.0
    return float(np.count_nonzero(gray < 245) / gray.size)


def _add_title_gap_fallback(
    rows: list[dict], page_size: tuple[int, int]
) -> list[dict]:
    """Add one small centered crop when layout boxes leave a header/title gap."""
    width, height = page_size
    anchors = []
    title_starts = []
    for row in rows:
        x0, y0, x1, y1 = row["bbox_pixels"]
        top = y0 / max(height, 1)
        width_fraction = (x1 - x0) / max(width, 1)
        label = row["label"].strip().lower()
        if top < 0.18 and (
            label in {"header", "number"} or width_fraction <= 0.40
        ):
            anchors.append(y1)
        if label in {"doc_title", "paragraph_title"} and 0.16 <= top <= 0.42:
            title_starts.append(y0)
    if not anchors or not title_starts:
        return rows

    y0 = max(anchors)
    y1 = min(title_starts)
    gap = y1 - y0
    if gap < max(12, int(height * 0.012)) or gap > int(height * 0.12):
        return rows
    x0 = int(width * 0.12)
    x1 = int(width * 0.88)
    fallback = {
        "detection_index": len(rows) + 1,
        "label": "title_fallback",
        "score": 0.0,
        "bbox_pixels": [x0, y0, x1, y1],
        "area": (x1 - x0) * gap,
        "synthetic_region": True,
        "split_reason": "layout_gap_title_fallback",
    }
    return [*rows, fallback]


def _split_large_tables(rows: list[dict], page_size: tuple[int, int]) -> list[dict]:
    """Turn a large table box into a few overlapping horizontal OCR regions."""
    width, height = page_size
    expanded = []
    for row in rows:
        x0, y0, x1, y1 = row["bbox_pixels"]
        fraction = row["area"] / max(width * height, 1)
        if row["label"].strip().lower() != "table" or fraction <= 0.25:
            expanded.append(row)
            continue

        parts = min(3, max(2, int(math.ceil(fraction / 0.25))))
        row_height = y1 - y0
        overlap = max(2, int(row_height * 0.02))
        for part in range(parts):
            part_y0 = max(y0, int(y0 + row_height * part / parts) - overlap)
            part_y1 = min(y1, int(y0 + row_height * (part + 1) / parts) + overlap)
            child = dict(row)
            child["bbox_pixels"] = [x0, part_y0, x1, part_y1]
            child["area"] = (x1 - x0) * (part_y1 - part_y0)
            child["parent_bbox_pixels"] = [x0, y0, x1, y1]
            child["subregion"] = {"index": part + 1, "count": parts}
            child["split_reason"] = "large_table_horizontal_bands"
            expanded.append(child)
    return expanded


def _add_edge_header_fallback(
    rows: list[dict], image, np
) -> list[dict]:
    """Add synthetic header strips if top-edge margins contain ink missed by layout boxes."""
    width, height = image.size
    if width < 100 or height < 100:
        return rows
    top_band_h = max(40, int(height * 0.24))
    strip_w = max(40, int(width * 0.45))
    candidates = [
        ("edge_header_left", [0, 0, strip_w, top_band_h]),
        ("edge_header_right", [max(0, width - strip_w), 0, width, top_band_h]),
    ]
    added = []
    for reason, box in candidates:
        bx0, by0, bx1, by1 = box
        box_area = max(1, (bx1 - bx0) * (by1 - by0))
        covered = False
        for row in rows:
            rx0, ry0, rx1, ry1 = row["bbox_pixels"]
            inter = max(0, min(bx1, rx1) - max(bx0, rx0)) * max(0, min(by1, ry1) - max(by0, ry0))
            if inter / box_area >= 0.45:
                covered = True
                break
        if covered:
            continue
        if _region_ink_ratio(image, box, np) >= MIN_INK_RATIO:
            added.append({
                "detection_index": len(rows) + len(added) + 1,
                "label": "header",
                "score": 0.0,
                "bbox_pixels": box,
                "area": box_area,
                "synthetic_region": True,
                "split_reason": reason,
            })
    return [*rows, *added] if added else rows


def _render_region(
    image,
    row: dict,
    pdf_page,
    region_dpi: int,
    max_pixels: int,
    Image,
    np,
) -> tuple[object, dict]:
    x0, y0, x1, y1 = row["bbox_pixels"]
    pad_x = max(6, int((x1 - x0) * 0.03))
    pad_y = max(4, int((y1 - y0) * 0.05))
    x0 = max(0, x0 - pad_x)
    y0 = max(0, y0 - pad_y)
    x1 = min(image.width, x1 + pad_x)
    y1 = min(image.height, y1 + pad_y)
    if pdf_page is not None:
        import pymupdf

        page_rect = pdf_page.rect
        sx = page_rect.width / max(image.width, 1)
        sy = page_rect.height / max(image.height, 1)
        clip = pymupdf.Rect(x0 * sx, y0 * sy, x1 * sx, y1 * sy)
        estimated_width = max(1, int(clip.width * region_dpi / 72))
        estimated_height = max(1, int(clip.height * region_dpi / 72))
        effective_dpi = region_dpi
        estimated_pixels = estimated_width * estimated_height
        if estimated_pixels > max_pixels:
            effective_dpi = max(
                180,
                int(region_dpi * math.sqrt(max_pixels / estimated_pixels)),
            )
        pixmap = pdf_page.get_pixmap(dpi=effective_dpi, clip=clip, alpha=False)
        with Image.open(io.BytesIO(pixmap.tobytes("png"))) as rendered:
            crop = rendered.convert("RGB")
        method = "pdf_clip_render"
    else:
        crop = image.crop((x0, y0, x1, y1))
        effective_dpi = None
        method = "source_image_crop"

    original_size = list(crop.size)
    scale = min(1.0, math.sqrt(max_pixels / max(crop.width * crop.height, 1)))
    if scale < 1:
        crop = crop.resize(
            (max(1, int(crop.width * scale)), max(1, int(crop.height * scale))),
            Image.Resampling.LANCZOS,
        )
    return crop, {
        "method": method,
        "source_size": original_size,
        "ocr_size": list(crop.size),
        "region_dpi": effective_dpi,
        "max_region_pixels": max_pixels,
        "downscaled_to_pixel_limit": scale < 1,
        "ink_ratio_at_layout_resolution": round(
            _region_ink_ratio(image, row["bbox_pixels"], np), 5
        ),
    }


def _signature_line_analysis(text: str) -> dict:
    metadata_lines = []
    preserved_lines = []
    for line in str(text or "").splitlines():
        if not _is_signature_metadata(line):
            continue
        metadata_lines.append(line)
        folded = _normalize(line)
        has_number_or_date = bool(
            re.search(r"\b(?:SO|NO)\s*[:.]|\bNGAY\b|\bTHANG\b", folded)
            or re.search(r"\d{1,6}\s*[-/]\s*[A-Z0-9Đ]+", line, re.I)
        )
        if has_number_or_date:
            preserved_lines.append(line)
    return {
        "signature_metadata_lines": metadata_lines,
        "signature_lines_containing_document_fields": preserved_lines,
        "signature_metadata_only_lines": [
            line for line in metadata_lines if line not in preserved_lines
        ],
    }


def _text_key(value: str) -> str:
    value = unicodedata.normalize("NFC", str(value or "")).casefold()
    value = re.sub(r"\s+", " ", value).strip()
    return re.sub(r"[\W_]+", "", value, flags=re.UNICODE)


def _parse_date_value(text: str) -> str | None:
    folded = _normalize(text)
    match = re.search(
        r"\b(?:NGAY\s*)?(\d{1,2})\s*(?:THANG|[/.-])\s*"
        r"(\d{1,2})\s*(?:NAM|[/.-])\s*(\d{4})\b",
        folded,
    )
    if not match:
        return None
    day, month, year = map(int, match.groups())
    try:
        return datetime(year, month, day).date().isoformat()
    except ValueError:
        return None


def _is_issue_date_line(text: str) -> bool:
    folded = _normalize(text)
    return bool(re.match(
        r"^\s*(?:(?:[A-ZĐ][A-ZĐ .'-]{1,30})[,;:.]\s*)?"
        r"NGAY(?:\b|(?=[0-9OQIL]))",
        folded,
    ))


def _date_line_has_header_context(line: dict) -> bool:
    label = line["label"].lower()
    if label not in {"header", "text", "number"} or not _is_issue_date_line(
        line["text"]
    ):
        return False
    folded = _normalize(line["text"])
    has_location = bool(re.match(
        r"^\s*[A-ZĐ][A-ZĐ .'-]{1,30}[,;:.]\s*"
        r"NGAY(?:\b|(?=[0-9OQIL]))",
        folded,
    ))
    if has_location:
        return line["page_y"] <= 0.30
    return (
        label == "header"
        and line["page_y"] <= 0.18
        and line["page_xcenter"] >= 0.50
    )


_NUMBER_VALUE_PATTERN = (
    r"\d{1,6}\s*[-/]\s*[A-Za-zĐđ0-9&.]+"
    r"(?:\s*[-/]\s*[A-Za-zĐđ0-9&.]+)*"
)
_NUMBER_LABEL_PATTERN = r"(?:S[oòóỏõọôồốổỗộơờớởỡợ]\b|No\.?)"
_NUMBER_FIELD_RE = re.compile(
    rf"(?<!\w){_NUMBER_LABEL_PATTERN}\s*[:.]?\s*"
    rf"(?P<number>{_NUMBER_VALUE_PATTERN})",
    re.I,
)
_NUMBER_FIELD_START_RE = re.compile(
    rf"^\s*{_NUMBER_LABEL_PATTERN}", re.I
)
_NUMBER_ONLY_RE = re.compile(
    rf"^\s*(?P<number>{_NUMBER_VALUE_PATTERN})\s*[.,;:]?\s*$",
    re.I,
)
_NUMBER_STANDALONE_FIELD_RE = re.compile(
    rf"^\s*{_NUMBER_LABEL_PATTERN}\s*[:.]?\s*"
    rf"(?P<number>{_NUMBER_VALUE_PATTERN})\s*[.,;:]?\s*$",
    re.I,
)


def _needs_document_type_ocr_recheck(text: str) -> bool:
    folded = re.sub(r"[^A-Z0-9]+", " ", _normalize(text)).strip()
    if not folded:
        return False
    for term in DOCUMENT_TYPE_LABELS:
        if re.match(rf"^{re.escape(term)}\b", folded):
            return False
    words = folded.split()
    for term in DOCUMENT_TYPE_LABELS:
        term_words = term.split()
        candidate = " ".join(words[:len(term_words)])
        if candidate and fuzz.ratio(candidate, term) >= 84:
            return True
    return False


def _metadata_recheck_reason(
    label: str,
    text: str,
    *,
    top_header: bool = False,
    title_region: bool = False,
) -> str | None:
    label_key = str(label or "").strip().lower()
    line = str(text or "").strip()
    number_context = label_key == "number" or (
        top_header
        and bool(_NUMBER_FIELD_START_RE.match(line))
    )
    if number_context and not (
        _NUMBER_FIELD_RE.search(line)
        or _NUMBER_ONLY_RE.fullmatch(line)
    ):
        return "number_pattern_missing"
    date_context = label_key == "date" or (
        top_header and _is_issue_date_line(line)
    )
    if date_context and _parse_date_value(line) is None:
        return "date_pattern_missing"
    if (
        (title_region or top_header)
        and _needs_document_type_ocr_recheck(line)
    ):
        return "document_type_pattern_uncertain"
    return None


def _cached_ocr_metadata_recheck_needed(layout_report: dict) -> bool:
    fields = layout_report.get("field_candidates")
    blocks = layout_report.get("blocks")
    if not isinstance(fields, dict) or not isinstance(blocks, list):
        return False
    number = fields.get("number")
    date = fields.get("date")
    document_type = fields.get("document_type")
    number = number if isinstance(number, dict) else {}
    date = date if isinstance(date, dict) else {}
    document_type = document_type if isinstance(document_type, dict) else {}
    missing = {
        "number": not (number.get("value") or number.get("candidate")),
        "date": not (date.get("value") or date.get("candidate")),
        "document_type": not (
            document_type.get("value") or document_type.get("candidate")
        ),
    }
    if not any(missing.values()):
        return False
    for block in blocks:
        if int(block.get("page_number") or 1) != 1:
            continue
        bbox = block.get("bbox_normalized") or [0, 0, 0, 0]
        try:
            top = float(bbox[1])
        except (IndexError, TypeError, ValueError):
            continue
        if top > 0.35:
            continue
        label = str(block.get("label") or "").strip().lower()
        title_region = label in {
            "doc_title", "title_fallback", "paragraph_title"
        }
        texts = [str(block.get("recognized_text") or "")]
        texts.extend(
            str(candidate.get("recognized_text") or "")
            for candidate in block.get("ocr_candidates") or []
            if isinstance(candidate, dict)
        )
        for text in texts:
            if missing["number"] and _metadata_recheck_reason(
                label, text, top_header=True
            ) == "number_pattern_missing":
                return True
            if missing["date"] and _metadata_recheck_reason(
                label, text, top_header=True
            ) == "date_pattern_missing":
                return True
            if missing["document_type"] and _metadata_recheck_reason(
                label,
                text,
                top_header=True,
                title_region=title_region,
            ) == "document_type_pattern_uncertain":
                return True
    return False


def _parent_document_reference(lines: list[dict]) -> dict | None:
    header_lines = sorted(
        (line for line in lines if line.get("page_number") == 1),
        key=lambda line: (
            float(line.get("page_y") or 0),
            float(line.get("page_xcenter") or 0),
            int(line.get("block_order") or 0),
        ),
    )
    header_text = " ".join(line["text"] for line in header_lines)
    folded = _normalize(header_text)
    search_text = folded[:2400]
    match = re.search(
        r"(?:BAN HANH\s+)?KEM THEO\s+"
        r"(?P<document_type>QUYET DINH|NGHI QUYET|THONG TU|KE HOACH|CONG VAN)"
        r"\s+SO\s*[:.]?\s*"
        r"(?P<number>\d{1,6}\s*[-/]\s*[A-Z0-9&.]+"
        r"(?:\s*[-/]\s*[A-Z0-9&.]+)*)",
        search_text,
    )
    if not match:
        return None
    number = re.sub(r"\s+", "", match.group("number")).strip(".,;:")
    remainder = search_text[match.end():match.end() + 120]
    inherited_date = _parse_date_value(remainder)
    issuer_match = re.search(
        r"\bCUA\s+(?P<issuer>[^.;()]{3,100})",
        search_text[match.end():match.end() + 240],
    )
    return {
        "document_type": match.group("document_type"),
        "number": number,
        "date": inherited_date,
        "issuer_candidate": (
            re.sub(r"\s+", " ", issuer_match.group("issuer")).strip()
            if issuer_match else None
        ),
        "status": "candidate_needs_review",
        "basis": "explicit_ban_hanh_kem_theo_parent_document_reference",
        "evidence": header_text[:600],
        "auto_confirmed": False,
    }


def _document_domain_and_state(source_path: Path, lines: list[dict]) -> dict:
    header_text = " ".join(
        line["text"] for line in lines
        if line.get("page_number") == 1
    )
    folded = _normalize(header_text)
    has_academic_markers = (
        "LUAN VAN THAC SI" in folded
        or "LUAN VAN THAC SY" in folded
        or "KHOA LUAN" in folded
        or "CHUYEN DE NGHIEN CUU" in folded
        or (
            "HOC VIEN HANH CHINH QUOC GIA" in folded
            and ("MA SO CHUYEN NGANH" in folded or "NGUOI HUONG DAN KHOA HOC" in folded)
        )
    )
    has_administrative_header = any(marker in folded for marker in (
        "CONG HOA XA HOI CHU NGHIA VIET NAM",
        "DANG CONG SAN VIET NAM",
        "BAN CHAP HANH TRUNG UONG",
    ))
    academic = has_academic_markers and not has_administrative_header
    code_match = re.search(
        r"(?:MA SO CHUYEN NGANH|MA NGANH)\D{0,24}(\d{7})", folded
    )

    filename_folded = _normalize(source_path.stem)
    explicit_draft_filename = bool(re.search(
        r"(?:^|[\s._-])(?:DT|DU THAO|CHUA DONG DAU)(?:$|[\s._-])",
        filename_folded,
    ))
    explicit_draft_text = bool(
        re.search(r"\b(?:DU THAO|CHUA DONG DAU)\b", folded)
    )
    draft = explicit_draft_filename or explicit_draft_text
    return {
        "document_domain": {
            "value": "academic" if academic else "administrative_or_unknown",
            "status": "candidate" if academic else "not_detected",
            "evidence": header_text if academic else None,
            "academic_identifier_candidate": code_match.group(1) if academic and code_match else None,
            "auto_confirmed": False,
        },
        "document_state": {
            "value": "draft_candidate" if draft else "not_detected",
            "status": "explicit_marker" if draft else "not_detected",
            "evidence": (
                "source_filename" if explicit_draft_filename else
                "page_one_text" if explicit_draft_text else None
            ),
            "absence_of_signature_used_as_draft_evidence": False,
        },
    }


def _extract_document_fields(
    blocks: list[dict], source_path: Path | None = None
) -> dict:
    lines = []
    for block in blocks:
        candidates = block.get("ocr_candidates") or [{
            "engine": block.get("ocr_engine", "tesseract"),
            "quality": None,
            "recognized_text": block.get("recognized_text", ""),
        }]
        bbox = block.get("bbox_normalized") or [0, 0, 0, 0]
        for candidate in candidates:
            for text in str(candidate.get("recognized_text") or "").splitlines():
                if not text.strip():
                    continue
                lines.append({
                    "text": text.strip(),
                    "block_order": block.get("order"),
                    "page_number": block.get("page_number", 1),
                    "page_role": block.get("page_role", "HEADER_ZONE"),
                    "label": block.get("label", ""),
                    "page_y": bbox[1],
                    "page_xcenter": (bbox[0] + bbox[2]) / 2,
                    "page_width_fraction": bbox[2] - bbox[0],
                    "signature_metadata": (
                        block.get("page_role") == "SIGNATURE_ZONE"
                        or _is_signature_metadata(text)
                        or (
                            block.get("likely_signature_metadata")
                            and bool(_NUMBER_FIELD_START_RE.match(text))
                        )
                    ),
                    "engine": str(
                        candidate.get("engine") or "tesseract"
                    ).lower(),
                    "quality": candidate.get("quality"),
                    "handwriting_detected": bool(
                        candidate.get("handwriting_detected")
                        or (block.get("handwriting_analysis") or {}).get("detected")
                    ),
                    "handwriting_require_agreement": bool(
                        (block.get("handwriting_analysis") or {}).get(
                            "require_independent_agreement", True
                        )
                    ),
                })

    def quality_is_clear(line: dict, threshold: float = 0.78) -> bool:
        quality = line.get("ocr_quality", line.get("quality"))
        return quality is None or float(quality) >= threshold

    def issuer_region(block: dict) -> bool:
        if int(block.get("page_number") or 1) != 1:
            return False
        label = str(block.get("label") or "").lower()
        bbox = block.get("bbox_normalized") or [0, 0, 0, 0]
        top = bbox[1]
        center = (bbox[0] + bbox[2]) / 2
        width = bbox[2] - bbox[0]
        return (
            label in {"header", "doc_title", "title_fallback"} and top <= 0.30
        ) or (
            label == "paragraph_title" and top <= 0.22
        ) or (
            label == "text"
            and top <= 0.20
            and 0.12 <= center <= 0.88
            and width <= 0.75
        )

    issuer_reports = []
    for block in blocks:
        if not issuer_region(block):
            continue
        reports = block.get("ocr_candidates") or [{
            "engine": block.get("ocr_engine", "tesseract"),
            "quality": None,
            "recognized_text": block.get("recognized_text", ""),
            "catalog_matches": block.get("catalog_matches", []),
        }]
        for report in reports:
            clean_matches = [
                match for match in report.get("catalog_matches", [])
                if not _is_signature_metadata(
                    str(match.get("evidence_text") or match.get("query") or "")
                )
            ]
            if not clean_matches:
                continue
            issuer_reports.append({
                **report,
                "block_order": block.get("order"),
                "page_number": block.get("page_number", 1),
                "catalog_matches": clean_matches,
            })
    catalog_comparison = _compare_catalog_matches(issuer_reports)
    issuer_matches = catalog_comparison["candidates"]
    primary_matches = [
        match for match in issuer_matches
        if set(match["evidence_by_engine"]) & _TRUSTED_TEXT_ENGINES
    ]
    def primary_evidence(candidate: dict) -> list[dict]:
        return [
            evidence
            for engine, rows in candidate["evidence_by_engine"].items()
            if engine in _TRUSTED_TEXT_ENGINES
            for evidence in rows
        ]

    primary_matches.sort(key=lambda match: (
        match["candidate_scope"] != "specific_authority",
        -max(
            (float(item.get("similarity") or 0)
             for item in primary_evidence(match)),
            default=0,
        ),
        min(
            (item.get("page_number", 1)
             for item in primary_evidence(match)),
            default=10**9,
        ),
    ))
    if issuer_matches:
        match = primary_matches[0] if primary_matches else issuer_matches[0]
        evidence = max(
            primary_evidence(match)
            or [
                item for evidence_list in match["evidence_by_engine"].values()
                for item in evidence_list
            ],
            key=lambda item: float(item.get("similarity") or 0),
        )
        ambiguous = (
            len(primary_matches) > 1
            and primary_matches[0]["candidate_scope"]
            == primary_matches[1]["candidate_scope"]
            and abs(
                max((float(item.get("similarity") or 0)
                     for item in primary_evidence(primary_matches[0])), default=0)
                - max((float(item.get("similarity") or 0)
                       for item in primary_evidence(primary_matches[1])), default=0)
            ) < 4
        )
        primary_similarity = max(
            (float(item.get("similarity") or 0)
             for item in primary_evidence(match)),
            default=float(evidence.get("similarity") or 0),
        )
        supporting_engines = set(match.get("supporting_engines") or [])
        dual_engine_agreement = (
            len(supporting_engines & {"tesseract", "paddleocr", "vietocr"}) >= 2
        )
        primary_quality = evidence.get("ocr_quality")
        if dual_engine_agreement:
            required_similarity = 89
        elif primary_quality is not None and float(primary_quality) >= 0.82:
            required_similarity = 91
        else:
            required_similarity = 95
        auto_confirmed = (
            match["candidate_scope"] == "specific_authority"
            and bool(primary_matches)
            and primary_similarity >= required_similarity
            and quality_is_clear(
                evidence, 0.78 if dual_engine_agreement else 0.82
            )
            and not ambiguous
        )
        issuer = {
            "value": match["official_name"] if auto_confirmed else None,
            "candidate": None if ambiguous else match["official_name"],
            "status": (
                "auto_confirmed" if auto_confirmed else "needs_review"
            ),
            "candidate_scope": match.get("candidate_scope"),
            "similarity": primary_similarity,
            "required_similarity": required_similarity,
            "dual_engine_agreement": dual_engine_agreement,
            "evidence": evidence.get("evidence_text"),
            "block_order": evidence.get("block_order"),
            "supporting_engines": match["supporting_engines"],
            "engine_agreement_count": match["engine_agreement_count"],
            "evidence_by_engine": match["evidence_by_engine"],
            "candidates": issuer_matches,
            "ambiguity_reason": (
                "multiple_primary_catalog_matches"
                if ambiguous else None
            ),
            "normalization_source": "administrative_units_yaml",
            "auto_replaced": auto_confirmed,
        }
    else:
        raw_header_candidate = next(
            (
                query
                for block in blocks
                if issuer_region(block)
                and str(block.get("label") or "").lower()
                in {"header", "doc_title", "title_fallback", "paragraph_title"}
                for candidate in block.get("ocr_candidates", [{
                    "recognized_text": block.get("recognized_text", "")
                }])
                for query in _issuer_header_queries(
                    candidate.get("recognized_text", "")
                )
                if not _is_signature_metadata(query)
            ),
            None,
        )
        issuer = {
            "value": None,
            "candidate": raw_header_candidate,
            "status": "needs_review",
            "candidate_scope": "raw_ocr_header",
            "evidence": None,
            "auto_replaced": False,
        }

    number_candidates = {}
    signature_number_candidates = []
    unparsed_number_lines = []
    number_lines = sorted(
        (
            line for line in lines
            if line["page_number"] == 1 and line["page_y"] <= 0.45
        ),
        key=lambda row: (
            row["label"].lower() != "number",
            row["page_number"],
            row["page_y"],
            row["block_order"] or 0,
        ),
    )
    for line in number_lines:
        label = line["label"].lower()
        starts_with_number_label = bool(_NUMBER_FIELD_START_RE.match(line["text"]))
        is_number_only = (
            (
                label == "number"
                or label in {
                    "doc_title", "title_fallback", "paragraph_title"
                }
            )
            and bool(_NUMBER_ONLY_RE.fullmatch(line["text"]))
        )
        is_number_region = (
            label == "number" and line["page_y"] <= 0.45
        ) or (
            label == "header" and line["page_y"] <= 0.35
        ) or (
            label == "text" and line["page_y"] <= 0.20
        ) or (
            label == "text"
            and line["page_y"] <= 0.35
            and starts_with_number_label
        ) or (
            label in {"doc_title", "title_fallback", "paragraph_title"}
            and line["page_y"] <= 0.22
        )
        standalone_title_field = (
            _NUMBER_STANDALONE_FIELD_RE.fullmatch(line["text"])
            if label in {"doc_title", "title_fallback", "paragraph_title"}
            else None
        )
        if (
            not is_number_region
            or not starts_with_number_label
            and not is_number_only
            and not standalone_title_field
        ):
            continue
        if label in {"doc_title", "title_fallback", "paragraph_title"}:
            title_number_only = _NUMBER_ONLY_RE.fullmatch(line["text"])
            if standalone_title_field:
                values = [standalone_title_field.group("number")]
            elif title_number_only:
                values = [title_number_only.group("number")]
            else:
                values = []
        else:
            matches = list(_NUMBER_FIELD_RE.finditer(line["text"]))
            values = [match.group("number") for match in matches]
        if (
            starts_with_number_label
            and not values
            and not line["signature_metadata"]
        ):
            unparsed_number_lines.append(line)
        if is_number_only and not values:
            number_only = _NUMBER_ONLY_RE.fullmatch(line["text"])
            if number_only:
                values.append(number_only.group("number"))
        for value in values:
            normalized_value = re.sub(r"\s+", "", value).strip(".,;:").upper()
            key = _text_key(normalized_value)
            if line["signature_metadata"]:
                if not any(
                    _text_key(candidate["value"]) == key
                    for candidate in signature_number_candidates
                ):
                    signature_number_candidates.append({
                        "value": normalized_value,
                        "evidence": line["text"],
                        "block_order": line["block_order"],
                        "engine": line["engine"],
                        "reason": "signature_metadata_requires_review",
                    })
                continue
            candidate = number_candidates.setdefault(key, {
                "value": normalized_value,
                "evidence_by_engine": {},
                "block_orders": [],
                "qualities": [],
                "reason": (
                    "explicit_number_label_in_header_region"
                    if starts_with_number_label
                    else "number_layout_region"
                ),
            })
            engine_evidence = candidate["evidence_by_engine"].setdefault(
                line["engine"], []
            )
            engine_evidence.append({
                "evidence": line["text"],
                "block_order": line["block_order"],
                "page_number": line["page_number"],
                "quality": line["quality"],
            })
            if line["block_order"] not in candidate["block_orders"]:
                candidate["block_orders"].append(line["block_order"])
            if line["quality"] is not None:
                candidate["qualities"].append(float(line["quality"]))
            if line.get("handwriting_detected"):
                candidate["handwriting_detected"] = True
                candidate["handwriting_require_agreement"] = bool(
                    line.get("handwriting_require_agreement", True)
                )

    number = None
    sorted_number_candidates = sorted(
        number_candidates.values(),
        key=lambda item: (
            -len(item["evidence_by_engine"]),
            min(item["block_orders"] or [10**9]),
        ),
    )
    excluded_signature_candidates = [
        {
            **candidate,
            "reason": (
                "signature_metadata_not_used_with_header_candidate"
                if sorted_number_candidates
                else "signature_metadata_requires_review"
            ),
        }
        for candidate in signature_number_candidates
    ]
    if sorted_number_candidates:
        selected_number = sorted_number_candidates[0]
        same_block_majority = (
            len(sorted_number_candidates) > 1
            and len(selected_number["evidence_by_engine"]) >= 2
            and all(
                len(other["evidence_by_engine"]) == 1
                and set(other["block_orders"]).issubset(
                    set(selected_number["block_orders"])
                )
                for other in sorted_number_candidates[1:]
            )
        )
        ambiguous = len(sorted_number_candidates) > 1 and not same_block_majority
        if ambiguous:
            for candidate in sorted_number_candidates:
                candidate["reason"] = "multiple_number_candidates_in_header"
        number_evidence = next(
            iter(selected_number["evidence_by_engine"].values())
        )[0]
        visual_ocr_support = bool(
            set(selected_number["evidence_by_engine"])
            & _TRUSTED_TEXT_ENGINES
        )
        quality_clear = visual_ocr_support and (
            not selected_number["qualities"]
            or max(selected_number["qualities"]) >= 0.78
        )
        handwriting_uncorroborated = (
            bool(selected_number.get("handwriting_detected"))
            and bool(selected_number.get("handwriting_require_agreement", True))
            and set(selected_number["evidence_by_engine"]) == {"vietocr"}
        )
        number = {
            "value": (
                None
                if ambiguous or not quality_clear or handwriting_uncorroborated
                else selected_number["value"]
            ),
            "candidate": None if ambiguous else selected_number["value"],
            "candidates": sorted_number_candidates,
            "excluded_candidates": excluded_signature_candidates,
            "status": (
                "auto_confirmed"
                if not ambiguous and quality_clear and not handwriting_uncorroborated
                else "needs_review"
            ),
            "ambiguity_reason": (
                "multiple_number_candidates_in_header"
                if ambiguous
                else "no_trusted_text_support"
                if not visual_ocr_support
                else "low_ocr_quality"
                if not quality_clear
                else "handwriting_single_engine_requires_review"
                if handwriting_uncorroborated
                else None
            ),
            "evidence": number_evidence["evidence"],
            "block_order": number_evidence["block_order"],
            "supporting_engines": list(
                selected_number["evidence_by_engine"]
            ),
        }
    elif signature_number_candidates:
        number = {
            "value": None,
            "candidate": signature_number_candidates[0]["value"],
            "candidates": signature_number_candidates,
            "excluded_candidates": [],
            "status": "needs_review",
            "ambiguity_reason": "signature_metadata_only",
            "evidence": signature_number_candidates[0]["evidence"],
            "block_order": signature_number_candidates[0]["block_order"],
        }
    elif unparsed_number_lines:
        number = {
            "value": None,
            "candidate": None,
            "candidates": [],
            "excluded_candidates": [],
            "status": "needs_review",
            "ambiguity_reason": "explicit_number_label_unparsed",
            "evidence": unparsed_number_lines[0]["text"],
            "block_order": unparsed_number_lines[0]["block_order"],
            "unparsed_evidence": [
                {
                    "text": line["text"],
                    "engine": line["engine"],
                    "quality": line["quality"],
                    "block_order": line["block_order"],
                }
                for line in unparsed_number_lines
            ],
        }

    date_candidates = {}
    unparsed_date_lines = []
    for line in lines:
        if (
            line["page_number"] != 1
            or line["signature_metadata"]
        ):
            continue
        if not _date_line_has_header_context(line):
            continue
        date_value = _parse_date_value(line["text"])
        if not date_value:
            unparsed_date_lines.append(line)
            continue
        candidate = date_candidates.setdefault(date_value, {
            "value": date_value,
            "evidence_by_engine": {},
            "block_orders": [],
            "qualities": [],
        })
        candidate["evidence_by_engine"].setdefault(line["engine"], []).append({
            "evidence": line["text"],
            "block_order": line["block_order"],
            "page_number": line["page_number"],
            "quality": line["quality"],
        })
        if line["block_order"] not in candidate["block_orders"]:
            candidate["block_orders"].append(line["block_order"])
        if line["quality"] is not None:
            candidate["qualities"].append(float(line["quality"]))
        if line.get("handwriting_detected"):
            candidate["handwriting_detected"] = True
            candidate["handwriting_require_agreement"] = bool(
                line.get("handwriting_require_agreement", True)
            )

    date = None
    if date_candidates:
        ordered_dates = sorted(
            date_candidates.values(),
            key=lambda item: (
                -len(item["evidence_by_engine"]),
                min(
                    evidence["page_number"]
                    for entries in item["evidence_by_engine"].values()
                    for evidence in entries
                ),
                min(item["block_orders"] or [10**9]),
            ),
        )
        selected_date = ordered_dates[0]
        same_block_majority = (
            len(ordered_dates) > 1
            and len(selected_date["evidence_by_engine"]) >= 2
            and all(
                len(other["evidence_by_engine"]) == 1
                and set(other["block_orders"]).issubset(
                    set(selected_date["block_orders"])
                )
                for other in ordered_dates[1:]
            )
        )
        ambiguous = len(ordered_dates) > 1 and not same_block_majority
        date_evidence = next(
            iter(selected_date["evidence_by_engine"].values())
        )[0]
        visual_ocr_support = bool(
            set(selected_date["evidence_by_engine"])
            & _TRUSTED_TEXT_ENGINES
        )
        quality_clear = visual_ocr_support and (
            not selected_date["qualities"]
            or max(selected_date["qualities"]) >= 0.78
        )
        handwriting_uncorroborated = (
            bool(selected_date.get("handwriting_detected"))
            and bool(selected_date.get("handwriting_require_agreement", True))
            and set(selected_date["evidence_by_engine"]) == {"vietocr"}
        )
        accepted = (
            not ambiguous and quality_clear and not handwriting_uncorroborated
        )
        date = {
            "value": selected_date["value"] if accepted else None,
            "candidate": None if ambiguous else selected_date["value"],
            "status": "auto_confirmed" if accepted else "needs_review",
            "ambiguity_reason": (
                "engines_or_regions_disagree_on_issue_date"
                if ambiguous
                else "no_trusted_text_support"
                if not visual_ocr_support
                else "low_ocr_quality"
                if not quality_clear
                else "handwriting_single_engine_requires_review"
                if handwriting_uncorroborated
                else None
            ),
            "evidence": date_evidence["evidence"],
            "block_order": date_evidence["block_order"],
            "engine": next(iter(selected_date["evidence_by_engine"])),
            "supporting_engines": list(
                selected_date["evidence_by_engine"]
            ),
            "candidates": ordered_dates,
        }
    elif unparsed_date_lines:
        date = {
            "value": None,
            "candidate": None,
            "status": "needs_review",
            "ambiguity_reason": "explicit_issue_date_unparsed",
            "evidence": unparsed_date_lines[0]["text"],
            "block_order": unparsed_date_lines[0]["block_order"],
            "supporting_engines": list(dict.fromkeys(
                line["engine"] for line in unparsed_date_lines
            )),
            "candidates": [],
            "unparsed_evidence": [
                {
                    "text": line["text"],
                    "engine": line["engine"],
                    "quality": line["quality"],
                    "block_order": line["block_order"],
                }
                for line in unparsed_date_lines
            ],
        }

    signature_dates = {}
    for line in lines:
        if line["page_role"] != "SIGNATURE_ZONE":
            continue
        folded_line = _normalize(line["text"])
        if not re.search(
            r"NGAY\s+KY|KY BOI|KY SO|THOI GIAN KY|SIGNED",
            folded_line,
        ):
            continue
        date_value = _parse_date_value(line["text"])
        if not date_value:
            continue
        if line["quality"] is not None and float(line["quality"]) < 0.78:
            continue
        signature_dates.setdefault(date_value, []).append(line)
    signature_date = None
    if signature_dates:
        signature_date = {
            "value": next(iter(signature_dates)) if len(signature_dates) == 1 else None,
            "candidate": next(iter(signature_dates)) if len(signature_dates) == 1 else None,
            "status": "auto_confirmed" if len(signature_dates) == 1 else "needs_review",
            "basis": "signature_zone_date_with_signature_marker",
            "evidence": [line["text"] for rows in signature_dates.values() for line in rows],
            "candidates": sorted(signature_dates),
        }

    title_lines = [
        line for line in lines
        if line["page_number"] == 1
        and not line["signature_metadata"]
        and (
            line["label"].lower() in {"doc_title", "title_fallback"}
            or (
                line["label"].lower() == "paragraph_title"
                and line["page_y"] <= 0.28
                and 0.30 <= line["page_xcenter"] <= 0.70
            )
            or (
                line["label"].lower() == "text"
                and line["page_y"] <= 0.22
                and 0.34 <= line["page_xcenter"] <= 0.66
                and line["page_width_fraction"] <= 0.75
            )
        )
    ]
    type_candidates = {}
    uncertain_type_lines = []
    for line in title_lines:
        folded = _normalize(line["text"])
        matched_type = False
        for term, official_type in sorted(
            DOCUMENT_TYPE_LABELS.items(),
            key=lambda item: len(item[0]),
            reverse=True,
        ):
            match = re.match(
                r"^\s*(?:\d+\s*[.)-]\s*)?"
                + re.escape(term)
                + r"\b(?P<rest>.*)$",
                folded,
            )
            if not match:
                continue
            matched_type = True
            rest = match.group("rest").strip(" .:;-")
            if rest and (
                re.match(r"^(?:SO|NO)\b|\d", rest)
                or term == "QUY DINH"
                or line["label"].lower() not in {
                    "doc_title", "title_fallback", "paragraph_title"
                }
            ):
                break
            candidate = type_candidates.setdefault(term, {
                "value": official_type,
                "evidence_by_engine": {},
                "is_standalone": not rest,
                "qualities": [],
            })
            candidate["evidence_by_engine"].setdefault(
                line["engine"], []
            ).append({
                "evidence": line["text"],
                "block_order": line["block_order"],
                "page_number": line["page_number"],
                "quality": line["quality"],
            })
            if line["quality"] is not None:
                candidate["qualities"].append(float(line["quality"]))
            # Use the longest matching title (for example, HỢP ĐỒNG LAO
            # ĐỘNG) instead of also recording its shorter prefix (HỢP ĐỒNG).
            break
        if (
            not matched_type
            and _needs_document_type_ocr_recheck(line["text"])
        ):
            uncertain_type_lines.append(line)

    document_type = None
    if type_candidates:
        ranked_types = sorted(
            type_candidates.values(),
            key=lambda item: (
                "tesseract" not in item["evidence_by_engine"],
                -len(item["evidence_by_engine"]),
                min(
                    evidence["page_number"]
                    for entries in item["evidence_by_engine"].values()
                    for evidence in entries
                ),
                item["value"],
            ),
        )
        selected_type = ranked_types[0]
        ambiguous = len(ranked_types) > 1
        supporting_engines = list(selected_type["evidence_by_engine"])
        visual_ocr_support = bool(
            set(supporting_engines) & {
                "tesseract", "paddleocr", "vietocr", "pdf_text_layer",
                "docx_native_text", "xlsx_native_text",
            }
        )
        quality_clear = visual_ocr_support and (
            not selected_type["qualities"]
            or max(selected_type["qualities"]) >= 0.78
        )
        auto_confirmed = (
            not ambiguous
            and quality_clear
            and (
                len(supporting_engines) >= 2
                or selected_type["is_standalone"]
            )
        )
        evidence = next(
            iter(selected_type["evidence_by_engine"].values())
        )[0]
        document_type = {
            "value": selected_type["value"] if auto_confirmed else None,
            "candidate": None if ambiguous else selected_type["value"],
            "status": "auto_confirmed" if auto_confirmed else "needs_review",
            "evidence": evidence["evidence"],
            "block_order": evidence["block_order"],
            "supporting_engines": supporting_engines,
            "candidates": ranked_types,
            "ambiguity_reason": (
                "engines_disagree_on_document_type"
                if ambiguous
                else "no_trusted_text_support"
                if not visual_ocr_support
                else "low_ocr_quality"
                if not quality_clear
                else None
            ),
        }
    elif uncertain_type_lines:
        document_type = {
            "value": None,
            "candidate": None,
            "status": "needs_review",
            "ambiguity_reason": "document_type_pattern_uncertain",
            "evidence": uncertain_type_lines[0]["text"],
            "block_order": uncertain_type_lines[0]["block_order"],
            "supporting_engines": list(dict.fromkeys(
                line["engine"] for line in uncertain_type_lines
            )),
            "candidates": [],
            "unparsed_evidence": [
                {
                    "text": line["text"],
                    "engine": line["engine"],
                    "quality": line["quality"],
                    "block_order": line["block_order"],
                }
                for line in uncertain_type_lines
            ],
        }

    parent_reference = _parent_document_reference(lines)
    document_signals = _document_domain_and_state(
        source_path or Path(""),
        lines,
    )
    return {
        "issuer": issuer,
        "number": number,
        "date": date,
        "signature_date": signature_date,
        "document_type": document_type,
        "parent_document_reference": parent_reference,
        **document_signals,
        "signature_metadata_observations": [
            {
                "text": line["text"],
                "block_order": line["block_order"],
                "page_number": line["page_number"],
                "page_role": line["page_role"],
                "engine": line["engine"],
            }
            for line in lines
            if line["signature_metadata"]
            and re.search(
                r"\b(?:SO|NO)\s*[:.]?|\bNGAY\b|\bTHOI GIAN KY\b",
                _normalize(line["text"]),
            )
        ],
        "note": "Candidates only; OCR text is not rewritten or treated as verified.",
    }


def _safe_filename_component(
    value: str, fallback: str, max_len: int = 90
) -> str:
    value = unicodedata.normalize("NFC", str(value or ""))
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    if re.fullmatch(
        r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?",
        value,
    ):
        value = "_" + value
    return value[:max(1, int(max_len))].rstrip(" .") or fallback


def _filename_document_type(source_path: Path) -> str | None:
    folded = _normalize(source_path.stem)
    folded = re.sub(
        r"^\s*\d{1,2}[ ./_-]+\d{1,2}[ ./_-]+20\d{2}\b[ ./_-]*",
        "",
        folded,
    )
    folded = re.sub(r"^\s*\d+(?:[.\s_-]+\d+)*[.\s_-]*", "", folded)
    folded = re.sub(r"[^A-Z0-9]+", " ", folded).strip()
    if re.search(r"\bPL(?:[IVXLCDM]+|\d+)\b", folded):
        return "PHỤ LỤC"
    for label, official in sorted(
        DOCUMENT_TYPE_LABELS.items(),
        key=lambda item: len(item[0]),
        reverse=True,
    ):
        clean_label = re.sub(r"[^A-Z0-9]+", " ", label).strip()
        if re.match(r"^" + re.escape(clean_label) + r"(?:\b|$)", folded):
            return official

    name_tokens = folded.split()
    excluded_code_tokens = {
        "VE", "VIEC", "CUA", "KHI", "TRIEN", "KHAI", "THUC", "HIEN",
        "BAN", "HANH", "SO", "NGAY", "THANG", "NAM",
    }
    for date_index in range(1, max(1, len(name_tokens) - 2)):
        date_prefix = name_tokens[:date_index]
        if (
            name_tokens[date_index].isdigit()
            and name_tokens[date_index + 1].isdigit()
            and re.fullmatch(r"20\d{2}", name_tokens[date_index + 2])
            and date_prefix
            and all(
                token not in excluded_code_tokens
                and re.fullmatch(r"[A-Z0-9]{2,12}", token)
                for token in date_prefix
            )
        ):
            title = " ".join(name_tokens[date_index + 3:])
            if re.match(r"^VE VIEC\b", title):
                return "CÔNG VĂN"
            for label, official in sorted(
                DOCUMENT_TYPE_LABELS.items(),
                key=lambda item: len(item[0]),
                reverse=True,
            ):
                clean_label = re.sub(r"[^A-Z0-9]+", " ", label).strip()
                if re.match(r"^" + re.escape(clean_label) + r"(?:\b|$)", title):
                    return official
            break
    for code_length in range(1, min(5, len(name_tokens))):
        code_tokens = name_tokens[:code_length]
        if any(
            token in excluded_code_tokens
            or not re.fullmatch(r"[A-Z0-9]{2,12}", token)
            for token in code_tokens
        ):
            continue
        title = " ".join(name_tokens[code_length:])
        if re.match(r"^VE VIEC\b", title):
            return "CÔNG VĂN"
        for label, official in sorted(
            DOCUMENT_TYPE_LABELS.items(),
            key=lambda item: len(item[0]),
            reverse=True,
        ):
            clean_label = re.sub(r"[^A-Z0-9]+", " ", label).strip()
            if re.match(r"^" + re.escape(clean_label) + r"(?:\b|$)", title):
                return official

    explicit_prefixes = (
        (r"^(?:QD|QUYET DINH)\b", "QUYẾT ĐỊNH"),
        (r"^(?:VBHN|VAN BAN HOP NHAT)\b", "VĂN BẢN HỢP NHẤT"),
        (r"^(?:TTR|TO TRINH)\b", "TỜ TRÌNH"),
        (r"^(?:DA|DE AN)\b", "ĐỀ ÁN"),
        (r"^(?:HDLD|HOP DONG LAO DONG)\b", "HỢP ĐỒNG LAO ĐỘNG"),
        (r"^(?:NQ|NGHI QUYET)\b", "NGHỊ QUYẾT"),
        (r"^(?:ND|NGHI DINH)\b", "NGHỊ ĐỊNH"),
        (r"^HP\b", "HIẾN PHÁP"),
        (r"^(?:HD|HUONG DAN)\b", "HƯỚNG DẪN"),
        (r"^(?:KH|KE HOACH)\b", "KẾ HOẠCH"),
        (r"^(?:TB|THONG BAO)\b", "THÔNG BÁO"),
        (r"^(?:GM|GIAY MOI)\b", "GIẤY MỜI"),
        (r"^(?:BC|BAO CAO)\b", "BÁO CÁO"),
        (r"^(?:CV|CONG VAN)\b", "CÔNG VĂN"),
    )
    for pattern, official in explicit_prefixes:
        if re.match(pattern, folded):
            return official

    if re.search(r"\bND\s+CP\b", folded):
        return "NGHỊ ĐỊNH"
    if re.search(r"(?:^|\s)CV(?:UBND|UB|[A-Z]{2,5})?(?:\s|$)", folded):
        return "CÔNG VĂN"

    if re.search(r"\bKE HOACH\b", folded):
        return "KẾ HOẠCH"
    if "CAM NANG" in folded:
        return "CẨM NANG"
    if "BO BIEU MAU" in folded:
        return "BỘ BIỂU MẪU"
    if "BO PHU LUC" in folded or re.search(r"\bPHU LUC\b", folded):
        return "PHỤ LỤC"
    if re.match(r"^(?:DS\b|DANH SACH\b|DU KIEN DS\b)", folded):
        return "DANH SÁCH"
    if "TRIEN KHAI" in folded and "SNV" in folded:
        return "CÔNG VĂN"
    if any(term in folded for term in (
        "KIEM SOAT THU TUC HANH CHINH",
        "CAM NANG THUC HANH",
    )):
        return "TÀI LIỆU THAM KHẢO"
    if source_path.suffix.lower() in {".xlsx", ".xls", ".xlsm", ".xltx", ".csv", ".tsv"}:
        return "BẢNG BIỂU"
    return None


def _filename_document_number(source_path: Path) -> dict:
    folded = _normalize(source_path.stem)
    candidates = []
    structured_party_plan = re.match(
        r"^(?P<number>[A-Z]\d{1,3}\.\d+-ĐU-KH\.[A-ZĐ0-9]+-\d{1,4}-20\d{2})(?=\s|$)",
        source_path.stem,
        re.I,
    )
    if structured_party_plan:
        candidates.append({
            "value": structured_party_plan.group("number"),
            "evidence": structured_party_plan.group("number"),
            "basis": "structured_document_code_in_source_filename",
        })

    code_first = re.match(
        r"^\s*(?:\d+\.\s*)?(?P<code>HD|KH|QD|NQ|ND)\s+"
        r"(?P<number>\d{1,6})\s+(?P<issuer>BTCTW|UBND|CP)\b",
        folded,
    )
    if code_first:
        number = code_first.group("number")
        code = {"QD": "QĐ", "ND": "NĐ"}.get(
            code_first.group("code"), code_first.group("code")
        )
        issuer = code_first.group("issuer")
        value = (
            f"{number}-{code}/{issuer}"
            if issuer == "BTCTW"
            else f"{number}/{code}-{issuer}"
        )
        candidates.append({
            "value": value,
            "evidence": code_first.group(0).strip(),
            "basis": "document_code_before_number_in_source_filename",
        })

    leading_number = re.match(
        r"^(?P<number>\d{2,6})\s+(?:QUYET DINH|NGHI DINH|NGHI QUYET|"
        r"THONG TU|HUONG DAN|KE HOACH|THONG BAO|GIAY MOI|CONG VAN)\b",
        folded,
    )
    if leading_number:
        candidates.append({
            "value": leading_number.group("number"),
            "evidence": leading_number.group(0).strip(),
            "basis": "leading_number_before_document_type_in_source_filename",
        })

    pattern = re.compile(
        r"(?<![A-Z0-9])(?P<number>\d{1,6})"
        r"(?:[\s._/-]+(?P<year>20\d{2}))?"
        r"(?:[\s._/-]+)?"
        r"(?P<code>VBHN|SNV|NQTW|NQCP|TTR|ND|NQ|TT|QD|HD|KH|BC|TB|GM|CV)"
        r"(?P<tail>(?:[-/][A-Z0-9]*[A-Z][A-Z0-9]*)*)",
        re.I,
    )
    ordinal_heading = re.match(
        r"^\s*\d{1,3}\s*[.)]\s*(?:HD|HUONG DAN)\b", folded
    )
    for match in pattern.finditer(folded):
        if ordinal_heading and match.start() == ordinal_heading.start():
            continue
        prefix = folded[:match.start()]
        if re.search(r"\d{1,2}[-._]\s*$", prefix):
            continue
        number = match.group("number")
        year = match.group("year")
        code = match.group("code").upper()
        code = {
            "ND": "NĐ",
            "QD": "QĐ",
            "NQTW": "NQ-TW",
            "NQCP": "NQ-CP",
        }.get(code, code)
        tail = match.group("tail").upper()
        if year:
            value = f"{number}/{year}/{code}{tail}"
        elif code in {"HD", "NQ-TW", "NQ-CP"}:
            value = f"{number}-{code}{tail}"
        else:
            value = f"{number}/{code}{tail}"
        if not any(_text_key(value) == _text_key(row["value"]) for row in candidates):
            candidates.append({
                "value": value,
                "evidence": match.group(0),
                "basis": "explicit_document_code_in_source_filename",
            })
    return {
        "value": candidates[0]["value"] if len(candidates) == 1 else None,
        "status": (
            "unique_filename_candidate"
            if len(candidates) == 1
            else "ambiguous_filename_candidates"
            if candidates else "missing"
        ),
        "candidates": candidates,
    }


def _filename_issue_date(source_path: Path) -> dict:
    stem = _normalize(source_path.stem)
    candidates = []
    patterns = (
        (
            re.compile(r"(?<!\d)(20\d{2})[-._ ](\d{1,2})[-._ ](\d{1,2})(?!\d)"),
            ("year", "month", "day"),
        ),
        (
            re.compile(r"(?<!\d)(\d{1,2})[-._](\d{1,2})[-._](20\d{2})(?!\d)"),
            ("day", "month", "year"),
        ),
        (
            re.compile(r"\bNGAY\s+(\d{2})(\d{2})(20\d{2})\b", re.I),
            ("day", "month", "year"),
        ),
    )
    for pattern, group_order in patterns:
        for match in pattern.finditer(stem):
            values = dict(zip(group_order, match.groups()))
            try:
                date_value = datetime(
                    int(values["year"]),
                    int(values["month"]),
                    int(values["day"]),
                ).date().isoformat()
            except ValueError:
                continue
            if not any(row["value"] == date_value for row in candidates):
                candidates.append({
                    "value": date_value,
                    "evidence": match.group(0),
                    "basis": "explicit_date_in_source_filename",
                })
    return {
        "value": candidates[0]["value"] if len(candidates) == 1 else None,
        "status": (
            "unique_filename_candidate"
            if len(candidates) == 1
            else "ambiguous_filename_candidates"
            if candidates else "missing"
        ),
        "candidates": candidates,
    }


def _filename_transmittal_prefix(source_path: Path) -> dict | None:
    folded = _normalize(source_path.stem)
    match = re.match(
        r"^(?P<number>\d{3,})_"
        r"(?P<code>[A-Z]{2,}(?:-[A-Z0-9]{2,})*)_"
        r"(?P<date>\d{2}-\d{2}-20\d{2})_"
        r"(?P<rest>.+)$",
        folded,
    )
    if not match:
        return None
    try:
        package_date = datetime.strptime(
            match.group("date"), "%d-%m-%Y"
        ).date().isoformat()
    except ValueError:
        return None
    return {
        "package_number": f"{match.group('number')}/{match.group('code')}",
        "package_date": package_date,
        "package_month": datetime.strptime(
            package_date, "%Y-%m-%d"
        ).strftime("%m-%Y"),
        "rest": match.group("rest").strip(),
    }


def _filename_transmittal_attachment(source_path: Path) -> dict | None:
    prefix = _filename_transmittal_prefix(source_path)
    if not prefix:
        return None
    ordinal_match = re.match(r"^(?P<ordinal>\d{1,2})\.\s+", prefix["rest"])
    if not ordinal_match:
        return None
    return {
        "kind": "numbered_transmittal_attachment",
        "package_number": prefix["package_number"],
        "package_date": prefix["package_date"],
        "package_month": prefix["package_month"],
        "attachment_ordinal": int(ordinal_match.group("ordinal")),
        "evidence": f"{prefix['package_number']} {ordinal_match.group(0).strip()}",
        "basis": "numbered_attachment_after_transmittal_prefix",
    }


def _issuer_candidate_evidence_score(
    candidate: dict, blocks_by_order: dict
) -> tuple:
    label_scores = {
        "header": 5,
        "doc_title": 4,
        "title_fallback": 3,
        "paragraph_title": 2,
        "text": 1,
    }
    evidence_rows = [
        row
        for rows in (candidate.get("evidence_by_engine") or {}).values()
        for row in rows
    ]
    contexts = []
    for evidence in evidence_rows:
        block = blocks_by_order.get(evidence.get("block_order"), {})
        label = str(block.get("label") or "").lower()
        page = int(evidence.get("page_number") or block.get("page_number") or 1)
        contexts.append((
            label_scores.get(label, 0) + (2 if page == 1 else 0),
            -page,
            -int(evidence.get("block_order") or 0),
        ))
    best_context = max(contexts, default=(0, 0, 0))
    return (
        best_context[0],
        int(candidate.get("engine_agreement_count") or 0),
        float(candidate.get("similarity") or 0),
        best_context[1],
        best_context[2],
    )


def _filename_matches_organization(
    source_path: Path, candidate: dict, organization: dict | None
) -> bool:
    filename = _normalize(source_path.stem)
    filename_tokens = set(re.findall(r"[A-Z0-9]+", filename))
    filename_compact = re.sub(r"[^A-Z0-9]", "", filename)
    official_name = str(candidate.get("official_name") or "")
    aliases = (organization or {}).get("aliases") or []
    values = [official_name, *(aliases if isinstance(aliases, list) else [])]
    for value in values:
        normalized_value = _normalize(str(value or "")).strip()
        compact = re.sub(r"[^A-Z0-9]", "", normalized_value)
        if len(compact) >= 8 and compact in filename_compact:
            return True
        if len(compact) >= 4 and (
            compact in filename_tokens
            or re.search(
                rf"(?<![A-Z0-9]){re.escape(normalized_value)}(?![A-Z0-9])",
                filename,
            )
        ):
            return True

    tokens = _normalize(official_name).split()
    location_tokens = {
        "TINH", "THANH", "PHO", "XA", "PHUONG", "HUYEN", "QUAN",
        "THI", "DAC", "KHU",
    }
    agency_tokens = []
    for token in tokens:
        if token in location_tokens:
            break
        agency_tokens.append(token)
    acronym = "".join(token[0] for token in agency_tokens if token)
    return len(acronym) >= 3 and acronym in filename_tokens


_ISSUER_SUFFIX_RULES = (
    (r"TT[-/]BTP$", {"BO TU PHAP"}),
    (r"VBHN[-/]BTP$", {"BO TU PHAP"}),
    (r"HD[-/]BTCTW$", {"BAN TO CHUC TRUNG UONG"}),
    (r"QD[-/]BTCTW$", {"BAN TO CHUC TRUNG UONG"}),
    (r"ND[-/]CP$", {"CHINH PHU"}),
    (r"NQ[-/]CP$", {"CHINH PHU"}),
    (r"GM[-/]TTCUDVSNC$", {"TTCUDVSNC"}),
    (r"[-/]TTCUDVSNC$", {"TTCUDVSNC"}),
)


def _issuer_from_number_suffix(
    number_values: list[str], organizations: list[dict],
    issuer_context: str = "",
) -> str | None:
    """Resolve a known issuing-code suffix only with unique locality context.

    The suffix never changes OCR text. A local authority suffix is accepted
    only when the document header also identifies exactly one locality.
    """
    normalized_values = [_normalize(value) for value in number_values if value]
    context = _normalize(issuer_context)
    if any(
        re.search(r"(?:KH|BC)[-/]BCDDU$|[-/]DU$", value)
        for value in normalized_values
    ):
        location_tokens = {
            token for token in re.findall(r"\b(?:PHUONG|XA|TINH|TP|THANH PHO)\s+[A-Z]+(?:\s+[A-Z]+)?", context)
        }
        local_party_matches = []
        for organization in organizations:
            if not isinstance(organization, dict) or not organization.get("name"):
                continue
            name = _normalize(str(organization["name"]))
            if "DANG UY" not in name:
                continue
            if location_tokens and any(token in name for token in location_tokens):
                local_party_matches.append(str(organization["name"]))
        local_party_matches = list(dict.fromkeys(local_party_matches))
        if len(local_party_matches) == 1:
            return local_party_matches[0]

    if any(re.search(r"NQ[-/]TW$", value) for value in normalized_values):
        target_aliases = (
            {"BO CHINH TRI"}
            if "BO CHINH TRI" in context
            else {"BAN CHAP HANH TRUNG UONG", "BAN CHAP HANH TRUNG UONG DANG"}
        )
        matched = []
        for organization in organizations:
            if not isinstance(organization, dict) or not organization.get("name"):
                continue
            aliases = organization.get("aliases") or []
            if not isinstance(aliases, list):
                aliases = [aliases]
            if any(
                _normalize(str(value)) in target_aliases
                for value in [organization.get("name"), *aliases]
            ):
                matched.append(str(organization["name"]))
        matched = list(dict.fromkeys(matched))
        if len(matched) == 1:
            return matched[0]

    for pattern, target_aliases in _ISSUER_SUFFIX_RULES:
        if not any(re.search(pattern, value) for value in normalized_values):
            continue
        matched = []
        for organization in organizations:
            if not isinstance(organization, dict) or not organization.get("name"):
                continue
            aliases = organization.get("aliases") or []
            if not isinstance(aliases, list):
                aliases = [aliases]
            values = [organization.get("name"), *aliases]
            matched_targets = [
                target
                for target in target_aliases
                if any(
                    _normalize(str(value)) == target
                    or _normalize(str(value)).startswith(target + " ")
                    for value in values
                )
            ]
            if "TTCUDVSNC" in matched_targets:
                locality = re.search(
                    r"\b((?:XA|PHUONG|DAC KHU)\s+.+)$",
                    _normalize(str(organization["name"])),
                )
                locality_phrase = locality.group(1).strip() if locality else ""
                if not locality_phrase or not re.search(
                    rf"(?<![A-Z0-9]){re.escape(locality_phrase)}(?![A-Z0-9])",
                    context,
                ):
                    continue
            if matched_targets:
                matched.append(str(organization["name"]))
        matched = list(dict.fromkeys(matched))
        if len(matched) == 1:
            return matched[0]
    return None


def _plausible_raw_issuer_candidate(value: str) -> bool:
    normalized = _normalize(value)
    if not normalized or len(normalized.split()) > 10:
        return False
    if re.search(r"[.!?;]", value):
        return False
    if re.match(
        r"^(?:BO BIEU|BO PHU LUC|BIEU MAU|PHU LUC|DANH SACH|BANG TONG HOP)\b",
        normalized,
    ):
        return False
    return True


def _best_effort_issuer(
    source_path: Path,
    fields: dict,
    blocks: list[dict],
    organizations: list[dict],
) -> tuple[str, str, bool]:
    issuer = fields.get("issuer") or {}
    number_field = fields.get("number") or {}
    filename_number = _filename_document_number(source_path)
    suffix_values = [
        str(value)
        for value in [
            number_field.get("value"),
            *(candidate.get("value") for candidate in number_field.get("candidates", [])
              if isinstance(candidate, dict)),
            filename_number.get("value"),
            *(candidate.get("value") for candidate in filename_number.get("candidates", [])
              if isinstance(candidate, dict)),
        ]
        if value
    ]
    center_suffix = any(
        re.search(r"(?:^|[-/])TTCUDVSNC$", _normalize(value))
        for value in suffix_values
    )
    number_suffix_issuer = (
        _issuer_from_number_suffix(
            suffix_values,
            organizations,
            "\n".join(
                str(block.get("recognized_text") or "")
                for block in blocks
                if block.get("page_number", 1) == 1
            ),
        )
        if center_suffix else None
    )
    if number_suffix_issuer:
        provisional_suffix_match = any(
            isinstance(organization, dict)
            and _identity_key(str(organization.get("name") or ""))
            == _identity_key(number_suffix_issuer)
            and organization.get("verification_status")
            == "model_alias_requires_local_confirmation"
            for organization in organizations
        )
        return (
            number_suffix_issuer,
            (
                "document_number_suffix_and_locality_provisional_catalog"
                if provisional_suffix_match else
                "document_number_suffix_and_locality_yaml_confirmed"
            ),
            not provisional_suffix_match,
        )
    if (
        issuer.get("status") == "auto_confirmed"
        and issuer.get("candidate_scope") == "specific_authority"
        and issuer.get("value")
    ):
        return issuer["value"], "ocr_yaml_auto_confirmed", True

    candidates = [
        row for row in issuer.get("candidates", [])
        if isinstance(row, dict) and row.get("official_name")
    ]
    if candidates:
        organizations_by_name = {
            _identity_key(str(row.get("name") or "")): row
            for row in organizations
            if isinstance(row, dict) and row.get("name")
        }
        acronym_matches = [
            row for row in candidates
            if _filename_matches_organization(
                source_path,
                row,
                organizations_by_name.get(
                    _identity_key(str(row.get("official_name") or ""))
                ),
            )
        ]
        if len(acronym_matches) == 1:
            return (
                acronym_matches[0]["official_name"],
                "filename_disambiguated_yaml_candidate",
                False,
            )
        specific = [
            row for row in candidates
            if row.get("candidate_scope") == "specific_authority"
        ]
        ranked = specific or candidates
        blocks_by_order = {
            block.get("order"): block for block in blocks
        }
        ranked.sort(
            key=lambda row: _issuer_candidate_evidence_score(
                row, blocks_by_order
            ),
            reverse=True,
        )
        if len(ranked) == 1 or (
            _issuer_candidate_evidence_score(ranked[0], blocks_by_order)
            > _issuer_candidate_evidence_score(ranked[1], blocks_by_order)
        ):
            return (
                ranked[0]["official_name"],
                "best_context_yaml_candidate",
                False,
            )

    legal_number_values = []
    if number_field.get("status") == "auto_confirmed" and number_field.get("value"):
        legal_number_values.append(str(number_field["value"]))
    if filename_number.get("value"):
        legal_number_values.append(str(filename_number["value"]))
    document_type = fields.get("document_type") or {}
    legal_types = {
        str(document_type.get("value") or "").upper(),
        str(document_type.get("candidate") or "").upper(),
        str(_filename_document_type(source_path) or "").upper(),
    }
    known_legal_authorities = {
        "HIẾN PHÁP": "QUỐC HỘI",
        "NGHỊ ĐỊNH": "CHÍNH PHỦ",
    }
    for legal_type, authority_name in known_legal_authorities.items():
        if legal_type not in legal_types:
            continue
        authority = next(
            (
                str(row.get("name"))
                for row in organizations
                if isinstance(row, dict)
                and _normalize(str(row.get("name") or "")) == _normalize(authority_name)
            ),
            authority_name,
        )
        return authority, "legal_document_type", False
    if (
        legal_types & {"NGHỊ QUYẾT", "NGHỊ ĐỊNH"}
        and any(
            re.search(r"\b(?:ND|NQ)\s*[-/]\s*CP\b", _normalize(value))
            for value in legal_number_values
        )
    ):
        government = next(
            (
                str(row.get("name"))
                for row in organizations
                if isinstance(row, dict)
                and _normalize(str(row.get("name") or "")) == "CHINH PHU"
            ),
            "CHÍNH PHỦ",
        )
        return government, "document_number_suffix", False

    suffix_values = list(legal_number_values)
    suffix_values.extend(
        str(candidate.get("value") or "")
        for candidate in (number_field.get("candidates") or [])
        if isinstance(candidate, dict)
    )
    suffix_values.extend(
        str(candidate.get("value") or "")
        for candidate in filename_number.get("candidates", [])
        if isinstance(candidate, dict)
    )
    issuer_context = "\n".join(
        str(block.get("recognized_text") or "")
        for block in blocks
        if block.get("page_number", 1) == 1
    )
    suffix_issuer = _issuer_from_number_suffix(
        suffix_values, organizations, issuer_context
    )
    if suffix_issuer:
        return suffix_issuer, "document_number_suffix_yaml_candidate", False

    raw_candidate = issuer.get("candidate")
    if (
        raw_candidate
        and issuer.get("candidate_scope") in {"specific_authority", "raw_ocr_header"}
        and (
            issuer.get("candidate_scope") == "specific_authority"
            or _plausible_raw_issuer_candidate(str(raw_candidate))
        )
    ):
        return raw_candidate, "unconfirmed_ocr_candidate", False

    filename = _normalize(source_path.stem)
    if any(
        re.search(r"KH[-/]UBND$", _normalize(value))
        for value in suffix_values
    ):
        return "ỦY BAN NHÂN DÂN", "generic_authority_from_document_number", False
    if re.search(r"(?:^|[-/])DU[-/.]", filename):
        return "ĐẢNG ỦY", "generic_authority_from_source_filename", False
    if re.search(r"\b(?:NQ|ND)\s*[-/]?\s*CP\b", filename):
        government = next(
            (
                str(row.get("name"))
                for row in organizations
                if isinstance(row, dict)
                and _normalize(str(row.get("name") or "")) == "CHINH PHU"
            ),
            "CHÍNH PHỦ",
        )
        return government, "document_number_suffix", False

    specific = [
        row for row in organizations
        if isinstance(row, dict)
        and row.get("name")
        and not _generic_authority(str(row["name"]))
    ]
    filename_candidates = []
    for row in specific:
        candidate = {"official_name": row["name"]}
        if _filename_matches_organization(source_path, candidate, row):
            filename_candidates.append(str(row["name"]))
    filename_candidates = list(dict.fromkeys(filename_candidates))
    if len(filename_candidates) == 1:
        return filename_candidates[0], "filename_yaml_alias", False

    generic_candidates = [
        row for row in candidates
        if row.get("candidate_scope") == "generic_template"
    ]
    if len(generic_candidates) == 1:
        return (
            generic_candidates[0]["official_name"],
            "generic_yaml_candidate",
            False,
        )
    return "CHƯA XÁC ĐỊNH", "no_unique_issuer_evidence", False


_LOCAL_AUTHORITY_PATTERN = re.compile(
    r"^(?:(?:UY BAN NHAN DAN|UBND|HOI DONG NHAN DAN|HDND)\s+"
    r"(?:XA|PHUONG|DAC KHU)\b|"
    r"(?:UY BAN NHAN DAN|UBND|HOI DONG NHAN DAN|HDND)\s+CAP XA\b)"
)


def _local_administrative_header_evidence(blocks: list[dict]) -> str | None:
    for block in blocks:
        if block.get("page_number", 1) not in {1, "1"}:
            continue
        page_role = str(block.get("page_role") or "").upper()
        label = _normalize(str(block.get("label") or ""))
        if not page_role.startswith("HEADER") and label not in {
            "HEADER",
            "LETTERHEAD",
        }:
            continue

        fragments = [
            line.split("|", 1)[0].strip()
            for line in str(block.get("recognized_text") or "").splitlines()
        ]
        fragments = [fragment for fragment in fragments if fragment]
        for index in range(len(fragments)):
            evidence = " ".join(fragments[index:index + 2])
            if _LOCAL_AUTHORITY_PATTERN.match(_normalize(evidence)):
                return evidence
    return None


_CENTRAL_AUTHORITY_PATTERN = re.compile(
    r"^(?:QUOC HOI|CHU TICH NUOC|CHINH PHU|THU TUONG CHINH PHU|"
    r"BO\b|VAN PHONG CHINH PHU|BAN CHAP HANH TRUNG UONG|"
    r"BAN BI THU|BAN TO CHUC TRUNG UONG|UY BAN THUONG VU QUOC HOI|"
    r"UY BAN DAN TOC|TOA AN NHAN DAN TOI CAO|"
    r"VIEN KIEM SAT NHAN DAN TOI CAO|"
    r"DAI HOI DAI BIEU TOAN QUOC)\b"
)


def _disambiguate_parent_jurisdiction(
    candidates: list[dict],
    document_text: str = "",
    default_jurisdiction: str | None = None,
) -> dict | None:
    if len(candidates) <= 1:
        return candidates[0] if candidates else None
    normalized_text = re.sub(r"[./-]+", " ", _normalize(document_text))
    if normalized_text:
        matched = []
        for parent in candidates:
            name = _normalize(str(parent.get("name") or ""))
            core = re.sub(r"^(?:TINH|THANH PHO)\s+", "", name).strip()
            patterns = [core] if core else []
            if core == "HO CHI MINH":
                patterns.extend(["TP HCM", "TPHCM", "TP HO CHI MINH"])
            if any(
                re.search(rf"(?<![A-Z0-9]){re.escape(p)}(?![A-Z0-9])", normalized_text)
                for p in patterns
            ):
                matched.append(parent)
        if len(matched) == 1:
            return matched[0]
    if default_jurisdiction:
        default_norm = _normalize(default_jurisdiction).strip()
        default_core = re.sub(r"^(?:TINH|THANH PHO)\s+", "", default_norm).strip()
        for parent in candidates:
            p_norm = _normalize(str(parent.get("name") or "")).strip()
            p_core = re.sub(r"^(?:TINH|THANH PHO)\s+", "", p_norm).strip()
            if default_norm == p_norm or (default_core and default_core == p_core):
                return parent
    return None


def _issuer_administrative_hierarchy(
    issuer_name: str,
    hierarchy: dict,
    document_text: str = "",
    default_jurisdiction: str | None = None,
) -> dict | None:
    normalized = _normalize(issuer_name).strip()
    parents_by_organization = hierarchy.get("parents_by_organization", {})
    if (
        _LOCAL_AUTHORITY_PATTERN.search(normalized)
        or _identity_key(issuer_name) in parents_by_organization
    ):
        parents = parents_by_organization.get(_identity_key(issuer_name), [])
        unique_parents = {
            (parent["name"], parent["level"]): parent
            for parent in parents
            if isinstance(parent, dict)
            and isinstance(parent.get("name"), str)
            and parent.get("level") in {"province", "city"}
        }
        if len(unique_parents) == 1:
            parent = next(iter(unique_parents.values()))
            return {
                "level": "commune",
                "parent": parent,
                "parent_candidates": [parent],
            }
        resolved_parent = _disambiguate_parent_jurisdiction(
            list(unique_parents.values()),
            document_text=document_text,
            default_jurisdiction=default_jurisdiction,
        )
        if resolved_parent is not None:
            return {
                "level": "commune",
                "parent": resolved_parent,
                "parent_candidates": [resolved_parent],
            }
        return {
            "level": "commune",
            "parent": None,
            "parent_candidates": sorted(
                unique_parents.values(),
                key=lambda row: row["name"].casefold(),
            ),
            "review_reason": (
                "ambiguous_administrative_parent"
                if unique_parents else "missing_administrative_parent"
            ),
        }

    matched_jurisdictions = []
    for jurisdiction in hierarchy.get("jurisdictions", []):
        name = _normalize(str(jurisdiction.get("name") or ""))
        core_name = re.sub(r"^(?:TINH|THANH PHO)\s+", "", name).strip()
        if core_name and re.search(
            rf"(?<![A-Z0-9]){re.escape(core_name)}(?![A-Z0-9])",
            normalized,
        ):
            matched_jurisdictions.append(jurisdiction)
    if len(matched_jurisdictions) == 1:
        parent = matched_jurisdictions[0]
        return {
            "level": parent["level"],
            "parent": parent,
            "parent_candidates": [parent],
        }
    if len(matched_jurisdictions) > 1:
        return None
    if (
        _CENTRAL_AUTHORITY_PATTERN.search(normalized)
        and not normalized.startswith("BO CHI HUY QUAN SU")
    ):
        return {
            "level": "central",
            "parent": None,
            "parent_candidates": [],
        }
    return None


def _batch_issuer_hints(entries: list[dict], organizations: list[dict]) -> dict:
    grouped = {}
    for entry in entries:
        source_path = Path(str(entry.get("source_path") or ""))
        number = _filename_document_number(source_path)
        if not number.get("value") or not re.fullmatch(
            r"\d{3,}/SNV-TCBC", _normalize(number["value"])
        ):
            continue
        folded_name = _normalize(source_path.stem)
        if "BTCTW" in folded_name:
            continue
        layout = (
            (entry.get("diagnostics") or {}).get("layout_ocr") or {}
        )
        fields = layout.get("field_candidates") or {}
        issuer_name, basis, _ = _best_effort_issuer(
            source_path,
            fields,
            layout.get("blocks") or [],
            organizations,
        )
        if (
            basis not in {
                "ocr_yaml_auto_confirmed",
                "filename_disambiguated_yaml_candidate",
                "filename_yaml_alias",
            }
            or issuer_name == "CHƯA XÁC ĐỊNH"
            or _generic_authority(issuer_name)
        ):
            continue
        grouped.setdefault(number["value"], {}).setdefault(
            issuer_name, []
        ).append({
            "source_path": str(source_path),
            "basis": basis,
            "number_evidence": number["candidates"],
        })

    hints = {}
    for number, authorities in grouped.items():
        if len(authorities) != 1:
            continue
        issuer_name, evidence = next(iter(authorities.items()))
        hints[number] = {
            "official_name": issuer_name,
            "reference_number": number,
            "evidence": evidence,
        }
    return hints


def _looks_like_person_name_title(text: str) -> bool:
    folded = _normalize(text)
    tokens = folded.split()
    common_surnames = {
        "BUI", "DANG", "DINH", "DO", "DUONG", "HO", "HOANG", "HUYNH",
        "LE", "LY", "NGO", "NGUYEN", "PHAM", "PHAN", "TRAN", "TRUONG",
        "VO", "VU",
    }
    common_middle_names = {
        "ANH", "DUC", "HUU", "MINH", "NGOC", "QUOC", "THANH", "THI",
        "VAN", "XUAN",
    }
    return (
        3 <= len(tokens) <= 5
        and tokens[0] in common_surnames
        and bool(set(tokens[1:-1]) & common_middle_names)
        and all(token.isalpha() for token in tokens)
    )


def _temporary_summary_candidate(
    blocks: list[dict], issuer_name: str | None = None
) -> str | None:
    candidates = []
    issuer_tokens = set(re.findall(r"[A-Z0-9]+", _normalize(issuer_name or "")))
    for block in blocks:
        if block.get("likely_signature_metadata"):
            continue
        if int(block.get("page_number") or 1) != 1:
            continue
        label = str(block.get("label") or "").lower()
        if label not in {
            "doc_title", "paragraph_title", "title_fallback", "text"
        }:
            continue
        top = (block.get("bbox_normalized") or [0, 0])[1]
        if top > 0.35:
            continue
        if label == "text" and not 0.15 <= top <= 0.24:
            continue
        reports = block.get("ocr_candidates") or [{
            "engine": block.get("ocr_engine", "tesseract"),
            "quality": None,
            "recognized_text": block.get("recognized_text", ""),
        }]
        for report in reports:
            title_lines = []
            for line in str(report.get("recognized_text") or "").splitlines():
                candidate = re.sub(r"\s+", " ", line).strip(" \t-–:;.")
                folded = _normalize(candidate)
                compact = re.sub(r"[^A-Z0-9]", "", folded)
                if len(candidate) < 10 or len(candidate) > 180:
                    continue
                if _looks_like_person_name_title(candidate):
                    continue
                if (
                    re.match(
                        r"^(?:[-–•*]\s*|CAN CU\b|CUA\b|"
                        r"CA\s+(?:BAN|BO|CHINH PHU)\b)",
                        folded,
                    )
                    or re.search(
                        r"CONG\s+THONG\s+TIN\s+(?:DIEN|DN)\s+TU",
                        folded,
                    )
                ):
                    continue
                if re.match(
                    r"^(?:(?:CHUONG|PHAN|MUC|DIEU|DIU)\s+)?"
                    r"(?:[IVXLCDM]{1,6}|[0-9]+(?:\.[0-9]+)*)"
                    r"(?:[.)\s:-]|$)",
                    folded,
                ):
                    continue
                if re.match(
                    r"^(?:LAN THU?|KY HOP THU?)\s+"
                    r"(?:[IVXLCDM]+|\d+)\b",
                    folded,
                ):
                    continue
                if re.match(
                    r"^(?:DE AN|NGHI QUYET|NGHI DINH|QUYET DINH|"
                    r"KE HOACH|THONG BAO)\s+(?:SO\s+)?\d+\b.*[,;].*"
                    r"\b(?:DE AN|NGHI QUYET|NGHI DINH|QUYET DINH|"
                    r"KE HOACH|THONG BAO)\s+(?:SO\s+)?\d+\b",
                    folded,
                ):
                    continue
                if any(
                    compact.startswith(phrase)
                    or SequenceMatcher(None, compact, phrase).ratio() >= threshold
                    for phrase, threshold in (
                        ("CONGHOAXAHOICHUNGHIAVIETNAM", 0.72),
                        ("DOCLAPTUDOHANHPHUC", 0.72),
                        ("DOCLAPTUDOHANH", 0.70),
                    )
                ):
                    continue
                if any(
                    term != "QUY DINH"
                    and re.match(r"^\s*" + re.escape(term) + r"\b", folded)
                    for term in DOCUMENT_TYPE_LABELS
                ) or re.fullmatch(r"\s*QUY DINH\s*[.:;-]?\s*", folded):
                    continue
                if (
                    _is_issue_date_line(candidate)
                    or _NUMBER_FIELD_START_RE.match(candidate)
                    or (
                        _is_issuer_header_query(candidate)
                        and not re.match(r"^BAN HANH\b", folded)
                    )
                    or re.match(
                        r"^(?:TRUONG|PHO|CHU TICH|BI THU|PHO BI THU|"
                        r"GIAM DOC|PHO GIAM DOC|CHANH VAN PHONG)\b",
                        folded,
                    )
                ):
                    continue
                words = re.findall(r"[A-Za-zÀ-ỹĐđ]{2,}", candidate)
                letters = sum(character.isalpha() for character in candidate)
                if len(words) < 3 or letters / max(len(candidate), 1) < 0.55:
                    continue
                candidate_words = re.findall(r"[A-Z0-9]+", folded)
                candidate_tokens = set(candidate_words)
                issuer_overlap = candidate_tokens & issuer_tokens
                issuer_word_count = len(
                    re.findall(r"[A-Z0-9]+", _normalize(issuer_name or ""))
                )
                issuer_prefix = "".join(
                    candidate_words[:issuer_word_count]
                )
                issuer_compact = re.sub(
                    r"[^A-Z0-9]", "", _normalize(issuer_name or "")
                )
                if (
                    len(issuer_overlap) >= 2
                    and len(issuer_overlap) / max(len(candidate_tokens), 1) >= 0.5
                ):
                    continue
                if issuer_prefix and SequenceMatcher(
                    None, issuer_prefix, issuer_compact
                ).ratio() >= 0.72:
                    continue
                if _text_quality(candidate) < 0.78:
                    continue
                title_lines.append(candidate)
            if not title_lines:
                continue
            summary = " ".join(title_lines)
            quality = report.get("quality")
            candidates.append((
                {
                    "doc_title": 0,
                    "paragraph_title": 1,
                    "title_fallback": 2,
                    "text": 3,
                }[label],
                top,
                block.get("page_number", 1),
                str(report.get("engine") or "tesseract").lower() != "tesseract",
                -(float(quality) if quality is not None else 0.9),
                block.get("order") or 0,
                summary,
            ))
    if not candidates:
        return None
    return min(candidates)[-1]


def _is_template_category_candidate(
    has_date: bool,
    has_number: bool,
    is_draft: bool,
    is_academic: bool,
    document_type: str,
) -> bool:
    legal_document_types = {
        "HIEN PHAP",
        "LUAT",
        "PHAP LENH",
        "NGHI DINH",
        "NGHI QUYET",
        "THONG TU",
        "HOP DONG",
        "HOP DONG LAO DONG",
    }
    return (
        not has_date
        and not has_number
        and not is_draft
        and not is_academic
        and _normalize(document_type) not in legal_document_types
    )


def _temporary_classification_preview(
    source_path: Path,
    fields: dict,
    blocks: list[dict],
    config: dict,
    batch_issuer_hints: dict | None = None,
) -> dict:
    issuer = fields.get("issuer") or {}
    document_type = fields.get("document_type") or {}
    number = fields.get("number") or {}
    date = fields.get("date") or {}
    signature_date = fields.get("signature_date") or {}
    parent_reference = fields.get("parent_document_reference") or {}
    document_domain = fields.get("document_domain") or {}
    document_state = fields.get("document_state") or {}
    is_academic_candidate = document_domain.get("value") == "academic"
    is_draft_candidate = document_state.get("value") == "draft_candidate"
    organizations = config.get("organizations", [])
    issuer_name, issuer_basis, issuer_confirmed = _best_effort_issuer(
        source_path, fields, blocks, organizations
    )
    local_header_evidence = (
        None
        if is_academic_candidate
        else _local_administrative_header_evidence(blocks)
    )
    if not issuer_confirmed and local_header_evidence:
        local_match = _match_issuer_from_catalog(
            local_header_evidence, organizations
        )
        if (
            local_match
            and local_match[1] >= 98.0
            and _text_key(local_header_evidence)
            == _text_key(local_match[2])
        ):
            issuer_name = local_match[0]
            issuer_basis = "local_header_yaml_auto_confirmed"
            issuer_confirmed = True
    parent_issuer_evidence = str(
        parent_reference.get("issuer_candidate") or ""
    ).strip()
    if not issuer_confirmed and parent_issuer_evidence:
        parent_issuer_match = _match_issuer_from_catalog(
            parent_issuer_evidence, organizations
        )
        if (
            parent_issuer_match
            and parent_issuer_match[1] >= 98.0
            and _normalize(parent_issuer_evidence)
            == _normalize(parent_issuer_match[2])
        ):
            issuer_name = parent_issuer_match[0]
            issuer_basis = "parent_reference_yaml_auto_confirmed"
            issuer_confirmed = True
    filename_issuer_header_conflict = bool(
        local_header_evidence
        and issuer_basis in {
            "filename_yaml_alias",
            "filename_disambiguated_yaml_candidate",
        }
        and _normalize(issuer_name) not in _normalize(local_header_evidence)
    )
    filename_number = _filename_document_number(source_path)
    transmittal_prefix = _filename_transmittal_prefix(source_path)
    transmittal_attachment = _filename_transmittal_attachment(source_path)
    batch_issuer_hint = (
        (batch_issuer_hints or {}).get(filename_number.get("value"))
        if filename_number.get("value") else None
    )
    if (
        issuer_basis == "no_unique_issuer_evidence"
        and not issuer.get("candidates")
        and (
            not issuer.get("candidate")
            or not _plausible_raw_issuer_candidate(
                str(issuer.get("candidate") or "")
            )
        )
        and batch_issuer_hint
    ):
        issuer_name = batch_issuer_hint["official_name"]
        issuer_basis = "same_number_package_yaml_candidate"
    document_text_context = "\n".join(
        str(block.get("recognized_text") or "")
        for block in blocks
        if int(block.get("page_number") or 1) <= 2
    )
    default_jurisdiction = (
        config.get("organization", {}).get("default_jurisdiction")
    )
    administrative_hierarchy = _issuer_administrative_hierarchy(
        issuer_name,
        config.get("_administrative_hierarchy", {}),
        document_text=document_text_context,
        default_jurisdiction=default_jurisdiction,
    )
    summary_candidate = _temporary_summary_candidate(blocks, issuer_name)
    has_page_title_candidate = bool(summary_candidate)
    if is_draft_candidate:
        summary_candidate = (summary_candidate or source_path.stem) + " (DỰ THẢO)"
    filename_type = _filename_document_type(source_path)
    type_confirmed = (
        document_type.get("status") == "auto_confirmed"
        and bool(document_type.get("value"))
        and not is_academic_candidate
    )
    if is_academic_candidate:
        type_name = "LUẬN VĂN"
        type_basis = "academic_document_candidate"
    elif type_confirmed:
        type_name = document_type["value"]
        type_basis = "ocr_auto_confirmed"
    elif filename_type:
        type_name = filename_type
        type_basis = "source_filename"
    elif document_type.get("candidate") or document_type.get("value"):
        type_name = document_type.get("candidate") or document_type["value"]
        type_basis = "ocr_candidate"
    else:
        type_name = "TÀI LIỆU KHÁC"
        type_basis = "file_type_fallback"

    filename_date = _filename_issue_date(source_path)
    source_filename_date = filename_date.get("value")
    header_date_value = (
        date.get("value") if date.get("status") == "auto_confirmed" else None
    )
    signature_date_value = (
        signature_date.get("value")
        if signature_date.get("status") == "auto_confirmed" else None
    )
    ocr_date_value = signature_date_value or header_date_value
    ocr_date_candidate = date.get("candidate")
    if signature_date_value:
        ocr_date_candidate = signature_date_value
    ocr_date_observed = ocr_date_value or ocr_date_candidate
    filename_date_from_transmittal_prefix = bool(
        transmittal_prefix
        and source_filename_date
        and source_filename_date == transmittal_prefix["package_date"]
        and ocr_date_value
        and ocr_date_value != transmittal_prefix["package_date"]
    )
    filename_date_conflict = bool(
        ocr_date_observed
        and source_filename_date
        and ocr_date_observed != source_filename_date
        and not filename_date_from_transmittal_prefix
    )
    if transmittal_attachment:
        if (
            ocr_date_value
            and ocr_date_value != transmittal_attachment["package_date"]
        ):
            selected_date = ocr_date_value
            date_basis = "ocr_auto_confirmed_overrode_transmittal_date"
        else:
            selected_date = None
            date_basis = "transmittal_package_month"
    else:
        if signature_date_value:
            selected_date = signature_date_value
            date_basis = "signature_zone_signed_date"
        elif ocr_date_value:
            selected_date = ocr_date_value
            date_basis = "ocr_auto_confirmed"
        elif source_filename_date:
            selected_date = source_filename_date
            date_basis = "source_filename"
        elif parent_reference.get("date"):
            selected_date = parent_reference["date"]
            date_basis = "parent_document_inheritance_candidate"
        else:
            selected_date = None
            date_basis = "missing"
        if filename_date_from_transmittal_prefix:
            date_basis = "ocr_auto_confirmed_overrode_transmittal_package"
        elif filename_date_conflict:
            date_basis = (
                "ocr_auto_confirmed_filename_conflict"
                if selected_date == ocr_date_value else
                "source_filename_overrode_conflicting_ocr_candidate"
                if selected_date == source_filename_date else
                "parent_inheritance_conflicts_with_ocr_candidate"
                if date_basis == "parent_document_inheritance_candidate" else
                date_basis
            )

    ocr_number_value = (
        number.get("value") if number.get("status") == "auto_confirmed" else None
    )
    ocr_number_candidate = number.get("candidate")
    number_candidates = filename_number.get("candidates") or []
    source_filename_number = filename_number.get("value")
    ocr_number_observed = ocr_number_value or ocr_number_candidate
    ocr_number_key = _text_key(ocr_number_observed or "")
    filename_number_key = _text_key(source_filename_number or "")
    filename_number_from_transmittal_prefix = bool(
        transmittal_prefix
        and source_filename_number
        and _text_key(source_filename_number)
        == _text_key(transmittal_prefix["package_number"])
        and ocr_number_value
        and _text_key(ocr_number_value)
        != _text_key(transmittal_prefix["package_number"])
    )
    vbhn_cites_base_number = bool(
        _normalize(type_name) == "VAN BAN HOP NHAT"
        and source_filename_number
        and "VBHN" in _normalize(source_filename_number)
        and ocr_number_observed
        and "VBHN" not in _normalize(ocr_number_observed)
    )
    ocr_number_candidate_matches_filename = bool(
        filename_number_key
        and any(
            _text_key(str(item.get("value") or "")) == filename_number_key
            for item in (number.get("candidates") or [])
            if isinstance(item, dict)
        )
    )
    number_conflict = bool(
        ocr_number_observed
        and source_filename_number
        and ocr_number_key != filename_number_key
        and not filename_number_from_transmittal_prefix
        and not ocr_number_candidate_matches_filename
    )
    if transmittal_attachment:
        wrapper_number_key = _text_key(
            transmittal_attachment["package_number"]
        )
        if (
            ocr_number_value
            and _text_key(ocr_number_value) != wrapper_number_key
        ):
            selected_number = ocr_number_value
            number_basis = "ocr_auto_confirmed_overrode_transmittal_number"
        else:
            selected_number = None
            number_basis = "transmittal_attachment_without_own_number"
            number_conflict = False
    elif vbhn_cites_base_number:
        selected_number = source_filename_number
        number_basis = "source_filename_vbhn_overrode_cited_base_number"
        number_conflict = False
    elif filename_number_from_transmittal_prefix:
        selected_number = ocr_number_value
        number_basis = "ocr_auto_confirmed_overrode_transmittal_package"
    elif ocr_number_value:
        ocr_serial = re.match(r"\s*(\d{1,6})", str(ocr_number_value))
        filename_serial = re.match(
            r"\s*(\d{1,6})", str(source_filename_number or "")
        )
        structured_serial_match = None
        if not filename_serial and source_filename_number:
            structured_serial_match = re.search(
                r"-(\d{1,6})-20\d{2}$", str(source_filename_number)
            )
        effective_fn_serial = (
            int(filename_serial.group(1))
            if filename_serial else
            int(structured_serial_match.group(1))
            if structured_serial_match else None
        )
        serials_match = bool(
            number_conflict
            and ocr_serial
            and effective_fn_serial is not None
            and int(ocr_serial.group(1)) == effective_fn_serial
        )
        ocr_tail = (
            _normalize(str(ocr_number_value)[ocr_serial.end():]).strip(" -/")
            if ocr_serial else ""
        )
        fn_tail = (
            _normalize(str(source_filename_number)[filename_serial.end():]).strip(" -/")
            if filename_serial else
            _normalize(str(source_filename_number or ""))
        )
        ocr_tail_compact = re.sub(r"[^A-Z0-9]+", "", ocr_tail)
        fn_tail_compact = re.sub(r"[^A-Z0-9]+", "", fn_tail)
        suffix_compatible = bool(
            serials_match
            and (
                filename_serial is not None
                or (
                    ocr_tail_compact
                    and fuzz.partial_ratio(ocr_tail_compact, fn_tail_compact) >= 80
                )
            )
        )
        if suffix_compatible:
            selected_number = source_filename_number
            number_basis = "source_filename_resolved_ocr_suffix_conflict"
        else:
            selected_number = ocr_number_value
            number_basis = (
                "ocr_auto_confirmed_overrode_conflicting_filename"
                if number_conflict else
                "ocr_confirmed_matches_source_filename"
                if source_filename_number else
                "ocr_auto_confirmed"
            )
    else:
        selected_number = source_filename_number
        number_basis = "source_filename" if selected_number else "missing"
        if not selected_number and parent_reference.get("number"):
            selected_number = parent_reference["number"]
            number_basis = "parent_document_inheritance_candidate"
        academic_code = document_domain.get("academic_identifier_candidate")
        if not selected_number and is_academic_candidate and academic_code:
            selected_number = academic_code
            number_basis = "academic_identifier_candidate"

    has_observed_date = bool(
        selected_date
        or (ocr_date_observed and not transmittal_attachment)
    )
    has_observed_number = bool(
        selected_number
        or (ocr_number_observed and not transmittal_attachment)
    )
    is_template = _is_template_category_candidate(
        has_observed_date,
        has_observed_number,
        is_draft_candidate,
        is_academic_candidate,
        type_name,
    )
    if is_template:
        type_name = "MẪU"
        type_basis = "template_marker_without_date_or_number"
        type_confirmed = True

    number_conflict_resolved = (
        number_basis == "source_filename_resolved_ocr_suffix_conflict"
    )
    number_conflict_requires_review = number_conflict and not number_conflict_resolved
    review_reasons = []
    if (
        not issuer_confirmed
        and issuer_basis == "unconfirmed_ocr_candidate"
    ):
        review_reasons.append("unverified_issuer_ocr_candidate")
    if (
        not issuer_confirmed
        and issuer_basis in {
            "generic_authority_from_document_number",
            "generic_authority_from_source_filename",
        }
    ):
        review_reasons.append("issuer_not_specific_enough")
    if filename_issuer_header_conflict:
        review_reasons.append("filename_issuer_conflicts_with_local_header")
    if number_conflict_requires_review:
        review_reasons.append("number_conflict_requires_review")
    if filename_date_conflict:
        review_reasons.append("date_conflict_requires_review")
    hierarchy_review_reason = (
        administrative_hierarchy.get("review_reason")
        if administrative_hierarchy else None
    )
    if hierarchy_review_reason:
        review_reasons.append(hierarchy_review_reason)
    auto_confirmed = (
        issuer_confirmed and type_confirmed
        and not is_draft_candidate
        and not number_conflict_requires_review
        and not filename_date_conflict
        and not hierarchy_review_reason
        and not filename_issuer_header_conflict
    )
    copy_enabled = bool(config.get("_apply_classification_copies", False))
    copy_for_review = copy_enabled and bool(review_reasons)
    auto_apply = copy_enabled and not review_reasons
    auto_apply_reasons = review_reasons or (
        [] if auto_confirmed else ["best_effort_fallback"]
    )
    if not copy_enabled and not review_reasons:
        auto_apply_reasons = ["copy_disabled_by_default"]
    missing = [
        field
        for field, value in (
            ("issuer", issuer.get("value") if issuer_confirmed else None),
            (
                "document_type",
                type_name if type_confirmed else None,
            ),
        )
        if not value
    ]

    missing_filename_fields = [
        field
        for field, value in (
            (
                "date",
                selected_date
                or (transmittal_attachment or {}).get("package_month"),
            ),
            (
                "number",
                selected_number or ("KSH" if transmittal_attachment else None),
            ),
            ("summary", summary_candidate),
        )
        if not value
    ]

    sorted_folder = str(
        config.get("organization", {}).get("sorted_folder_name")
        or "ĐÃ PHÂN LOẠI"
    )
    candidate_parts = (
        ["MẪU"]
        if is_template and _normalize(issuer_name) == "CHUA XAC DINH" else [
            _safe_filename_component(issuer_name, "CHƯA XÁC ĐỊNH"),
            _safe_filename_component(type_name, "TÀI LIỆU KHÁC"),
        ]
        if is_template else
        ["TÀI LIỆU HỌC THUẬT", "LUẬN VĂN"]
        if is_academic_candidate else [
            _safe_filename_component(issuer_name, "CHƯA XÁC ĐỊNH"),
            _safe_filename_component(type_name, "TÀI LIỆU KHÁC"),
        ]
    )
    if not is_academic_candidate and administrative_hierarchy:
        if hierarchy_review_reason:
            candidate_parts = ["CẦN XÁC NHẬN"]
        elif administrative_hierarchy["level"] == "commune":
            candidate_parts = [
                "CẤP XÃ",
                _safe_filename_component(
                    administrative_hierarchy["parent"]["name"],
                    "CHƯA XÁC ĐỊNH TỈNH/THÀNH PHỐ",
                ),
                _safe_filename_component(issuer_name, "CHƯA XÁC ĐỊNH"),
                _safe_filename_component(type_name, "TÀI LIỆU KHÁC"),
            ]
        elif administrative_hierarchy["level"] in {"province", "city"}:
            candidate_parts = [
                "CẤP TỈNH, THÀNH PHỐ",
                _safe_filename_component(
                    administrative_hierarchy["parent"]["name"],
                    "CHƯA XÁC ĐỊNH TỈNH/THÀNH PHỐ",
                ),
                _safe_filename_component(issuer_name, "CHƯA XÁC ĐỊNH"),
                _safe_filename_component(type_name, "TÀI LIỆU KHÁC"),
            ]
        elif administrative_hierarchy["level"] == "central":
            candidate_parts = [
                "TRUNG ƯƠNG",
                _safe_filename_component(issuer_name, "CHƯA XÁC ĐỊNH"),
                _safe_filename_component(type_name, "TÀI LIỆU KHÁC"),
            ]
    if filename_issuer_header_conflict:
        candidate_parts = ["CẦN XÁC NHẬN"]
    if copy_for_review:
        candidate_parts = ["CẦN XÁC NHẬN"]
    candidate_folder = Path(sorted_folder).joinpath(*candidate_parts)

    try:
        date_component = (
            datetime.strptime(selected_date, "%Y-%m-%d").strftime("%d-%m-%Y")
            if selected_date else
            transmittal_attachment["package_month"]
            if transmittal_attachment else
            "KNT"
        )
    except ValueError:
        date_component = "KNT"
    number_value = selected_number or "KSH"
    number_component = _safe_filename_component(number_value, "KSH")
    max_summary_length = int(
        config.get("classification", {}).get("max_summary_length", 130)
    )
    summary_component = _safe_filename_component(
        summary_candidate or source_path.stem,
        "[NO_TRICH_YEU]",
        max_summary_length,
    )
    if is_draft_candidate:
        draft_suffix = " (DỰ THẢO)"
        if not summary_component.endswith(draft_suffix):
            summary_component = (
                summary_component[:max_summary_length - len(draft_suffix)].rstrip(" .-")
                + draft_suffix
            )
    template = str(
        config.get("filename_template")
        or "{date} - {number} - {summary}"
    )
    if number_value and summary_candidate:
        try:
            filename_stem = template.format(
                date=date_component,
                number=number_component,
                summary=summary_component,
            ).strip(" -._")
        except (KeyError, ValueError) as exc:
            raise ValueError(
                "filename_template must use only {date}, {number}, and {summary}."
            ) from exc
    else:
        filename_parts = [
            part for part in (
                date_component,
                number_component,
                type_name,
                summary_component,
            ) if part
        ]
        filename_stem = " - ".join(filename_parts)
    filename_stem = _safe_filename_component(filename_stem, "TÀI LIỆU")
    if filename_stem.casefold() == source_path.stem.casefold():
        filename_stem = _safe_filename_component(
            f"{type_name} - {source_path.stem}", "TÀI LIỆU"
        )
    extension = source_path.suffix
    candidate_filename = filename_stem + extension
    if copy_for_review:
        candidate_filename = source_path.name
    sorted_root = Path(sorted_folder)
    category_path = sorted_root.joinpath(*candidate_parts)
    output_root = Path(str(config.get("output_dir") or "ket_qua"))
    if not output_root.is_absolute():
        output_root = PROJECT_ROOT / output_root
    destination_directory = output_root / category_path
    destination_path = destination_directory / candidate_filename

    return {
        "mode": "copy_with_evidence_fallbacks_requires_explicit_opt_in",
        "provisional_category_parts": candidate_parts,
        "provisional_category_path": str(candidate_folder),
        "classification_status": (
            "auto_confirmed" if auto_confirmed else "best_effort_fallback"
        ),
        "classification_basis": {
            "issuer": issuer_basis,
            "issuer_value": issuer_name,
            "issuer_confirmed": issuer_confirmed,
            "issuer_package_evidence": batch_issuer_hint,
            "local_authority_header_evidence": local_header_evidence,
            "filename_issuer_header_conflict": (
                filename_issuer_header_conflict
            ),
            "administrative_hierarchy": administrative_hierarchy,
            "document_type": type_basis,
            "document_type_value": type_name,
            "document_type_confirmed": type_confirmed,
            "number": number_basis,
            "number_conflicts": (
                {
                    "ocr": ocr_number_value,
                    "ocr_candidate": ocr_number_candidate,
                    "ocr_observed": ocr_number_observed,
                    "source_filename": source_filename_number,
                    "resolved_by_filename": number_conflict_resolved,
                }
                if number_conflict else None
            ),
            "date": date_basis,
            "date_conflicts": (
                {
                    "ocr": ocr_date_value,
                    "ocr_candidate": ocr_date_candidate,
                    "source_filename": filename_date.get("value"),
                }
                if filename_date_conflict else None
            ),
            "transmittal_wrapper": transmittal_attachment,
            "parent_document_reference": parent_reference,
            "document_domain": document_domain,
            "document_state": document_state,
            "draft_requires_review": is_draft_candidate,
            "summary": (
                "page_1_title_candidate"
                if has_page_title_candidate else "original_filename_fallback"
            ),
        },
        "missing_classification_fields": missing,
        "missing_filename_fields": missing_filename_fields,
        "provisional_filename": candidate_filename,
        "destination_directory": str(destination_directory),
        "destination_path_candidate": str(destination_path),
        "auto_apply": auto_apply,
        "copy_for_review": copy_for_review,
        "auto_apply_reasons": auto_apply_reasons,
        "file_operation": "copy_keep_source",
        "filename_fields": {
            "date": date_component,
            "number": number_component,
            "summary": summary_component,
            "summary_evidence": summary_candidate,
            "source_filename": source_path.name,
            "number_evidence": number_candidates,
            "date_evidence": filename_date.get("candidates") or [],
            "signature_date_evidence": signature_date,
            "transmittal_wrapper": transmittal_attachment,
            "parent_document_reference": parent_reference,
            "document_domain": document_domain,
            "document_state": document_state,
            "draft_requires_review": is_draft_candidate,
        },
        "file_operation_applied": False,
        "source_modified": False,
    }


def _copy_classified_file(
    source_path: Path, preview: dict
) -> dict:
    copy_for_review = preview.get("copy_for_review") is True
    if not preview.get("auto_apply") and not copy_for_review:
        return {
            "status": "not_applied",
            "reason": preview.get("auto_apply_reasons"),
        }

    destination_directory = Path(preview["destination_directory"])
    destination_directory.mkdir(parents=True, exist_ok=True)
    requested = Path(preview["provisional_filename"])
    stem, suffix = requested.stem, requested.suffix
    attempt = 1
    while True:
        filename = requested.name if attempt == 1 else (
            f"{stem} ({attempt}){suffix}"
        )
        destination = destination_directory / filename
        created_destination = False
        try:
            with destination.open("xb") as target:
                created_destination = True
                with source_path.open("rb") as source:
                    shutil.copyfileobj(source, target)
            shutil.copystat(source_path, destination)
            return {
                "status": (
                    "copied_for_review" if copy_for_review else "copied"
                ),
                "destination_path": str(destination),
                "filename": filename,
                "collision_renamed": attempt > 1,
                "source_modified": False,
            }
        except FileExistsError:
            if (
                source_path.is_file()
                and destination.is_file()
                and source_path.stat().st_size == destination.stat().st_size
                and _file_sha256(source_path) == _file_sha256(destination)
            ):
                return {
                    "status": (
                        "already_copied_for_review"
                        if copy_for_review else "already_copied"
                    ),
                    "destination_path": str(destination),
                    "filename": filename,
                    "collision_renamed": attempt > 1,
                    "source_modified": False,
                }
            attempt += 1
        except OSError:
            if created_destination and destination.exists():
                destination.unlink()
            raise


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_ground_truth_template(files: list[dict], path: Path) -> None:
    documents = []
    for entry in files:
        layout = entry.get("diagnostics", {}).get("layout_ocr", {})
        predictions = layout.get("field_candidates", {})
        source_path = Path(str(entry.get("source_path") or ""))
        content_hash = entry.get("sha256")
        if not content_hash and source_path.is_file():
            content_hash = _file_sha256(source_path)
        documents.append({
            "relative_path": entry.get("relative_path"),
            "sha256": content_hash,
            "evidence_page": 1,
            "fields": {
                "issuer": "",
                "number": "",
                "date": "",
                "document_type": "",
            },
            "verified_by": "",
            "verified_at": "",
            "notes": "",
            "prediction_snapshot": {
                field: (predictions.get(field) or {}).get("value")
                for field in ("issuer", "number", "date", "document_type")
            },
        })
    payload = {
        "version": 1,
        "training_approved": False,
        "representative": False,
        "instructions": (
            "Điền fields theo văn bản gốc và verified_by/verified_at sau khi người "
            "kiểm tra xác nhận. Ghi date theo YYYY-MM-DD; number không gồm nhãn 'Số:'. "
            "prediction_snapshot chỉ để tham khảo, không phải nhãn."
        ),
        "documents": documents,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _evaluate_ground_truth(files: list[dict], path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    truth_documents = payload.get("documents", [])
    if not isinstance(truth_documents, list):
        raise ValueError("Ground truth must contain a 'documents' list.")
    by_hash = {
        str(document.get("sha256")): document
        for document in truth_documents
        if isinstance(document, dict) and document.get("sha256")
    }
    by_path = {
        str(document.get("relative_path")): document
        for document in truth_documents
        if isinstance(document, dict) and document.get("relative_path")
    }
    fields = ("issuer", "number", "date", "document_type")
    counts = {field: {"correct": 0, "labeled": 0, "covered": 0} for field in fields}
    mismatches = []
    verified_documents = 0
    for entry in files:
        report_hash = str(entry.get("sha256") or "")
        path_truth = by_path.get(str(entry.get("relative_path")))
        truth_hash = str((path_truth or {}).get("sha256") or "")
        if report_hash and truth_hash and report_hash != truth_hash:
            raise ValueError(
                "Ground-truth SHA-256 does not match report file: "
                f"{entry.get('relative_path')}"
            )
        truth = by_hash.get(report_hash) or path_truth
        if not truth or not str(truth.get("verified_by") or "").strip():
            continue
        verified_documents += 1
        expected_fields = truth.get("fields") or {}
        predictions = (
            entry.get("diagnostics", {}).get("layout_ocr", {}).get("field_candidates", {})
        )
        for field in fields:
            expected = str(expected_fields.get(field) or "").strip()
            if not expected:
                continue
            predicted_field = predictions.get(field) or {}
            predicted = str(predicted_field.get("value") or "").strip()
            counts[field]["labeled"] += 1
            if predicted:
                counts[field]["covered"] += 1
            correct = bool(predicted) and _text_key(predicted) == _text_key(expected)
            if correct:
                counts[field]["correct"] += 1
            else:
                mismatches.append({
                    "relative_path": entry.get("relative_path"),
                    "field": field,
                    "expected": expected,
                    "predicted": predicted or None,
                    "evidence": predicted_field.get("evidence"),
                })
    metrics = {}
    for field, counts_for_field in counts.items():
        labeled = counts_for_field["labeled"]
        metrics[field] = {
            **counts_for_field,
            "exact_accuracy": (
                round(counts_for_field["correct"] / labeled, 4) if labeled else None
            ),
            "coverage": (
                round(counts_for_field["covered"] / labeled, 4) if labeled else None
            ),
        }
    return {
        "source": str(path),
        "verified_documents": verified_documents,
        "comparison": "exact after case/whitespace/punctuation normalization; diacritics retained",
        "fields": metrics,
        "mismatches": mismatches[:100],
        "text_layer_used_as_ground_truth": False,
    }


def _resolve_layout_model_dir(config: dict) -> Path:
    settings = config.get("ocr_layout", {})
    configured_dir = Path(settings.get("model_dir") or "")
    if not configured_dir.is_absolute():
        configured_dir = PROJECT_ROOT / configured_dir
    if (configured_dir / "inference.pdiparams").is_file():
        return configured_dir

    paddle_settings = config.get("backends", {}).get("paddleocr", {})
    detection_dir = Path(paddle_settings.get("text_detection_model_dir") or "")
    if detection_dir and not detection_dir.is_absolute():
        detection_dir = PROJECT_ROOT / detection_dir
    sibling_dir = detection_dir.parent / configured_dir.name
    if (sibling_dir / "inference.pdiparams").is_file():
        return sibling_dir

    raise FileNotFoundError(f"PP-DocLayout weights not found: {configured_dir}")


def _layout_model(config: dict):
    """Create the configured local PP-DocLayout model without downloading weights."""
    global _LAYOUT_MODEL
    if _LAYOUT_MODEL is None:
        from paddlex import create_model

        settings = config.get("ocr_layout", {})
        model_dir = _resolve_layout_model_dir(config)
        _LAYOUT_MODEL = create_model(
            settings.get("model_name") or "PP-DocLayout_plus-L",
            model_dir=str(model_dir),
            device="cpu",
            engine_config={"run_mode": "paddle", "cpu_threads": 2},
        )
    return _LAYOUT_MODEL


@dataclass
class _OCRCandidate:
    engine: str
    text: str
    quality: float
    details: dict


def _text_quality(text: str) -> float:
    if not text or not text.strip():
        return 0.0
    good = sum(
        character.isalnum()
        or character.isspace()
        or character in ".,;:/-()[]"
        for character in text
    )
    control = sum(
        ord(character) < 32 and character not in "\n\r\t"
        for character in text
    )
    return max(0.0, min(1.0, good / max(len(text), 1) - control / max(len(text), 1)))


def _native_pdf_text_for_region(
    page,
    bbox_pixels: list[int],
    image_size: tuple[int, int],
    page_text: dict | None = None,
) -> str:
    if page is None or int(getattr(page, "rotation", 0) or 0) % 360:
        return ""
    page_rect = page.rect
    image_width, image_height = image_size
    if (
        image_width <= 0
        or image_height <= 0
        or page_rect.width <= 0
        or page_rect.height <= 0
    ):
        return ""

    x0, y0, x1, y1 = bbox_pixels
    scale_x = page_rect.width / image_width
    scale_y = page_rect.height / image_height
    region = (
        x0 * scale_x,
        y0 * scale_y,
        x1 * scale_x,
        y1 * scale_y,
    )
    text_lines = []
    text_data = page_text if page_text is not None else page.get_text("dict")
    for block in (text_data.get("blocks") or []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines") or []:
            selected_spans = []
            for span in line.get("spans") or []:
                bounds = span.get("bbox")
                text = str(span.get("text") or "").strip()
                if (
                    not isinstance(bounds, (list, tuple))
                    or len(bounds) != 4
                    or not text
                ):
                    continue
                center_x = (float(bounds[0]) + float(bounds[2])) / 2
                center_y = (float(bounds[1]) + float(bounds[3])) / 2
                if (
                    region[0] <= center_x <= region[2]
                    and region[1] <= center_y <= region[3]
                ):
                    selected_spans.append(text)
            if selected_spans:
                text_lines.append(" ".join(selected_spans))
    return unicodedata.normalize("NFC", "\n".join(text_lines)).strip()


def _tesseract_setup(config: dict) -> None:
    import pytesseract

    settings = config.get("ocr", {})
    configured = str(settings.get("tesseract_cmd") or "").strip()
    bundled_windows = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if configured:
        pytesseract.pytesseract.tesseract_cmd = configured
    elif bundled_windows.is_file():
        pytesseract.pytesseract.tesseract_cmd = str(bundled_windows)
    else:
        discovered = shutil.which("tesseract")
        if discovered:
            pytesseract.pytesseract.tesseract_cmd = discovered


def _tesseract_language(config: dict) -> str:
    settings = config.get("ocr", {})
    requested = [
        item.strip()
        for item in str(settings.get("languages") or "vie+eng").split("+")
        if item.strip()
    ]
    tessdata_dir = Path(str(settings.get("tessdata_dir") or ""))
    if tessdata_dir.is_dir():
        available = [
            language
            for language in requested
            if (tessdata_dir / f"{language}.traineddata").is_file()
        ]
        if available:
            os.environ["TESSDATA_PREFIX"] = str(tessdata_dir)
            return "+".join(available)
    return "+".join(requested) or "eng"


def _tesseract_text(image, language: str, psm: int, timeout: int) -> str:
    import pytesseract

    options = f"--oem 3 --psm {int(psm)}"
    try:
        return pytesseract.image_to_string(
            image, lang=language, config=options, timeout=timeout
        )
    except RuntimeError as exc:
        if "timeout" in str(exc).lower() or language == "eng":
            raise
        return pytesseract.image_to_string(
            image, lang="eng", config=options, timeout=timeout
        )
    except pytesseract.TesseractError:
        if language == "eng":
            raise
        return pytesseract.image_to_string(
            image, lang="eng", config=options, timeout=timeout
        )


class _TesseractBackend:
    name = "tesseract"

    def __init__(self, config: dict):
        self.config = config

    def recognize(self, image, *, psm: int):
        import pytesseract
        from pytesseract import Output

        settings = self.config.get("ocr", {})
        _tesseract_setup(self.config)
        language = _tesseract_language(self.config)
        timeout = max(3, int(settings.get("timeout_seconds", 35)))
        started = time.monotonic()
        text = _tesseract_text(image, language, psm, timeout)
        word_boxes = []
        confidence_values = []
        box_error = None
        invalid_word_box_count = 0
        try:
            word_box_timeout = max(
                2, min(5, int(settings.get("word_box_timeout_seconds", 4)))
            )
            data = pytesseract.image_to_data(
                image,
                lang=language,
                config=f"--psm {int(psm)}",
                output_type=Output.DICT,
                timeout=word_box_timeout,
            )
            grouped = {}
            for index, word in enumerate(data.get("text", [])):
                if not str(word).strip():
                    continue
                try:
                    left = int(data["left"][index])
                    top = int(data["top"][index])
                    width = int(data["width"][index])
                    height = int(data["height"][index])
                    confidence = float(data["conf"][index])
                    key = tuple(
                        int(data.get(name, [0] * len(data["text"]))[index])
                        for name in ("block_num", "par_num", "line_num")
                    )
                except (KeyError, TypeError, ValueError, IndexError):
                    invalid_word_box_count += 1
                    continue
                if width <= 0 or height <= 0:
                    invalid_word_box_count += 1
                    continue
                grouped.setdefault(key, []).append(
                    (str(word), left, top, left + width, top + height, confidence)
                )
            image_width, image_height = image.size
            for words in grouped.values():
                line_text = " ".join(word[0] for word in words)
                left = min(word[1] for word in words)
                top = min(word[2] for word in words)
                right = max(word[3] for word in words)
                bottom = max(word[4] for word in words)
                confidences = [word[5] for word in words if word[5] >= 0]
                if not line_text.strip() or image_width <= 0 or image_height <= 0:
                    continue
                word_boxes.append({
                    "text": line_text,
                    "bbox": [
                        left / image_width,
                        top / image_height,
                        right / image_width,
                        bottom / image_height,
                    ],
                    "confidence": (
                        sum(confidences) / len(confidences) if confidences else None
                    ),
                })
                confidence_values.extend(confidences)
        except Exception as exc:
            box_error = f"{type(exc).__name__}: {exc}"

        return _OCRCandidate(self.name, text, _text_quality(text), {
            "language": language,
            "psm": int(psm),
            "timeout_seconds": timeout,
            "word_box_timeout_seconds": max(
                2, min(5, int(settings.get("word_box_timeout_seconds", 4)))
            ),
            "model_version": str(settings.get("model_version") or "tesseract-system"),
            "latency_ms": round((time.monotonic() - started) * 1000, 2),
            "word_boxes": word_boxes,
            "invalid_word_box_count": invalid_word_box_count,
            "recognition_confidence_mean": (
                sum(confidence_values) / len(confidence_values) / 100
                if confidence_values else None
            ),
            "confidence_type": (
                "tesseract_word_confidence"
                if confidence_values else "not_reported"
            ),
            "word_boxes_error": box_error,
            "quality_type": "character_plausibility_not_accuracy",
        })


def _resolve_local_model_path(value: str) -> str:
    raw = str(value or "").strip()
    if not raw or raw.startswith(("http://", "https://")):
        return raw
    path = Path(raw).expanduser()
    if path.exists():
        return str(path.resolve())
    parts = [part for part in raw.replace("\\", "/").strip("/").split("/") if part]
    if "models" in parts:
        candidate = PROJECT_ROOT.joinpath(*parts[parts.index("models"):])
        if candidate.exists():
            return str(candidate.resolve())
    return raw


class _PaddleOCRBackend:
    name = "paddleocr"

    def __init__(self, config: dict):
        self.config = config

    def _settings(self) -> dict:
        value = self.config.get("backends", {}).get("paddleocr", {})
        return value if isinstance(value, dict) else {}

    def _paths(self) -> tuple[str, str]:
        settings = self._settings()
        return (
            _resolve_local_model_path(settings.get("text_detection_model_dir")),
            _resolve_local_model_path(settings.get("text_recognition_model_dir")),
        )

    def availability(self) -> dict:
        settings = self._settings()
        if not settings.get("enabled", False):
            return {
                "engine": self.name,
                "available": False,
                "reason": "disabled in ocr_test configuration",
            }
        if importlib.util.find_spec("paddleocr") is None:
            return {
                "engine": self.name,
                "available": False,
                "reason": "paddleocr package not installed",
            }
        detection_dir, recognition_dir = self._paths()
        if not all(
            path and Path(path).is_dir() and any(Path(path).iterdir())
            for path in (detection_dir, recognition_dir)
        ):
            return {
                "engine": self.name,
                "available": False,
                "reason": "explicit local detection and recognition weights required",
            }
        return {
            "engine": self.name,
            "available": True,
            "reason": "explicit local weights available",
        }

    def recognize(self, image, *, psm: int):
        import numpy as np
        from paddleocr import PaddleOCR

        availability = self.availability()
        if not availability["available"]:
            raise RuntimeError(
                "PADDLEOCR_UNAVAILABLE: " + availability["reason"]
            )
        settings = self._settings()
        detection_dir, recognition_dir = self._paths()
        detection_name = str(
            settings.get("text_detection_model_name")
            or Path(detection_dir).name
        ).strip()
        recognition_name = str(
            settings.get("text_recognition_model_name")
            or Path(recognition_dir).name
        ).strip()
        if not detection_name or not recognition_name:
            raise ValueError("Both local PaddleOCR model names are required.")
        key = (
            detection_dir,
            recognition_dir,
            str(settings.get("lang", "vi")),
            bool(settings.get("use_doc_orientation_classify", False)),
            bool(settings.get("use_doc_unwarping", False)),
            bool(settings.get("use_textline_orientation", False)),
            detection_name,
            recognition_name,
            bool(settings.get("enable_mkldnn", False)),
            max(1, int(settings.get("cpu_threads", 6))),
        )
        with _PADDLE_GUARD:
            engine = _PADDLE_INSTANCES.get(key)
            if engine is None:
                engine = PaddleOCR(
                    lang=key[2],
                    text_detection_model_name=detection_name,
                    text_detection_model_dir=detection_dir,
                    text_recognition_model_name=recognition_name,
                    text_recognition_model_dir=recognition_dir,
                    use_doc_orientation_classify=key[3],
                    use_doc_unwarping=key[4],
                    use_textline_orientation=key[5],
                    device="cpu",
                    enable_mkldnn=key[8],
                    cpu_threads=key[9],
                )
                _PADDLE_INSTANCES[key] = engine
            started = time.monotonic()
            response = list(engine.predict(np.asarray(image.convert("RGB"))))

        texts, scores, boxes, word_boxes = [], [], [], []
        invalid_box_count = 0
        for page in response:
            data = getattr(page, "json", None)
            data = data() if callable(data) else data
            if not isinstance(data, dict):
                continue
            payload = data.get("res", data)
            if not isinstance(payload, dict):
                continue
            page_texts = payload.get("rec_texts") or []
            page_scores = payload.get("rec_scores") or []
            page_boxes = payload.get("rec_boxes") or []
            for index, value in enumerate(page_texts):
                if not str(value).strip():
                    continue
                texts.append(str(value))
                box = None
                score = float(page_scores[index]) if index < len(page_scores) else None
                if score is not None:
                    scores.append(score)
                if index < len(page_boxes):
                    raw_box = page_boxes[index]
                    box = raw_box.tolist() if hasattr(raw_box, "tolist") else list(raw_box)
                    boxes.append(box)
                if box and image.width > 0 and image.height > 0:
                    try:
                        if isinstance(box[0], (list, tuple)):
                            points = [
                                (float(point[0]), float(point[1])) for point in box
                            ]
                            x0 = min(point[0] for point in points)
                            y0 = min(point[1] for point in points)
                            x1 = max(point[0] for point in points)
                            y1 = max(point[1] for point in points)
                        else:
                            x0, y0, x1, y1 = (float(item) for item in box[:4])
                        if x1 > x0 and y1 > y0:
                            word_boxes.append({
                                "text": str(value),
                                "bbox": [
                                    max(0, x0) / image.width,
                                    max(0, y0) / image.height,
                                    min(image.width, x1) / image.width,
                                    min(image.height, y1) / image.height,
                                ],
                                "confidence": score,
                            })
                    except (TypeError, ValueError, IndexError):
                        invalid_box_count += 1
        text = "\n".join(texts)
        return _OCRCandidate(self.name, text, _text_quality(text), {
            "detection_model_dir": detection_dir,
            "recognition_model_dir": recognition_dir,
            "detection_model_name": detection_name,
            "recognition_model_name": recognition_name,
            "recognition_confidence_mean": (
                sum(scores) / len(scores) if scores else None
            ),
            "confidence_type": (
                "paddle_recognition_score" if scores else "not_reported"
            ),
            "recognition_boxes": boxes[:500],
            "word_boxes": word_boxes[:500],
            "invalid_box_count": invalid_box_count,
            "latency_ms": round((time.monotonic() - started) * 1000, 2),
            "model_version": str(settings.get("model_version") or "not_specified"),
            "enable_mkldnn": key[8],
            "cpu_threads": key[9],
            "quality_type": "character_plausibility_not_accuracy",
        })


def _detect_blue_ink_handwriting(image, config: dict) -> dict:
    """Estimate blue pen-ink pixel ratio inside a header/signature crop."""
    import numpy as np

    hw_cfg = config.get("handwriting_ocr", {})
    if not isinstance(hw_cfg, dict):
        hw_cfg = {}
    enabled = bool(hw_cfg.get("enabled", True))
    min_ratio = max(1e-6, float(hw_cfg.get("min_blue_ink_ratio", 0.00004)))
    require_agreement = bool(hw_cfg.get("require_independent_agreement", True))
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    if rgb.size == 0 or image.width <= 0 or image.height <= 0:
        return {
            "enabled": enabled,
            "blue_ink_ratio": 0.0,
            "threshold": min_ratio,
            "detected": False,
            "require_independent_agreement": require_agreement,
        }
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    blue_mask = (b - np.maximum(r, g) >= 24) & (b >= 65) & (r <= 195)
    ratio = float(blue_mask.mean())
    return {
        "enabled": enabled,
        "blue_ink_ratio": round(ratio, 6),
        "threshold": min_ratio,
        "detected": bool(enabled and ratio >= min_ratio),
        "require_independent_agreement": require_agreement,
    }


def _max_horizontal_run(binary_row) -> int:
    best = 0
    current = 0
    for val in binary_row:
        if val:
            current += 1
            if current > best:
                best = current
        else:
            current = 0
    return best


def _segment_crop_lines(image, *, max_lines: int = 8) -> list[tuple[object, list[float]]]:
    """Segment a multi-line crop into horizontal text lines preserving Vietnamese diacritics."""
    import numpy as np

    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    height, width = rgb.shape[:2]
    if height <= 0 or width <= 0:
        return []
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    blue_mask = (b - np.maximum(r, g) >= 20) & (b >= 60) & (r <= 200)
    gray = 0.299 * r + 0.587 * g + 0.114 * b
    ink_mask = ((gray < 215) | blue_mask).copy()

    # Strip thin wide horizontal underline rules common in Vietnamese letterheads
    min_row_px = max(2, int(width * 0.003))
    raw_bands = []
    start = None
    for y in range(height):
        if int(ink_mask[y].sum()) >= min_row_px:
            if start is None:
                start = y
        elif start is not None:
            raw_bands.append([start, y])
            start = None
    if start is not None:
        raw_bands.append([start, height])

    filtered_bands = []
    for y0, y1 in raw_bands:
        band_h = y1 - y0
        if band_h <= 6 and width >= 40:
            longest = max(
                (_max_horizontal_run(ink_mask[row]) for row in range(y0, y1)),
                default=0,
            )
            if longest >= int(width * 0.25):
                ink_mask[y0:y1, :] = False
                continue
        filtered_bands.append([y0, y1])

    # Merge floating Vietnamese diacritic bands (sắc/huyền/hỏi/ngã/nặng) into adjacent text line
    diacritic_max_h = max(7, height // 18)
    max_merge_gap = max(7, height // 20)
    merged: list[list[int]] = []
    idx = 0
    while idx < len(filtered_bands):
        y0, y1 = filtered_bands[idx]
        band_h = y1 - y0
        if (
            band_h <= diacritic_max_h
            and idx + 1 < len(filtered_bands)
            and (filtered_bands[idx + 1][0] - y1) <= max_merge_gap
        ):
            filtered_bands[idx + 1][0] = y0
            idx += 1
            continue
        if (
            merged
            and band_h <= diacritic_max_h
            and (y0 - merged[-1][1]) <= max_merge_gap
        ):
            merged[-1][1] = y1
            idx += 1
            continue
        merged.append([y0, y1])
        idx += 1

    valid_bands = [
        (y0, y1)
        for y0, y1 in merged
        if (y1 - y0) >= 8 and int(ink_mask[y0:y1, :].sum()) >= 16
    ]
    if not valid_bands:
        if int(ink_mask.sum()) >= 12:
            return [(image.convert("RGB"), [0.0, 0.0, 1.0, 1.0])]
        return []

    results = []
    for y0, y1 in valid_bands[:max_lines]:
        cols = np.where(ink_mask[y0:y1, :].any(axis=0))[0]
        if cols.size == 0:
            continue
        x0, x1 = int(cols[0]), int(cols[-1]) + 1
        band_h = max(8, y1 - y0)
        pad_y = max(4, band_h // 5)
        pad_x = max(6, band_h // 3)
        cy0 = max(0, y0 - pad_y)
        cy1 = min(height, y1 + pad_y)
        cx0 = max(0, x0 - pad_x)
        cx1 = min(width, x1 + pad_x)
        if cx1 - cx0 < 8 or cy1 - cy0 < 8:
            continue
        line_crop = image.crop((cx0, cy0, cx1, cy1)).convert("RGB")
        norm_box = [
            round(cx0 / width, 6),
            round(cy0 / height, 6),
            round(cx1 / width, 6),
            round(cy1 / height, 6),
        ]
        results.append((line_crop, norm_box))
    return results or [(image.convert("RGB"), [0.0, 0.0, 1.0, 1.0])]


def _build_vietocr_seq2seq_runtime(
    base_cfg: dict, seq_cfg: dict, checkpoint_path: str
):
    """Build native offline PyTorch VGG19-BN + Bahdanau Attention Seq2Seq recognizer."""
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    vocab_chars = str(base_cfg.get("vocab") or "")
    if not vocab_chars:
        raise ValueError("VietOCR base.yml thiếu chuỗi từ vựng tiếng Việt.")
    vocab_size = len(vocab_chars) + 4
    index_to_char = {idx + 4: ch for idx, ch in enumerate(vocab_chars)}
    cnn_cfg = seq_cfg.get("cnn") or {}
    trans_cfg = seq_cfg.get("transformer") or {}
    dataset_cfg = base_cfg.get("dataset") or {}

    class _VggBackbone(nn.Module):
        def __init__(self, ss, ks, hidden):
            super().__init__()
            arch = [
                64, 64, "M", 128, 128, "M",
                256, 256, 256, 256, "M",
                512, 512, 512, 512, "M",
                512, 512, 512, 512, "M",
            ]
            layers = []
            in_ch = 3
            pool_idx = 0
            for item in arch:
                if item == "M":
                    layers.append(
                        nn.AvgPool2d(
                            kernel_size=tuple(ks[pool_idx]),
                            stride=tuple(ss[pool_idx]),
                            padding=0,
                        )
                    )
                    pool_idx += 1
                else:
                    layers.extend([
                        nn.Conv2d(in_ch, item, 3, padding=1),
                        nn.BatchNorm2d(item),
                        nn.ReLU(inplace=True),
                    ])
                    in_ch = item
            self.features = nn.Sequential(*layers)
            self.dropout = nn.Dropout(0.5)
            self.last_conv_1x1 = nn.Conv2d(512, int(hidden), 1)

        def forward(self, tensor):
            conv = self.features(tensor)
            conv = self.dropout(conv)
            conv = self.last_conv_1x1(conv)
            return conv.transpose(-1, -2).flatten(2).permute(-1, 0, 1)

    class _CNNWrapper(nn.Module):
        def __init__(self):
            super().__init__()
            self.model = _VggBackbone(
                cnn_cfg["ss"], cnn_cfg["ks"], int(cnn_cfg.get("hidden", 256))
            )

        def forward(self, tensor):
            return self.model(tensor)

    class _Encoder(nn.Module):
        def __init__(self, emb_dim, enc_hid, dec_hid, dropout):
            super().__init__()
            self.rnn = nn.GRU(emb_dim, enc_hid, bidirectional=True)
            self.fc = nn.Linear(enc_hid * 2, dec_hid)
            self.dropout = nn.Dropout(dropout)

        def forward(self, src):
            outputs, hidden = self.rnn(src)
            merged = torch.tanh(
                self.fc(torch.cat((hidden[-2, :, :], hidden[-1, :, :]), dim=1))
            )
            return outputs, merged

    class _Attention(nn.Module):
        def __init__(self, enc_hid, dec_hid):
            super().__init__()
            self.attn = nn.Linear((enc_hid * 2) + dec_hid, dec_hid)
            self.v = nn.Linear(dec_hid, 1, bias=False)

        def forward(self, hidden, encoder_outputs):
            src_len = encoder_outputs.shape[0]
            repeated = hidden.unsqueeze(1).repeat(1, src_len, 1)
            energy = torch.tanh(
                self.attn(torch.cat((repeated, encoder_outputs.permute(1, 0, 2)), dim=2))
            )
            return F.softmax(self.v(energy).squeeze(2), dim=1)

    class _Decoder(nn.Module):
        def __init__(self, out_dim, emb_dim, enc_hid, dec_hid, dropout):
            super().__init__()
            self.embedding = nn.Embedding(out_dim, emb_dim)
            self.attention = _Attention(enc_hid, dec_hid)
            self.rnn = nn.GRU((enc_hid * 2) + emb_dim, dec_hid)
            self.fc_out = nn.Linear((enc_hid * 2) + dec_hid + emb_dim, out_dim)
            self.dropout = nn.Dropout(dropout)

        def forward(self, token, hidden, encoder_outputs):
            embedded = self.dropout(self.embedding(token.unsqueeze(0)))
            weights = self.attention(hidden, encoder_outputs).unsqueeze(1)
            context = torch.bmm(
                weights, encoder_outputs.permute(1, 0, 2)
            ).permute(1, 0, 2)
            output, next_hidden = self.rnn(
                torch.cat((embedded, context), dim=2), hidden.unsqueeze(0)
            )
            logits = self.fc_out(
                torch.cat(
                    (output.squeeze(0), context.squeeze(0), embedded.squeeze(0)),
                    dim=1,
                )
            )
            return logits, next_hidden.squeeze(0)

    class _Seq2Seq(nn.Module):
        def __init__(self):
            super().__init__()
            enc_hid = int(trans_cfg.get("encoder_hidden", 256))
            dec_hid = int(trans_cfg.get("decoder_hidden", 256))
            img_ch = int(trans_cfg.get("img_channel", 256))
            dec_emb = int(trans_cfg.get("decoder_embedded", 256))
            drop = float(trans_cfg.get("dropout", 0.1))
            self.encoder = _Encoder(img_ch, enc_hid, dec_hid, drop)
            self.decoder = _Decoder(vocab_size, dec_emb, enc_hid, dec_hid, drop)

    class _VietOCRNet(nn.Module):
        def __init__(self):
            super().__init__()
            self.cnn = _CNNWrapper()
            self.transformer = _Seq2Seq()

    model = _VietOCRNet()
    state_dict = torch.load(
        checkpoint_path, map_location="cpu", weights_only=True
    )
    model.load_state_dict(state_dict, strict=True)
    model.eval()
    return {
        "model": model,
        "index_to_char": index_to_char,
        "image_height": max(16, int(dataset_cfg.get("image_height", 32))),
        "image_min_width": max(16, int(dataset_cfg.get("image_min_width", 32))),
        "image_max_width": max(64, int(dataset_cfg.get("image_max_width", 512))),
        "max_seq_length": min(
            160,
            max(
                32,
                int(
                    (base_cfg.get("transformer") or {}).get(
                        "max_seq_length", 128
                    )
                ),
            ),
        ),
    }


class _VietOCRBackend:
    """Offline PyTorch VGG19-BN + Seq2Seq recognizer for Vietnamese & handwritten lines."""

    name = "vietocr"

    def __init__(self, config: dict):
        self.config = config

    def _settings(self) -> dict:
        value = self.config.get("backends", {}).get("vietocr", {})
        return value if isinstance(value, dict) else {}

    def _paths(self) -> tuple[str, str, str]:
        settings = self._settings()
        return (
            _resolve_local_model_path(
                settings.get("base_config_path") or "models/vietocr/base.yml"
            ),
            _resolve_local_model_path(
                settings.get("config_path") or "models/vietocr/vgg-seq2seq.yml"
            ),
            _resolve_local_model_path(
                settings.get("checkpoint") or "models/vietocr/vgg_seq2seq.pth"
            ),
        )

    def availability(self) -> dict:
        settings = self._settings()
        if not settings.get("enabled", True):
            return {
                "engine": self.name,
                "available": False,
                "reason": "disabled in ocr_test configuration",
            }
        if importlib.util.find_spec("torch") is None:
            return {
                "engine": self.name,
                "available": False,
                "reason": "torch package not installed",
            }
        base_path, config_path, checkpoint_path = self._paths()
        if not all(
            item and Path(item).is_file()
            for item in (base_path, config_path, checkpoint_path)
        ):
            return {
                "engine": self.name,
                "available": False,
                "reason": "explicit local base.yml, vgg-seq2seq.yml, and vgg_seq2seq.pth required",
            }
        return {
            "engine": self.name,
            "available": True,
            "reason": "explicit local vgg_seq2seq weights available",
        }

    def recognize(self, image, *, max_lines: int = 8):
        import numpy as np
        from PIL import Image
        import torch
        import torch.nn.functional as F

        availability = self.availability()
        if not availability["available"]:
            raise RuntimeError("VIETOCR_UNAVAILABLE: " + availability["reason"])
        settings = self._settings()
        base_path, config_path, checkpoint_path = self._paths()
        cpu_threads = max(1, int(settings.get("cpu_threads", 2)))
        key = (base_path, config_path, checkpoint_path, cpu_threads)
        with _VIETOCR_GUARD:
            runtime = _VIETOCR_INSTANCES.get(key)
            if runtime is None:
                base_cfg = _safe_yaml_load(
                    Path(base_path).read_text(encoding="utf-8-sig")
                ) or {}
                seq_cfg = _safe_yaml_load(
                    Path(config_path).read_text(encoding="utf-8-sig")
                ) or {}
                runtime = _build_vietocr_seq2seq_runtime(
                    base_cfg, seq_cfg, checkpoint_path
                )
                _VIETOCR_INSTANCES[key] = runtime

            started = time.monotonic()
            previous_threads = torch.get_num_threads()
            if previous_threads != cpu_threads:
                try:
                    torch.set_num_threads(cpu_threads)
                except RuntimeError:
                    pass
            try:
                line_segments = _segment_crop_lines(image, max_lines=max_lines)
                model = runtime["model"]
                i2c = runtime["index_to_char"]
                img_h = runtime["image_height"]
                min_w = runtime["image_min_width"]
                max_w = runtime["image_max_width"]
                max_steps = runtime["max_seq_length"]

                texts = []
                scores = []
                word_boxes = []
                resampling = getattr(
                    getattr(Image, "Resampling", Image), "LANCZOS"
                )
                with torch.no_grad():
                    for line_crop, norm_box in line_segments:
                        w, h = line_crop.size
                        if w <= 0 or h <= 0:
                            continue
                        scaled_w = math.ceil((img_h * w / float(h)) / 10.0) * 10
                        target_w = max(min_w, min(max_w, int(scaled_w)))
                        resized = line_crop.resize((target_w, img_h), resampling)
                        arr = (
                            np.asarray(resized, dtype=np.float32).transpose(2, 0, 1)
                            / 255.0
                        )
                        tensor = torch.from_numpy(arr).unsqueeze(0)
                        visual_features = model.cnn(tensor)
                        enc_out, hidden = model.transformer.encoder(
                            visual_features
                        )
                        token = torch.tensor([1], dtype=torch.long)
                        chars = []
                        token_probs = []
                        for _ in range(max_steps):
                            logits, hidden = model.transformer.decoder(
                                token, hidden, enc_out
                            )
                            prob, top = F.softmax(logits, dim=-1).max(dim=-1)
                            idx = int(top.item())
                            if idx == 2:
                                break
                            if idx in i2c:
                                chars.append(i2c[idx])
                                token_probs.append(float(prob.item()))
                            token = top
                        line_text = unicodedata.normalize(
                            "NFC", "".join(chars)
                        ).strip()
                        if not line_text:
                            continue
                        line_conf = (
                            sum(token_probs) / len(token_probs)
                            if token_probs
                            else None
                        )
                        texts.append(line_text)
                        if line_conf is not None:
                            scores.append(line_conf)
                        word_boxes.append({
                            "text": line_text,
                            "bbox": norm_box,
                            "confidence": line_conf,
                        })
            finally:
                if previous_threads != cpu_threads:
                    try:
                        torch.set_num_threads(previous_threads)
                    except RuntimeError:
                        pass

        joined = "\n".join(texts)
        return _OCRCandidate(self.name, joined, _text_quality(joined), {
            "checkpoint": checkpoint_path,
            "config_path": config_path,
            "base_config_path": base_path,
            "lines_recognized": len(texts),
            "recognition_confidence_mean": (
                round(sum(scores) / len(scores), 4) if scores else None
            ),
            "confidence_type": (
                "vietocr_seq2seq_token_probability" if scores else "not_reported"
            ),
            "word_boxes": word_boxes,
            "latency_ms": round((time.monotonic() - started) * 1000, 2),
            "model_version": str(
                settings.get("model_version") or "vgg_seq2seq-local"
            ),
            "cpu_threads": cpu_threads,
            "quality_type": "character_plausibility_not_accuracy",
        })


def _find_office_executable() -> str | None:
    configured = os.environ.get("OCR_TEST_LIBREOFFICE", "").strip()
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for base in (Path("C:/Program Files"), Path("C:/Program Files (x86)")):
        candidate = base / "LibreOffice" / "program" / "soffice.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _convert_office_copy(path: Path):
    executable = _find_office_executable()
    if not executable:
        return None, None, (
            "CONVERTER_MISSING: LibreOffice is required; the source is unchanged."
        )
    owner = tempfile.TemporaryDirectory(
        prefix="ocr_test_convert_", dir=str(PROJECT_ROOT)
    )
    workspace = Path(owner.name)
    output = workspace / "output"
    output.mkdir()
    profile = (workspace / "profile").as_uri()
    try:
        result = subprocess.run(
            [
                executable,
                f"-env:UserInstallation={profile}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(output),
                str(path.resolve()),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=90,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        owner.cleanup()
        return None, None, (
            f"CONVERSION_FAILED: {type(exc).__name__}; source remains unchanged."
        )
    converted = output / f"{path.stem}.pdf"
    if result.returncode or not converted.is_file() or not converted.stat().st_size:
        owner.cleanup()
        return None, None, (
            "CONVERSION_FAILED: no intermediate PDF was produced; "
            "source remains unchanged."
        )
    return converted, owner, None


def _is_signature_metadata(text: str) -> bool:
    normalized = _normalize(text)
    markers = (
        "NGUOI KY",
        "KY BOI",
        "CONG THONG TIN DIEN TU",
        "THOI GIAN KY",
        "EMAIL:",
    )
    return any(marker in normalized for marker in markers)


def _print_ocr_diagnostic(path: Path, layout_report: dict | None) -> None:
    layout_report = layout_report or {"status": "NOT_RUN"}
    print(
        f"\n=== LAYOUT-CROP OCR ONLY: {path.name} | "
        f"{layout_report.get('status', 'UNKNOWN')} ==="
    )
    if layout_report.get("status") != "COMPLETED":
        detail = layout_report.get("error") or layout_report.get("reason")
        if detail:
            print(detail)
        return

    for block in layout_report.get("blocks", []):
        print(
            f"\n--- Page {block.get('page_number', 1)} | "
            f"{block.get('page_role', 'HEADER_ZONE')} | "
            f"Block {block.get('order')}: {block.get('label', '')} "
            f"| priority={block.get('selection_score', 0):.1f} "
            f"| engine={block.get('ocr_engine', 'unknown')} "
            f"| bbox={block.get('bbox_pixels') or block.get('bbox_pdf_points')} ---"
        )
        if block.get("likely_signature_metadata"):
            print("Cảnh báo: có metadata chữ ký; các dòng chứa số/ngày vẫn được giữ.")
        for observation in block.get("signature_metadata_observations", []):
            preserved = observation.get(
                "signature_lines_containing_document_fields", []
            )
            if preserved:
                print(
                    f"Dòng chữ ký có trường văn bản cần giữ "
                    f"({observation['engine']}): " + " | ".join(preserved)
                )
        candidates = block.get("ocr_candidates", [])
        if candidates:
            for candidate in candidates:
                marker = " [selected]" if candidate.get("selected") else ""
                quality = candidate.get("quality")
                quality_label = (
                    f"{float(quality):.3f}"
                    if quality is not None else "n/a (native text)"
                )
                print(
                    f"OCR {candidate['engine']}{marker} "
                    f"(quality={quality_label}):"
                )
                print(candidate.get("recognized_text") or "(OCR không trả về chữ.)")
                for match in candidate.get("catalog_matches", []):
                    print(
                        f"  YAML {candidate['engine']} candidate "
                        f"({match['similarity']:.2f}%; "
                        f"{match['candidate_scope']}; {match['review_status']}): "
                        f"{match['official_name']} "
                        f"[query: {match['query']!r}]"
                    )
                if not candidate.get("catalog_matches"):
                    print(
                        f"  YAML đối chiếu {candidate['engine']}: "
                        "không có ứng viên phù hợp."
                    )
            secondary = block.get("paddle_secondary", {})
            if not secondary.get("attempted"):
                print(f"PaddleOCR không chạy: {secondary.get('reason')}.")
            viet_sec = block.get("vietocr_secondary", {})
            if viet_sec and not viet_sec.get("attempted"):
                print(f"VietOCR không chạy: {viet_sec.get('reason')}.")
            comparison = block.get("catalog_match_comparison", {})
            compared_engines = comparison.get("engines_compared", [])
            if comparison.get("candidates"):
                for candidate in comparison["candidates"]:
                    engine_evidence = []
                    for engine, evidence in candidate["evidence_by_engine"].items():
                        best = max(
                            evidence,
                            key=lambda item: float(item.get("similarity") or 0),
                        )
                        engine_evidence.append(
                            f"{engine} {best.get('similarity', 0):.2f}%"
                        )
                    print(
                        "Đối chiếu YAML (chỉ là ứng viên, không chèn vào OCR): "
                        f"{candidate['official_name']} "
                        f"[{candidate['engine_agreement_count']}/"
                        f"{len(compared_engines)} engine: "
                        f"{', '.join(engine_evidence)}]"
                    )
            elif compared_engines:
                print(
                    "Đối chiếu YAML: không có ứng viên phù hợp; "
                    "giữ nguyên văn bản OCR của từng engine."
                )
        else:
            print(block.get("recognized_text") or "(OCR không trả về chữ.)")
            for match in block.get("catalog_matches", []):
                print(
                    "YAML candidate "
                    f"({match['similarity']:.2f}%; "
                    f"{match['candidate_scope']}; {match['review_status']}): "
                    f"{match['official_name']} "
                    f"[OCR query: {match['query']!r}]"
                )

    preview = layout_report.get("temporary_classification")
    if preview:
        print("\n=== PHÂN LOẠI / TẠO BẢN SAO TỰ ĐỘNG ===")
        print(
            "Danh mục: "
            f"{preview['provisional_category_path']} "
            f"| {preview['classification_status']}"
        )
        basis = preview.get("classification_basis") or {}
        filename_fields = preview.get("filename_fields") or {}
        print(
            "Bằng chứng: "
            f"cơ quan={basis.get('issuer_value')} ({basis.get('issuer')}); "
            f"loại={basis.get('document_type_value')} "
            f"({basis.get('document_type')}); "
            f"số={filename_fields.get('number')} ({basis.get('number')}); "
            f"ngày={filename_fields.get('date')} ({basis.get('date')})"
        )
        print(f"Tên file ứng viên: {preview['provisional_filename']}")
        if preview.get("file_operation_applied"):
            result = preview.get("file_operation_result") or {}
            print(f"Đã tạo bản phân loại: {result.get('destination_path')}")
        elif preview.get("auto_apply"):
            print(
                "Đủ điều kiện tự phân loại; đang ở chế độ xem trước, "
                "chưa sao chép file."
            )
        else:
            print(
                "Chưa đủ bằng chứng tự xác nhận; giữ file nguồn nguyên trạng."
            )


_TRUSTED_TEXT_ENGINES = {
    "tesseract", "paddleocr", "vietocr", "pdf_text_layer",
    "docx_native_text", "xlsx_native_text",
}


def _native_text_is_clean(text: str, minimum_characters: int = 150) -> bool:
    text = str(text or "").strip()
    if len(text) < minimum_characters:
        return False
    invalid = sum(
        char == "\ufffd" or (ord(char) < 32 and char not in "\n\r\t")
        for char in text
    )
    useful = sum(char.isalnum() for char in text)
    return (
        invalid / max(len(text), 1) <= 0.01
        and useful / max(len(text), 1) >= 0.45
    )


def _native_text_block(
    text: str,
    label: str,
    page_number: int,
    page_role: str,
    bbox_normalized: list[float],
    engine: str,
    config: dict,
    *,
    geometry_source: str,
) -> dict:
    candidate = {
        "engine": engine,
        "quality": 1.0,
        "confidence_type": "native_text_integrity",
        "quality_type": "native_text_integrity_not_ocr_accuracy",
        "recognized_text": text,
        "catalog_matches": _catalog_matches(
            text, config.get("organizations", []), label
        ),
    }
    return {
        "order": 0,
        "page_number": page_number,
        "page_role": page_role,
        "label": label,
        "layout_confidence": None,
        "bbox_normalized": bbox_normalized,
        "geometry_source": geometry_source,
        "ocr_engine": engine,
        "recognized_text": text,
        "ocr_candidates": [candidate],
        "catalog_matches": candidate["catalog_matches"],
        "likely_signature_metadata": _is_signature_metadata(text),
        "native_text_only": True,
    }


def _native_pdf_page_report(
    pdf_page, config: dict, page_number: int, page_role: str,
    source_path: Path | None = None,
) -> dict | None:
    page_dict = pdf_page.get_text("dict")
    page_rect = pdf_page.rect
    width, height = float(page_rect.width), float(page_rect.height)
    raw_blocks = []
    for item in page_dict.get("blocks", []):
        if item.get("type") != 0:
            continue
        text = "\n".join(
            "".join(span.get("text", "") for span in line.get("spans", []))
            for line in item.get("lines", [])
        ).strip()
        bbox = item.get("bbox")
        if text and isinstance(bbox, (tuple, list)) and len(bbox) == 4:
            raw_blocks.append((text, tuple(float(value) for value in bbox)))

    selected_text = "\n".join(text for text, _ in raw_blocks)
    if not _native_text_is_clean(selected_text):
        return None

    blocks = []
    for text, (x0, y0, x1, y1) in raw_blocks:
        top, bottom = y0 / max(height, 1), y1 / max(height, 1)
        signature_text = _is_signature_metadata(text)
        if page_role == "SIGNATURE_ZONE":
            if bottom < 0.40 and not signature_text:
                continue
            label = "text"
        elif top <= 0.19:
            label = "header"
        elif top <= 0.48 and 0.20 <= (x0 + x1) / max(2 * width, 1) <= 0.80:
            label = "doc_title"
        else:
            label = "text"
        normalized_bbox = [
            max(0.0, min(1.0, x0 / max(width, 1))),
            max(0.0, min(1.0, top)),
            max(0.0, min(1.0, x1 / max(width, 1))),
            max(0.0, min(1.0, bottom)),
        ]
        block = _native_text_block(
            text, label, page_number, page_role, normalized_bbox,
            "pdf_text_layer", config, geometry_source="pdf_points",
        )
        block["bbox_pdf_points"] = [x0, y0, x1, y1]
        blocks.append(block)
    if not blocks:
        return None
    for index, block in enumerate(blocks, 1):
        block["order"] = index
    return {
        "status": "COMPLETED",
        "method": "PyMuPDF clean native text fast-path",
        "page": page_number,
        "page_role": page_role,
        "page_size": [width, height],
        "page_size_unit": "pdf_points",
        "layout_detection_skipped": True,
        "native_text_quality": "clean_layer",
        "ocr_scope": "no_visual_ocr_needed_for_clean_text_layer",
        "full_page_ocr_performed": False,
        "blocks": blocks,
        "detected_blocks": len(raw_blocks),
        "reported_blocks": len(blocks),
        "field_candidates": _extract_document_fields(blocks, source_path),
    }


def _office_native_text_report(path: Path, config: dict) -> dict | None:
    suffix = path.suffix.lower()
    raw_blocks = []
    if suffix == ".docx":
        try:
            from docx import Document
            from docx.enum.text import WD_ALIGN_PARAGRAPH
        except ImportError:
            return None
        document = Document(str(path))
        header_parts = []
        for section_index, section in enumerate(document.sections):
            if section_index >= 2:
                break
            header = section.header
            header_parts.extend(
                paragraph.text.strip()
                for paragraph in header.paragraphs
                if paragraph.text.strip()
            )
            for table in header.tables[:2]:
                for row in table.rows:
                    cells = [
                        cell.text.strip()
                        for cell in row.cells
                        if cell.text.strip()
                    ]
                    if cells:
                        header_parts.append(" | ".join(cells))
        # A body's first table is often a long assignment/register table, not
        # the letterhead. Treat it as header evidence only when it is small.
        if document.tables:
            first_table = document.tables[0]
            if len(first_table.rows) <= 8 and len(first_table.columns) <= 4:
                for row in first_table.rows:
                    cells = [
                        cell.text.strip()
                        for cell in row.cells
                        if cell.text.strip()
                    ]
                    if cells:
                        header_parts.append(" | ".join(cells))
        header_text = "\n".join(dict.fromkeys(header_parts))
        if header_text:
            raw_blocks.append((header_text, "header", 1, "HEADER_ZONE", [0, .02, 1, .20]))

        paragraphs = [
            paragraph
            for paragraph in document.paragraphs
            if paragraph.text.strip()
        ]
        for index, paragraph in enumerate(paragraphs[:40]):
            text = paragraph.text.strip()
            folded = _normalize(text)
            style_name = _normalize(
                getattr(getattr(paragraph, "style", None), "name", "")
            )
            is_document_type_heading = any(
                re.match(
                    r"^\s*(?:\d+\s*[.)-]\s*)?"
                    + re.escape(term)
                    + r"\b",
                    folded,
                )
                for term in DOCUMENT_TYPE_LABELS
            )
            is_styled_heading = (
                index < 15
                and any(token in style_name for token in ("TITLE", "HEADING"))
            )
            is_centered_heading = (
                index < 15
                and paragraph.alignment == WD_ALIGN_PARAGRAPH.CENTER
            )
            is_title = index < 15 and (
                is_document_type_heading
                or is_styled_heading
                or is_centered_heading
            )
            top = min(.90, .02 + index * .022)
            label = (
                "doc_title" if is_title else
                "header" if index < 6 else
                "text"
            )
            role = "HEADER_ZONE" if index < 6 else "DOCUMENT_BODY"
            raw_blocks.append((
                text,
                label,
                1,
                role,
                [0, top, 1, min(.98, top + .02)],
            ))
        engine = "docx_native_text"
    elif suffix in {".xlsx", ".xlsm", ".xltx"}:
        try:
            from openpyxl import load_workbook
        except ImportError:
            return None
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = workbook.worksheets[0]
            rows = []
            for row in sheet.iter_rows(min_row=1, max_row=15, values_only=True):
                values = [str(value).strip() for value in row if value is not None and str(value).strip()]
                if values:
                    rows.append(" | ".join(values))
            text = "\n".join(rows)
        finally:
            workbook.close()
        if text:
            raw_blocks.append((text, "text", 1, "HEADER_ZONE", [0, .02, 1, .60]))
        engine = "xlsx_native_text"
    else:
        return None

    combined = "\n".join(item[0] for item in raw_blocks)
    if not _native_text_is_clean(combined, minimum_characters=80):
        return None
    blocks = [
        _native_text_block(
            text, label, page_number, role, bbox, engine, config,
            geometry_source="logical_document_order_estimate",
        )
        for text, label, page_number, role, bbox in raw_blocks
    ]
    for index, block in enumerate(blocks, 1):
        block["order"] = index
    return {
        "status": "COMPLETED",
        "method": f"{engine} native text fast-path",
        "page": 1,
        "page_role": "HEADER_ZONE",
        "layout_detection_skipped": True,
        "native_text_quality": "structured_source_text",
        "geometry_source": "logical_document_order_estimate_not_visual_coordinates",
        "ocr_scope": "no_visual_ocr_needed_for_structured_text",
        "full_page_ocr_performed": False,
        "blocks": blocks,
        "detected_blocks": len(blocks),
        "reported_blocks": len(blocks),
        "field_candidates": _extract_document_fields(blocks, path),
    }


def _layout_single_page_ocr(
    path: Path,
    config: dict,
    page_number: int = 1,
    page_role: str = "HEADER_ZONE",
    vietocr_budget: list[int] | None = None,
) -> dict:
    """Detect first-page regions, prioritize metadata/title crops, and OCR at most 10.

    The full rendered page is used only for layout detection. OCR receives only
    the selected block crops; this diagnostic never invokes the document Pipeline.
    """
    from PIL import Image
    import numpy as np
    import pymupdf
    started_model = False
    converted_path = None
    conversion_owner = None
    pdf_document = None
    native_fast_path_report = None
    try:
        suffix = path.suffix.lower()
        office_extensions = {
            ".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".xltx",
            ".ppt", ".pptx", ".odt", ".rtf",
        }
        source_path = path
        if suffix in office_extensions:
            converted_path, conversion_owner, conversion_error = (
                _convert_office_copy(path)
            )
            if converted_path is None:
                return {
                    "status": "FAILED",
                    "error_type": "OFFICE_CONVERSION_FAILED",
                    "error": conversion_error or "Office file could not be rendered.",
                }
            source_path = converted_path
            suffix = ".pdf"

        if suffix == ".pdf":
            pdf_document = pymupdf.open(source_path)
            if not len(pdf_document):
                return {"status": "SKIPPED", "reason": "PDF has no pages"}
            pdf_page = pdf_document[0]
            native_report = (
                _native_pdf_page_report(
                    pdf_page, config, page_number, page_role, path
                )
                if config.get("hybrid_ocr", {}).get(
                    "enable_fast_path_native", True
                )
                else None
            )
            if native_report:
                native_fields = native_report.get("field_candidates") or {}
                required_header_fields = (
                    (native_fields.get("issuer") or {}).get("value"),
                    (native_fields.get("number") or {}).get("value"),
                    (native_fields.get("date") or {}).get("value"),
                    (native_fields.get("document_type") or {}).get("value"),
                )
                if all(required_header_fields):
                    return native_report
                native_fast_path_report = native_report
            pix = pdf_page.get_pixmap(dpi=LAYOUT_DPI, alpha=False)
            image = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        elif suffix in IMAGE_EXTENSIONS:
            pdf_page = None
            image = _load_raster_image(path)
        else:
            return {
                "status": "SKIPPED",
                "reason": "This format has no rendered page-one image; no OCR was run.",
            }

        model = _layout_model(config)
        started_model = True
        predictions = list(model.predict(np.asarray(image)))
        if not predictions:
            return {"status": "NO_LAYOUT", "blocks": [], "reason": "Layout model returned no page result"}
        raw = getattr(predictions[0], "json", None)
        raw = raw() if callable(raw) else raw
        payload = raw.get("res", raw) if isinstance(raw, dict) else {}
        detected = payload.get("boxes", []) if isinstance(payload, dict) else []
        rows = []
        for box in detected:
            coords = box.get("coordinate") if isinstance(box, dict) else None
            if not isinstance(coords, (list, tuple)) or len(coords) != 4:
                continue
            try:
                x0, y0, x1, y1 = map(float, coords)
            except (ValueError, TypeError):
                continue
            x0=max(0,min(image.width,int(x0))); x1=max(0,min(image.width,int(x1)))
            y0=max(0,min(image.height,int(y0))); y1=max(0,min(image.height,int(y1)))
            if x1-x0 < 8 or y1-y0 < 8:
                continue
            rows.append({
                "detection_index": len(rows) + 1,
                "label": str(box.get("label", "")),
                "score": float(box.get("score", 0) or 0),
                "bbox_pixels": [x0, y0, x1, y1],
                "area": (x1 - x0) * (y1 - y0),
            })

        layout_detection_count = len(rows)
        rows = _add_title_gap_fallback(rows, (image.width, image.height))
        rows = _add_edge_header_fallback(rows, image, np)
        regions = _split_large_tables(rows, (image.width, image.height))
        eligible = []
        excluded = []
        for region in regions:
            region["ink_ratio"] = _region_ink_ratio(
                image, region["bbox_pixels"], np
            )
            if region["ink_ratio"] < MIN_INK_RATIO:
                excluded.append({
                    "detection_index": region["detection_index"],
                    "synthetic_region": region.get("synthetic_region", False),
                    "label": region["label"],
                    "bbox_pixels": region["bbox_pixels"],
                    "exclusion_reason": "blank_or_near_blank_crop",
                    "ink_ratio": round(region["ink_ratio"], 5),
                })
                continue
            priority, reasons = _region_priority(
                region, (image.width, image.height)
            )
            region["selection_score"] = priority
            region["selection_reasons"] = reasons
            eligible.append(region)

        eligible.sort(key=lambda row: (
            -row["selection_score"],
            row["bbox_pixels"][1],
            row["bbox_pixels"][0],
            row["area"],
        ))
        selected = []
        overlap_suppressed = 0
        limit_suppressed = 0
        for region in eligible:
            if len(selected) >= LAYOUT_BLOCK_LIMIT:
                limit_suppressed += 1
                excluded.append({
                    "detection_index": region["detection_index"],
                    "synthetic_region": region.get("synthetic_region", False),
                    "label": region["label"],
                    "bbox_pixels": region["bbox_pixels"],
                    "exclusion_reason": "block_limit",
                })
                continue
            x0, y0, x1, y1 = region["bbox_pixels"]
            duplicate = False
            for prior in selected:
                a, b, c, d = prior["bbox_pixels"]
                intersection = (
                    max(0, min(x1, c) - max(x0, a))
                    * max(0, min(y1, d) - max(y0, b))
                )
                if intersection / max(1, min(region["area"], prior["area"])) > 0.88:
                    duplicate = True
                    break
            if duplicate:
                overlap_suppressed += 1
                excluded.append({
                    "detection_index": region["detection_index"],
                    "label": region["label"],
                    "bbox_pixels": region["bbox_pixels"],
                    "exclusion_reason": "overlap_with_higher_priority_region",
                })
                continue
            selected.append(region)

        if not selected:
            if native_fast_path_report:
                native_fast_path_report["layout_fallback_status"] = "NO_USABLE_REGIONS"
                native_fast_path_report["layout_fallback_reason"] = (
                    "Native PDF text was retained; layout OCR found no usable crop."
                )
                return native_fast_path_report
            return {
                "status": "NO_USABLE_REGIONS",
                "blocks": [],
                "detected_blocks": layout_detection_count,
                "synthetic_regions_added": len(rows) - layout_detection_count,
                "prepared_regions": len(regions),
                "excluded_regions": excluded[:100],
                "reason": "No detected crop contained enough visible ink to OCR.",
            }

        settings = config.get("ocr", {})
        region_dpi = max(180, min(600, int(settings.get("region_dpi", 350))))
        max_pixels = max(
            100_000,
            min(
                3_000_000,
                int(config.get("hybrid_ocr", {}).get(
                    "max_region_pixels", MAX_REGION_PIXELS
                )),
            ),
        )
        tesseract = _TesseractBackend(config)
        paddle = _PaddleOCRBackend(config)
        paddle_availability = paddle.availability()
        vietocr = _VietOCRBackend(config)
        vietocr_availability = vietocr.availability()
        if vietocr_budget is None:
            vietocr_budget = [
                max(
                    0,
                    int(
                        config.get("hybrid_ocr", {}).get(
                            "max_vietocr_regions_per_document", 3
                        )
                    ),
                )
            ]
        vietocr_regions_run = 0
        native_page_text = None
        native_text_layer_error = None
        if pdf_page is not None and not int(
            getattr(pdf_page, "rotation", 0) or 0
        ) % 360:
            try:
                native_page_text = pdf_page.get_text("dict")
            except Exception as exc:
                native_text_layer_error = (
                    f"{type(exc).__name__}: {exc}"
                )
        organizations = config.get("organizations", [])
        secondary_quality_threshold = float(
            config.get("hybrid_ocr", {}).get(
                "conditional_paddle_threshold", 0.88
            )
        )
        blocks = list(
            native_fast_path_report.get("blocks", [])
            if native_fast_path_report else []
        )
        native_text_region_count = 0
        for index, region in enumerate(selected, start=1):
            crop, preprocessing = _render_region(
                image,
                region,
                pdf_page,
                region_dpi,
                max_pixels,
                Image,
                np,
            )
            label_key = str(region.get("label") or "").strip().lower()
            x0, y0, x1, y1 = region["bbox_pixels"]
            top_header_region = y0 / max(1, image.height) <= 0.35
            short_header_line = (
                top_header_region
                and (y1 - y0) / max(1, image.height) <= 0.05
            )
            psm = (
                7
                if label_key == "number" or short_header_line
                else 6
            )
            primary = tesseract.recognize(crop, psm=psm)
            candidate_reports = []
            primary_matches = _catalog_matches(
                primary.text, organizations, region["label"]
            )
            candidate_reports.append({
                "engine": primary.engine,
                "quality": round(primary.quality, 4),
                "selected": True,
                "recognized_text": primary.text,
                "model_version": primary.details.get("model_version"),
                "latency_ms": primary.details.get("latency_ms"),
                "confidence_type": primary.details.get("confidence_type"),
                "recognition_confidence_mean": primary.details.get(
                    "recognition_confidence_mean"
                ),
                "quality_type": primary.details.get("quality_type"),
                "catalog_matches": primary_matches,
            })

            issuer_region = label_key in {
                "header", "issuer", "seal", "letterhead"
            }
            good_issuer_match = any(
                float(match.get("similarity") or 0) >= 90
                and match.get("candidate_scope") == "specific_authority"
                for match in primary_matches
            )
            metadata_recheck_reason = _metadata_recheck_reason(
                label_key,
                primary.text,
                top_header=top_header_region,
                title_region=label_key in {
                    "doc_title", "title_fallback", "paragraph_title"
                },
            )
            has_header_number_or_date = bool(
                top_header_region
                and re.search(
                    r"(?:\bso\s*:|ngay\s+\d|thang\s+\d)",
                    _normalize(primary.text),
                )
            )
            run_paddle = (
                primary.quality < secondary_quality_threshold
                or (issuer_region and not good_issuer_match)
                or metadata_recheck_reason is not None
                or has_header_number_or_date
            )
            paddle_reason = (
                f"primary_quality_below_{secondary_quality_threshold:.2f}"
                if primary.quality < secondary_quality_threshold else
                "no_yaml_issuer_match_at_or_above_90"
                if issuer_region and not good_issuer_match else
                metadata_recheck_reason
                if metadata_recheck_reason else
                "header_number_or_date_second_opinion"
                if has_header_number_or_date else
                "primary_result_clear_secondary_skipped"
            )
            paddle_secondary = {
                "attempted": False,
                "reason": paddle_reason,
                "availability": paddle_availability,
                "disagrees_with_tesseract": None,
            }
            metadata_tesseract_retry = {
                "attempted": False,
                "reason": metadata_recheck_reason,
            }
            if metadata_recheck_reason:
                metadata_tesseract_retry["attempted"] = True
                try:
                    retry_crop, retry_preprocessing = _render_region(
                        image,
                        region,
                        pdf_page,
                        600,
                        max_pixels,
                        Image,
                        np,
                    )
                    retry_candidate = tesseract.recognize(
                        retry_crop,
                        psm=13,
                    )
                    retry_disagrees = (
                        _text_key(primary.text)
                        != _text_key(retry_candidate.text)
                    )
                    metadata_tesseract_retry.update({
                        "psm": 13,
                        "region_dpi": retry_preprocessing.get("region_dpi"),
                        "quality": round(retry_candidate.quality, 4),
                        "disagrees_with_primary": retry_disagrees,
                    })
                    candidate_reports.append({
                        "engine": retry_candidate.engine,
                        "quality": round(retry_candidate.quality, 4),
                        "selected": False,
                        "recognized_text": retry_candidate.text,
                        "model_version": retry_candidate.details.get(
                            "model_version"
                        ),
                        "latency_ms": retry_candidate.details.get(
                            "latency_ms"
                        ),
                        "confidence_type": retry_candidate.details.get(
                            "confidence_type"
                        ),
                        "recognition_confidence_mean": (
                            retry_candidate.details.get(
                                "recognition_confidence_mean"
                            )
                        ),
                        "quality_type": retry_candidate.details.get(
                            "quality_type"
                        ),
                        "psm": 13,
                        "region_dpi": retry_preprocessing.get("region_dpi"),
                        "metadata_retry_reason": metadata_recheck_reason,
                        "catalog_matches": _catalog_matches(
                            retry_candidate.text,
                            organizations,
                            region["label"],
                        ),
                    })
                except Exception as exc:
                    metadata_tesseract_retry["error"] = (
                        f"{type(exc).__name__}: {exc}"
                    )
            if run_paddle and paddle_availability.get("available"):
                paddle_secondary["attempted"] = True
                try:
                    secondary = paddle.recognize(crop, psm=psm)
                    disagrees = _text_key(primary.text) != _text_key(secondary.text)
                    paddle_secondary["disagrees_with_tesseract"] = disagrees
                    paddle_secondary["reason"] = (
                        "independent_second_opinion"
                        if not disagrees else "engine_disagreement_needs_review"
                    )
                    candidate_reports.append({
                        "engine": secondary.engine,
                        "quality": round(secondary.quality, 4),
                        "selected": False,
                        "recognized_text": secondary.text,
                        "model_version": secondary.details.get("model_version"),
                        "latency_ms": secondary.details.get("latency_ms"),
                        "confidence_type": secondary.details.get("confidence_type"),
                        "recognition_confidence_mean": secondary.details.get(
                            "recognition_confidence_mean"
                        ),
                        "quality_type": secondary.details.get("quality_type"),
                        "catalog_matches": _catalog_matches(
                            secondary.text, organizations, region["label"]
                        ),
                    })
                except Exception as exc:
                    paddle_secondary["error"] = f"{type(exc).__name__}: {exc}"
            elif run_paddle:
                paddle_secondary["reason"] = (
                    "secondary_engine_unavailable: "
                    + str(paddle_availability.get("reason", "unknown"))
                )

            inspect_handwriting = (
                top_header_region
                or label_key in {
                    "number", "header", "issuer", "doc_title",
                    "title_fallback", "seal", "letterhead",
                }
                or page_role == "SIGNATURE_ZONE"
            )
            handwriting_info = (
                _detect_blue_ink_handwriting(crop, config)
                if inspect_handwriting
                else {
                    "enabled": bool(
                        config.get("handwriting_ocr", {}).get("enabled", True)
                    ),
                    "blue_ink_ratio": 0.0,
                    "threshold": float(
                        config.get("handwriting_ocr", {}).get(
                            "min_blue_ink_ratio", 0.00004
                        )
                    ),
                    "detected": False,
                    "require_independent_agreement": bool(
                        config.get("handwriting_ocr", {}).get(
                            "require_independent_agreement", True
                        )
                    ),
                }
            )
            vietocr_trigger = (
                "blue_ink_handwriting_detected"
                if handwriting_info["detected"] else
                "vietnamese_diacritic_issuer_recovery"
                if issuer_region and not good_issuer_match else
                "multi_engine_disagreement_tiebreaker"
                if paddle_secondary.get("disagrees_with_tesseract") is True else
                "low_primary_quality_or_uncertain_header_metadata"
                if (
                    primary.quality < secondary_quality_threshold
                    or metadata_recheck_reason is not None
                ) else
                None
            )
            run_vietocr = vietocr_trigger is not None and vietocr_budget[0] > 0
            vietocr_secondary = {
                "attempted": False,
                "reason": (
                    vietocr_trigger
                    if run_vietocr
                    else "document_vietocr_budget_exhausted"
                    if vietocr_trigger is not None
                    else "primary_result_clear_vietocr_skipped"
                ),
                "availability": vietocr_availability,
                "disagrees_with_tesseract": None,
                "handwriting_detected": handwriting_info["detected"],
            }
            if run_vietocr and vietocr_availability.get("available"):
                vietocr_secondary["attempted"] = True
                vietocr_budget[0] = max(0, vietocr_budget[0] - 1)
                vietocr_regions_run += 1
                try:
                    viet_cand = vietocr.recognize(crop)
                    viet_disagrees = (
                        _text_key(primary.text) != _text_key(viet_cand.text)
                    )
                    vietocr_secondary["disagrees_with_tesseract"] = viet_disagrees
                    vietocr_secondary["lines_recognized"] = (
                        viet_cand.details.get("lines_recognized", 0)
                    )
                    candidate_reports.append({
                        "engine": viet_cand.engine,
                        "quality": round(viet_cand.quality, 4),
                        "selected": False,
                        "recognized_text": viet_cand.text,
                        "model_version": viet_cand.details.get("model_version"),
                        "latency_ms": viet_cand.details.get("latency_ms"),
                        "confidence_type": viet_cand.details.get(
                            "confidence_type"
                        ),
                        "recognition_confidence_mean": viet_cand.details.get(
                            "recognition_confidence_mean"
                        ),
                        "quality_type": viet_cand.details.get("quality_type"),
                        "lines_recognized": viet_cand.details.get(
                            "lines_recognized"
                        ),
                        "handwriting_detected": handwriting_info["detected"],
                        "vietocr_trigger": vietocr_trigger,
                        "catalog_matches": _catalog_matches(
                            viet_cand.text, organizations, region["label"]
                        ),
                    })
                except Exception as exc:
                    vietocr_secondary["error"] = f"{type(exc).__name__}: {exc}"
            elif run_vietocr:
                vietocr_secondary["reason"] = (
                    "vietocr_engine_unavailable: "
                    + str(vietocr_availability.get("reason", "unknown"))
                )

            native_text = _native_pdf_text_for_region(
                pdf_page,
                region["bbox_pixels"],
                (image.width, image.height),
                native_page_text,
            )
            if native_text:
                native_text_region_count += 1
                candidate_reports.append({
                    "engine": "pdf_text_layer",
                    "quality": None,
                    "selected": False,
                    "recognized_text": native_text,
                    "confidence_type": "not_applicable",
                    "quality_type": "native_text_evidence",
                    "catalog_matches": _catalog_matches(
                        native_text, organizations, region["label"]
                    ),
                })

            x0, y0, x1, y1 = region["bbox_pixels"]
            catalog_comparison = _compare_catalog_matches([
                {**candidate, "block_order": index}
                for candidate in candidate_reports
            ])
            signature_analysis = _signature_line_analysis(primary.text)
            signature_observations = []
            for candidate_report in candidate_reports:
                analysis = _signature_line_analysis(
                    candidate_report.get("recognized_text", "")
                )
                if analysis["signature_metadata_lines"]:
                    signature_observations.append({
                        "engine": candidate_report["engine"],
                        **analysis,
                    })
            block = {
                "order": index,
                "label": region["label"],
                "layout_confidence": region["score"],
                "selection_score": round(region["selection_score"], 2),
                "selection_reasons": region["selection_reasons"],
                "detection_index": region["detection_index"],
                "synthetic_region": region.get("synthetic_region", False),
                "bbox_pixels": region["bbox_pixels"],
                "bbox_normalized": [
                    round(x0 / image.width, 6),
                    round(y0 / image.height, 6),
                    round(x1 / image.width, 6),
                    round(y1 / image.height, 6),
                ],
                "parent_bbox_pixels": region.get("parent_bbox_pixels"),
                "subregion": region.get("subregion"),
                "split_reason": region.get("split_reason"),
                "ocr_engine": primary.engine,
                "ocr_model_version": primary.details.get("model_version"),
                "ocr_latency_ms": primary.details.get("latency_ms"),
                "recognized_text": primary.text,
                "ocr_preprocessing": preprocessing,
                "ocr_candidates": candidate_reports,
                "native_text_layer": native_text or None,
                "native_text_disagrees_with_tesseract": (
                    bool(native_text)
                    and _text_key(primary.text) != _text_key(native_text)
                ),
                "catalog_match_comparison": catalog_comparison,
                "paddle_secondary": paddle_secondary,
                "vietocr_secondary": vietocr_secondary,
                "handwriting_analysis": handwriting_info,
                "metadata_tesseract_retry": metadata_tesseract_retry,
                "needs_human_review": (
                    paddle_secondary.get("disagrees_with_tesseract") is True
                    or vietocr_secondary.get("disagrees_with_tesseract") is True
                    or handwriting_info.get("detected") is True
                    or metadata_tesseract_retry.get(
                        "disagrees_with_primary"
                    ) is True
                    or (
                        bool(native_text)
                        and _text_key(primary.text) != _text_key(native_text)
                    )
                    or not primary.text.strip()
                    or primary.quality < 0.78
                ),
                "signature_analysis": signature_analysis,
                "signature_metadata_observations": signature_observations,
                "likely_signature_metadata": bool(signature_observations),
                "catalog_matches": primary_matches,
            }
            blocks.append(block)

        model_dir = _resolve_layout_model_dir(config)
        weights=model_dir/"inference.pdiparams"
        for block_order, block in enumerate(blocks, start=1):
            block["order"] = block_order
        field_candidates = _extract_document_fields(blocks, path)
        return {
            "status": "COMPLETED",
            "method": (
                "PP-DocLayout crop OCR with native text evidence, "
                "conditional secondary PaddleOCR, and VietOCR vgg_seq2seq "
                "for Vietnamese diacritics & handwriting"
            ),
            "page": 1,
            "page_size": [image.width, image.height],
            "layout_dpi": LAYOUT_DPI if pdf_page is not None else None,
            "region_dpi": region_dpi,
            "model_name": config.get("ocr_layout", {}).get("model_name"),
            "model_dir": str(model_dir),
            "weights_sha256": (
                hashlib.sha256(weights.read_bytes()).hexdigest()
                if weights.is_file() else None
            ),
            "source_conversion": (
                "LibreOffice temporary PDF" if converted_path else None
            ),
            "ocr_scope": "selected_layout_crops_only",
            "full_page_ocr_performed": False,
            "native_text_layer": {
                "status": (
                    "unavailable"
                    if pdf_page is None
                    else "read_error"
                    if native_text_layer_error
                    else "available"
                    if native_page_text is not None
                    else "skipped_rotated_page"
                ),
                "regions_with_text": native_text_region_count,
                "error": native_text_layer_error,
                "used_as_ocr_truth": False,
            },
            "ocr_backend_policy": {
                "primary": "Tesseract",
                "secondary": (
                    "Tesseract PSM 13 at 600 DPI for uncertain header metadata; "
                    "PaddleOCR PP-OCRv5 for low-quality/unmatched regions; "
                    "VietOCR vgg_seq2seq for Vietnamese diacritics, handwriting "
                    "(blue-ink detection), and 3-engine consensus tie-breaking"
                ),
                "comparison": (
                    "Each engine is matched independently against the YAML "
                    "catalog; candidates never modify recognized OCR text."
                ),
                "tesseract_remains_selected": True,
                "paddleocr_availability": paddle_availability,
                "vietocr_availability": vietocr_availability,
                "vietocr_regions_processed": vietocr_regions_run,
            },
            "region_selection_policy": (
                "Rank layout labels and page position for issuer/number/date/title; "
                "reject near-empty crops; add a small title-gap fallback; split large "
                "tables into overlapping bands."
            ),
            "organization_catalog_size": len(organizations),
            "organization_catalog_sources": (
                config.get("_administrative_unit_yaml_sources", 0)
            ),
            "detected_blocks": layout_detection_count,
            "synthetic_regions_added": len(rows) - layout_detection_count,
            "prepared_regions": len(regions),
            "reported_blocks": len(blocks),
            "block_limit": LAYOUT_BLOCK_LIMIT,
            "selection_statistics": {
                "blank_regions": sum(
                    item["exclusion_reason"] == "blank_or_near_blank_crop"
                    for item in excluded
                ),
                "overlap_suppressed": overlap_suppressed,
                "block_limit_suppressed": limit_suppressed,
            },
            "excluded_regions": excluded[:100],
            "excluded_regions_truncated": max(0, len(excluded) - 100),
            "reading_order": "priority_score_then_top_to_bottom_left_to_right",
            "blocks": blocks,
            "field_candidates": field_candidates,
            "temporary_classification": _temporary_classification_preview(
                path, field_candidates, blocks, config
            ),
        }
    except Exception as exc:
        if native_fast_path_report:
            native_fast_path_report["layout_fallback_status"] = "FAILED"
            native_fast_path_report["layout_fallback_error"] = (
                f"{type(exc).__name__}: {exc}"
            )
            return native_fast_path_report
        return {"status":"FAILED","model_initialization_attempted":started_model,
            "error_type":type(exc).__name__,"error":str(exc)}
    finally:
        if pdf_document is not None:
            pdf_document.close()
        if conversion_owner is not None:
            conversion_owner.cleanup()


def _load_raster_image(path: Path):
    from PIL import Image

    if path.suffix.lower() in {".heic", ".heif"}:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    with Image.open(path) as source_image:
        source_image.seek(0)
        return source_image.convert("RGB")


def _save_layout_page_pdf(document, page_index: int, destination: Path) -> None:
    import pymupdf

    one_page = pymupdf.open()
    try:
        one_page.insert_pdf(
            document,
            from_page=page_index,
            to_page=page_index,
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        one_page.save(destination)
    finally:
        one_page.close()


def _layout_first_page_ocr(path: Path, config: dict) -> dict:
    """Scan up to the configured page limit, stopping when metadata is complete."""
    office_extensions = {
        ".doc", ".docx", ".xls", ".xlsx", ".xlsm", ".xltx",
        ".ppt", ".pptx", ".odt", ".rtf",
    }
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return _layout_single_page_ocr(path, config)
    if suffix not in office_extensions | {".pdf"}:
        return _layout_single_page_ocr(path, config)

    pdf_source = path
    conversion_owner = None
    native_fast_path_error = None
    if suffix in office_extensions:
        if config.get("hybrid_ocr", {}).get("enable_fast_path_native", True):
            try:
                native_report = _office_native_text_report(path, config)
            except Exception as exc:
                native_report = None
                native_fast_path_error = f"{type(exc).__name__}: {exc}"
            if native_report:
                native_report["temporary_classification"] = (
                    _temporary_classification_preview(
                        path,
                        native_report.get("field_candidates") or {},
                        native_report.get("blocks") or [],
                        config,
                    )
                )
                return native_report
        pdf_source, conversion_owner, conversion_error = _convert_office_copy(path)
        if pdf_source is None:
            return {
                "status": "FAILED",
                "error_type": "OFFICE_CONVERSION_FAILED",
                "error": conversion_error or "Office file could not be rendered.",
                "native_text_fast_path_error": native_fast_path_error,
            }

    import pymupdf

    document = None
    page_owner = None
    try:
        document = pymupdf.open(pdf_source)
        if not len(document):
            return {"status": "SKIPPED", "reason": "PDF has no pages"}
        max_pages = _configured_layout_max_pages(config)
        candidate_page_indices = [0]
        if len(document) > 1 and max_pages > 1:
            candidate_page_indices.append(len(document) - 1)
        cover_fallback_enabled = config.get("ocr_layout", {}).get(
            "cover_fallback_page_2", True
        )
        if (
            len(document) > 2
            and max_pages > 2
            and cover_fallback_enabled
        ):
            candidate_page_indices.append(1)
        candidate_page_indices = list(dict.fromkeys(candidate_page_indices))
        page_owner = tempfile.TemporaryDirectory(
            prefix="ocr_test_pages_", dir=str(PROJECT_ROOT)
        )
        blocks = []
        page_reports = []
        page_errors = []
        field_candidates = {}
        pages_processed = []
        stopped_early = False
        vietocr_budget = [
            max(
                0,
                int(
                    config.get("hybrid_ocr", {}).get(
                        "max_vietocr_regions_per_document", 3
                    )
                ),
            )
        ]

        for page_position, page_index in enumerate(candidate_page_indices):
            page_number = page_index + 1
            page_role = (
                "HEADER_ZONE" if page_index == 0 else
                "SIGNATURE_ZONE" if page_index == len(document) - 1 else
                "HEADER_ZONE_FALLBACK"
            )
            page_path = pdf_source
            if page_index:
                page_path = (
                    Path(page_owner.name) / f"page_{page_index + 1}.pdf"
                )
                _save_layout_page_pdf(document, page_index, page_path)

            page_report = _layout_single_page_ocr(
                page_path,
                config,
                page_number=page_number,
                page_role=page_role,
                vietocr_budget=vietocr_budget,
            )
            page_reports.append(page_report)
            if page_report.get("status") != "COMPLETED":
                page_errors.append({
                    "page": page_index + 1,
                    "status": page_report.get("status"),
                    "error": page_report.get("error")
                    or page_report.get("reason"),
                })
                if page_index == 0 and page_report.get("status") == "FAILED":
                    return page_report
                continue

            pages_processed.append(page_index + 1)
            for block in page_report.get("blocks", []):
                blocks.append({
                    **block,
                    "order": len(blocks) + 1,
                    "page_number": page_number,
                    "page_role": page_role,
                })
            field_candidates = _extract_document_fields(blocks, path)
            if all((
                (field_candidates.get("issuer") or {}).get("value"),
                (field_candidates.get("number") or {}).get("value"),
                (field_candidates.get("date") or {}).get("value"),
                (field_candidates.get("document_type") or {}).get("value"),
            )) and (
                page_role != "HEADER_ZONE"
                or len(candidate_page_indices) == 1
            ):
                stopped_early = page_position + 1 < len(candidate_page_indices)
                break
            # The last page is always inspected. Page 2 is only a fallback
            # when page 1 looks like a cover and its number/title is still
            # missing after the last-page signature pass.
            if (
                page_role == "SIGNATURE_ZONE"
                and page_position + 1 < len(candidate_page_indices)
            ):
                page_one_text = "\n".join(
                    block.get("recognized_text", "")
                    for block in blocks
                    if block.get("page_number") == 1
                )
                page_one_number = field_candidates.get("number") or {}
                has_number = bool(
                    page_one_number.get("value")
                    or page_one_number.get("candidate")
                )
                has_title = bool(
                    _temporary_summary_candidate(blocks)
                )
                page_one_is_cover = (
                    any(marker in _normalize(page_one_text) for marker in (
                        "CAM NANG", "BO BIEU MAU", "BO PHU LUC",
                        "LUAN VAN THAC SI", "LUAN VAN THAC SY",
                    ))
                    or (not has_title and not has_number)
                )
                if not page_one_is_cover or (has_number and has_title):
                    stopped_early = True
                    break

        first_report = page_reports[0]
        if not blocks:
            return {
                **first_report,
                "pages_available": len(document),
                "pages_processed": pages_processed,
                "page_scan_errors": page_errors,
            }
        statistics = {
            "blank_regions": 0,
            "overlap_suppressed": 0,
            "block_limit_suppressed": 0,
        }
        for page_report in page_reports:
            for key, value in (
                page_report.get("selection_statistics") or {}
            ).items():
                statistics[key] = statistics.get(key, 0) + int(value or 0)

        result = {
            **first_report,
            "status": "COMPLETED",
            "method": "Fast-path text extraction + targeted PP-DocLayout crop OCR",
            "page": 1,
            "pages_available": len(document),
            "pages_processed": pages_processed,
            "page_scan_policy": {
                "max_pages": max_pages,
                "candidate_page_indices_zero_based": candidate_page_indices,
                "policy": "first_page_and_last_page_then_page_two_if_header_fields_are_missing",
                "stopped_when_metadata_complete": stopped_early,
                "per_page_crop_limit": LAYOUT_BLOCK_LIMIT,
            },
            "page_scan_errors": page_errors,
            "model_name": config.get("ocr_layout", {}).get("model_name"),
            "model_dir": str(_resolve_layout_model_dir(config)),
            "weights_sha256": next((
                report.get("weights_sha256") for report in page_reports
                if report.get("weights_sha256")
            ), None),
            "page_methods": [
                {
                    "page": page_index + 1,
                    "method": page_report.get("method"),
                    "layout_detection_skipped": page_report.get(
                        "layout_detection_skipped", False
                    ),
                    "ocr_scope": page_report.get("ocr_scope"),
                }
                for page_index, page_report in zip(
                    [index for index in candidate_page_indices if index + 1 in pages_processed],
                    [report for report in page_reports if report.get("status") == "COMPLETED"],
                )
            ],
            "source_conversion": (
                "LibreOffice temporary PDF" if conversion_owner else None
            ),
            "native_text_fast_path_error": native_fast_path_error,
            "blocks": blocks,
            "reported_blocks": len(blocks),
            "detected_blocks": sum(
                int(report.get("detected_blocks") or 0)
                for report in page_reports
            ),
            "prepared_regions": sum(
                int(report.get("prepared_regions") or 0)
                for report in page_reports
            ),
            "selection_statistics": statistics,
            "field_candidates": field_candidates,
            "temporary_classification": _temporary_classification_preview(
                path, field_candidates, blocks, config
            ),
        }
        return result
    finally:
        if document is not None:
            document.close()
        if page_owner is not None:
            page_owner.cleanup()
        if conversion_owner is not None:
            conversion_owner.cleanup()


def _summarize(entries: list[dict], input_count: int) -> dict:
    operations = [
        entry.get("file_operation", {}).get("status")
        for entry in entries
    ]
    fallback_classifications = sum(
        (
            (entry.get("diagnostics", {}).get("layout_ocr") or {})
            .get("temporary_classification") or {}
        ).get("classification_status") == "best_effort_fallback"
        for entry in entries
    )
    confirmed_classifications = sum(
        (
            (entry.get("diagnostics", {}).get("layout_ocr") or {})
            .get("temporary_classification") or {}
        ).get("classification_status") == "auto_confirmed"
        for entry in entries
    )
    pending_confirmation = 0
    review_operations = {
        "not_applied", "copied_for_review", "already_copied_for_review"
    }
    for entry, operation in zip(entries, operations):
        if operation in review_operations:
            pending_confirmation += 1
            continue
        if operation == "dry_run":
            preview = (
                (entry.get("diagnostics", {}).get("layout_ocr") or {})
                .get("temporary_classification") or {}
            )
            reasons = preview.get("auto_apply_reasons") or []
            if any(
                reason not in {"copy_disabled_by_default", "best_effort_fallback"}
                for reason in reasons
            ):
                pending_confirmation += 1
    ocr_statuses = [
        entry.get(
            "ocr_status",
            entry.get("source_ocr_status", entry.get("status")),
        )
        for entry in entries
    ]
    return {
        "input_files": input_count,
        "processed_files": sum(entry["status"] == "processed" for entry in entries),
        "skipped_files": sum(entry["status"] == "skipped" for entry in entries),
        "error_files": sum(entry["status"] == "error" for entry in entries),
        "ocr_cache_hits": sum(
            entry.get("ocr_cache_hit") is True for entry in entries
        ),
        "classification_cache_hits": sum(
            entry.get("classification_cache_hit") is True for entry in entries
        ),
        "ocr_error_files": ocr_statuses.count("error"),
        "ocr_skipped_files": ocr_statuses.count("skipped"),
        "copied_files": (
            operations.count("copied")
            + operations.count("already_copied")
            + operations.count("copied_for_review")
            + operations.count("already_copied_for_review")
        ),
        "copied_for_review_files": (
            operations.count("copied_for_review")
            + operations.count("already_copied_for_review")
        ),
        "auto_confirmed_classified_files": confirmed_classifications,
        "fallback_classified_files": fallback_classifications,
        "pending_confirmation_files": pending_confirmation,
        "dry_run_files": operations.count("dry_run"),
        "copy_error_files": operations.count("failed"),
    }


def _write_report(report: dict, report_path: Path = REPORT_PATH) -> None:
    summary = _summarize(
        report["files"], report["summary"]["input_files"]
    )
    inventory = report.get("input_inventory") or {}
    summary["discovered_files"] = inventory.get(
        "discovered_files", summary["input_files"]
    )
    summary["unsupported_file_count"] = len(
        inventory.get("unsupported_files") or []
    )
    report["summary"] = summary
    _atomic_json(report_path, report)
    if report.get("status") == "running":
        return
    csv_path = report_path.with_suffix(".csv")
    temporary_csv = csv_path.with_name(f"{csv_path.name}.{uuid.uuid4().hex}.tmp")
    columns = (
        "source_file", "status", "ocr_status", "pages_processed",
        "recognized_text", "issuer", "document_type", "number", "date",
        "signature_date", "classification_status", "provisional_filename",
        "file_operation", "error",
    )
    try:
        with temporary_csv.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            for entry in report["files"]:
                layout = (
                    (entry.get("diagnostics") or {}).get("layout_ocr") or {}
                )
                fields = layout.get("field_candidates") or {}
                preview = layout.get("temporary_classification") or {}
                operation = entry.get("file_operation") or {}
                writer.writerow({
                    "source_file": Path(str(entry.get("source_path") or "")).name,
                    "status": entry.get("status"),
                    "ocr_status": entry.get("ocr_status", entry.get("source_ocr_status")),
                    "pages_processed": ",".join(
                        str(page) for page in layout.get("pages_processed", [])
                    ),
                    "recognized_text": entry.get("recognized_text", ""),
                    "issuer": (fields.get("issuer") or {}).get("value")
                        or (fields.get("issuer") or {}).get("candidate"),
                    "document_type": (fields.get("document_type") or {}).get("value")
                        or (fields.get("document_type") or {}).get("candidate"),
                    "number": (fields.get("number") or {}).get("value")
                        or (fields.get("number") or {}).get("candidate"),
                    "date": (fields.get("date") or {}).get("value")
                        or (fields.get("date") or {}).get("candidate"),
                    "signature_date": (fields.get("signature_date") or {}).get("value")
                        or (fields.get("signature_date") or {}).get("candidate"),
                    "classification_status": preview.get("classification_status"),
                    "provisional_filename": preview.get("provisional_filename"),
                    "file_operation": operation.get("status"),
                    "error": (entry.get("error") or entry.get("ocr_error") or {}).get("message"),
                })
        os.replace(temporary_csv, csv_path)
    finally:
        temporary_csv.unlink(missing_ok=True)


def _diagnostic_configuration(config: dict) -> dict:
    layout_config = config.get("ocr_layout", {})
    max_pages = _configured_layout_max_pages(config)
    return {
        "run_profile": "adaptive_layout_crop_ocr",
        "recognition_scope": (
            f"Read page 1 and the last page, then page 2 only if key fields "
            f"remain missing (maximum {max_pages} pages); at most "
            f"{LAYOUT_BLOCK_LIMIT} prioritized OCR crops per scanned page. "
            "Clean PDF/Office text uses a labeled native-text fast path."
        ),
        "full_page_ocr_performed": False,
        "standalone": {
            "imports_application_modules": False,
            "reads_yaml_data_directly": True,
            "classification_and_rename": (
                "classify using OCR, YAML, filename evidence, and safe "
                "same-number hints; copies require explicit --apply-copies "
                "and source files remain unchanged"
            ),
            "automatic_copy_enabled": bool(
                config.get("_apply_classification_copies", False)
            ),
        },
        "ocr_engine": (
            "Tesseract PSM 7 primary; PSM 13 at 600 DPI for uncertain header "
            "metadata; PaddleOCR second opinion for low-quality, unmatched "
            "issuer, or unresolved fields"
        ),
        "layout_dpi": LAYOUT_DPI,
        "pdf_crop_dpi": max(
            180, min(600, int(config.get("ocr", {}).get("region_dpi", 350)))
        ),
        "minimum_crop_ink_ratio": MIN_INK_RATIO,
        "maximum_region_pixels": min(
            MAX_REGION_PIXELS,
            int(config.get("hybrid_ocr", {}).get(
                "max_region_pixels", MAX_REGION_PIXELS
            )),
        ),
        "office_conversion": (
            "Read DOCX/XLSX native text first; use LibreOffice temporary PDF "
            "only when structured text is unavailable"
        ),
        "layout_model": {
            "name": layout_config.get("model_name"),
            "model_dir": layout_config.get("model_dir"),
            "used_for_page_layout_detection_when_native_fast_path_is_unavailable": True,
            "max_pages": max_pages,
            "max_crops_per_page": LAYOUT_BLOCK_LIMIT,
        },
        "organization_catalog": {
            "entry_count": len(config.get("organizations", [])),
            "administrative_unit_yaml_sources": config.get(
                "_administrative_unit_yaml_sources", 0
            ),
            "catalog_matches_are_evidence_for_specific_authority_normalization": True,
            "candidate_scope_is_reported": True,
            "note": (
                "ocr_test reads YAML catalog data directly and merges aliases "
                "locally; confirmed YAML names are stored as metadata and never "
                "inserted into raw OCR text."
            ),
        },
        "ground_truth_evaluation": (
            "Optional human-verified labels; searchable PDF text is not treated as ground truth."
        ),
    }


def _reclassify_existing_report(
    source_report_path: Path,
    output_report_path: Path,
    output_dir: Path,
    config: dict,
    dry_run: bool = False,
) -> dict:
    source_report = json.loads(
        source_report_path.read_text(encoding="utf-8-sig")
    )
    source_entries = source_report.get("files")
    if not isinstance(source_entries, list):
        raise ValueError("OCR report must contain a 'files' list.")

    input_dir = Path(str(source_report.get("input_directory") or PROJECT_ROOT))
    if not input_dir.is_absolute():
        input_dir = (source_report_path.parent / input_dir).resolve()
    else:
        input_dir = input_dir.resolve()
    source_report_path = source_report_path.resolve()
    output_dir = output_dir.resolve()
    output_report_path = output_report_path.resolve()
    if output_report_path == source_report_path:
        raise ValueError("Reclassification output report must not overwrite the OCR report.")
    if _is_relative_to(output_dir, input_dir):
        raise ValueError("Reclassification output directory must be outside the input directory.")
    if _is_relative_to(output_report_path, input_dir):
        raise ValueError("Reclassification output report must be outside the input directory.")
    run_config = copy.deepcopy(config)
    run_config["output_dir"] = str(output_dir)
    run_config["_apply_classification_copies"] = not dry_run
    report = {
        "report_version": 5,
        "created_at": _now(),
        "finished_at": None,
        "status": "running",
        "input_directory": str(input_dir),
        "source_ocr_report": str(source_report_path.resolve()),
        "report_path": str(output_report_path.resolve()),
        "reclassification": {
            "ocr_rerun": False,
            "reason": "Reused OCR evidence from the source report.",
            "output_directory": str(output_dir),
            "dry_run": dry_run,
            "field_candidates_recomputed_from_saved_ocr_blocks": True,
        },
        "configuration": _diagnostic_configuration(run_config),
        "summary": {"input_files": len(source_entries)},
        "files": [],
    }
    for source_entry in source_entries:
        diagnostics = source_entry.get("diagnostics")
        if not isinstance(diagnostics, dict):
            continue
        layout = diagnostics.get("layout_ocr")
        if not isinstance(layout, dict) or not layout.get("blocks"):
            continue
        source_path = Path(str(source_entry.get("source_path") or ""))
        if not source_path.is_absolute():
            source_path = input_dir / str(
                source_entry.get("relative_path") or source_path
            )
        saved_fields = layout.get("field_candidates") or {}
        saved_issuer = saved_fields.get("issuer") or {}
        saved_type = saved_fields.get("document_type") or {}
        saved_evidence = "\n".join((
            str(source_entry.get("recognized_text") or ""),
            str(saved_issuer.get("candidate") or ""),
            str(saved_type.get("evidence") or ""),
        )).upper()
        center_evidence = (
            "TRUNG TÂM" in saved_evidence
            or "TRUNG TAM" in _normalize(saved_evidence)
            or "TTCUDVSNC" in _normalize(saved_evidence)
            or "TTCƯDVSNC" in saved_evidence
        )
        if center_evidence:
            locality_context = []
            for context_block in layout["blocks"]:
                context_label = str(context_block.get("label") or "").lower()
                context_text = str(context_block.get("recognized_text") or "")
                if (
                    context_block.get("page_number", 1) in {1, "1"}
                    and context_label in {
                        "header", "doc_title", "title_fallback",
                        "paragraph_title", "letterhead",
                    }
                    and re.search(
                        r"\b(?:XÃ|XA|PHƯỜNG|PHUONG|ĐẶC KHU|DAC KHU)\b",
                        context_text,
                        re.I,
                    )
                ):
                    locality_context.extend(context_text.splitlines())
            for block in layout["blocks"]:
                label = str(block.get("label") or "")
                block_text = str(block.get("recognized_text") or "")
                if (
                    block.get("page_number", 1) not in {1, "1"}
                    or label.lower() not in {
                        "header", "doc_title", "title_fallback",
                        "paragraph_title", "letterhead",
                    }
                    or not any(term in block_text.upper() for term in (
                        "TRUNG TÂM", "TRUNG TAM", "TTCUDVSNC", "TTCƯDVSNC",
                    ))
                ):
                    continue
                ocr_candidates = block.get("ocr_candidates")
                if isinstance(ocr_candidates, list) and ocr_candidates:
                    for candidate in ocr_candidates:
                        if isinstance(candidate, dict):
                            candidate_text = str(
                                candidate.get("recognized_text") or ""
                            )
                            center_lines = []
                            for line in candidate_text.splitlines():
                                match = re.search(
                                    r"(?i)\bTRUNG\s+T(?:ÂM|AM)\b.*",
                                    line,
                                )
                                if match:
                                    center_lines.append(match.group(0))
                            focused_text = "\n".join((
                                *center_lines,
                                *locality_context,
                            ))
                            candidate["catalog_matches"] = _catalog_matches(
                                focused_text or candidate_text,
                                run_config.get("organizations", []),
                                label,
                            )
                else:
                    center_lines = []
                    for line in block_text.splitlines():
                        match = re.search(
                            r"(?i)\bTRUNG\s+T(?:ÂM|AM)\b.*",
                            line,
                        )
                        if match:
                            center_lines.append(match.group(0))
                    block["catalog_matches"] = _catalog_matches(
                        "\n".join((*center_lines, *locality_context)) or block_text,
                        run_config.get("organizations", []),
                        label,
                    )
        layout["field_candidates"] = _extract_document_fields(
            layout["blocks"], source_path
        )
    batch_issuer_hints = _batch_issuer_hints(
        source_entries,
        run_config.get("organizations", []),
    )
    _write_report(report, output_report_path)

    for source_entry in source_entries:
        entry = copy.deepcopy(source_entry)
        entry["source_ocr_status"] = source_entry.get("status")
        source_path = Path(str(entry.get("source_path") or ""))
        if not source_path.is_absolute():
            relative = entry.get("relative_path")
            source_path = input_dir / str(relative or source_path)
        source_path = source_path.resolve()
        entry["source_path"] = str(source_path)
        if not source_path.is_file():
            entry["status"] = "error"
            entry["error"] = {
                "type": "SOURCE_FILE_MISSING",
                "message": f"Source file does not exist: {source_path}",
            }
            entry["file_operation"] = {
                "status": "failed",
                "error": entry["error"]["message"],
            }
            report["files"].append(entry)
            _write_report(report, output_report_path)
            continue

        source_hash = _file_sha256(source_path)
        expected_hash = str(entry.get("sha256") or "")
        if expected_hash and source_hash.casefold() != expected_hash.casefold():
            entry["status"] = "error"
            entry["error"] = {
                "type": "SOURCE_HASH_MISMATCH",
                "message": (
                    "Source SHA-256 no longer matches the original OCR report; "
                    "no copy was made."
                ),
            }
            entry["file_operation"] = {
                "status": "failed",
                "error": entry["error"]["message"],
            }
            report["files"].append(entry)
            _write_report(report, output_report_path)
            continue
        entry["sha256"] = source_hash

        diagnostics = entry.get("diagnostics")
        if not isinstance(diagnostics, dict):
            diagnostics = {}
            entry["diagnostics"] = diagnostics
        layout = diagnostics.get("layout_ocr")
        if not isinstance(layout, dict):
            layout = {}
        preview = _temporary_classification_preview(
            source_path,
            layout.get("field_candidates") or {},
            layout.get("blocks") or [],
            run_config,
            batch_issuer_hints,
        )
        layout["temporary_classification"] = preview
        diagnostics["layout_ocr"] = layout
        if dry_run:
            file_operation = {
                "status": "dry_run",
                "reason": "classification_copy_disabled_by_cli",
            }
        else:
            try:
                file_operation = _copy_classified_file(source_path, preview)
            except OSError as exc:
                file_operation = {
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}",
                }
        preview["file_operation_result"] = file_operation
        preview["file_operation_applied"] = file_operation.get("status") in {
            "copied",
            "already_copied",
            "copied_for_review",
            "already_copied_for_review",
        }
        entry["file_operation"] = file_operation
        entry["status"] = (
            "error" if file_operation.get("status") == "failed" else "processed"
        )
        if entry["status"] == "error":
            entry["error"] = {
                "type": "FILE_COPY_FAILED",
                "message": file_operation.get("error") or "File copy failed.",
            }
        report["files"].append(entry)
        if len(report["files"]) % 20 == 0:
            _write_report(report, output_report_path)

    report["status"] = (
        "completed_with_errors"
        if report["summary"]["error_files"]
        else "completed"
    )
    report["finished_at"] = _now()
    _write_report(report, output_report_path)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Standalone multi-page layout-crop OCR with evidence-based "
            "classification and filename previews."
        )
    )
    parser.add_argument("--input-dir", type=Path, default=INPUT_DIR)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument(
        "--reprocess-all",
        action="store_true",
        help="Ignore saved OCR results and OCR every input file again.",
    )
    parser.add_argument(
        "--reclassify-report",
        type=Path,
        help="Reuse an existing OCR JSON report and copy its files without rerunning OCR.",
    )
    parser.add_argument(
        "--reclassify-output-dir",
        type=Path,
        default=PROJECT_ROOT / "ket_qua_phan_loai_40",
        help="Separate destination root for --reclassify-report.",
    )
    parser.add_argument(
        "--reclassify-output-report",
        type=Path,
        default=PROJECT_ROOT / "ocr_test_reclassified_40.json",
        help="New report path for --reclassify-report; the source report is preserved.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Explicitly keep classification output in report only (the default).",
    )
    parser.add_argument(
        "--apply-copies",
        action="store_true",
        help="Copy classified files to the configured output folder; source files remain unchanged.",
    )
    parser.add_argument(
        "--ground-truth",
        type=Path,
        help="Evaluate against a manually verified OCR-test ground-truth JSON.",
    )
    parser.add_argument(
        "--evaluate-report",
        type=Path,
        help="Evaluate an existing OCR report without rerunning OCR; use with --ground-truth.",
    )
    parser.add_argument(
        "--evaluation-output",
        type=Path,
        default=PROJECT_ROOT / "ocr_test_evaluation.json",
        help="Output JSON for --evaluate-report.",
    )
    parser.add_argument(
        "--write-ground-truth-template",
        type=Path,
        help="Write an empty reviewer annotation template after processing.",
    )
    parser.add_argument(
        "--template-from-report",
        type=Path,
        help=(
            "Generate a reviewer template from an existing OCR JSON report "
            "without rerunning OCR; requires --write-ground-truth-template."
        ),
    )
    parser.add_argument(
        "--template-from-input",
        action="store_true",
        help=(
            "Generate blank labels for the current input folder without OCR; "
            "requires --write-ground-truth-template."
        ),
    )
    args = parser.parse_args(argv)
    if args.dry_run and args.apply_copies:
        parser.error("--dry-run and --apply-copies cannot be used together.")
    if args.reclassify_report:
        if (
            args.evaluate_report
            or args.template_from_report
            or args.template_from_input
            or args.write_ground_truth_template
            or args.ground_truth
            or args.evaluation_output != PROJECT_ROOT / "ocr_test_evaluation.json"
        ):
            parser.error("--reclassify-report cannot be combined with evaluation or template options.")
        config = _load_local_config(args.config)
        output_dir = args.reclassify_output_dir
        if not output_dir.is_absolute():
            output_dir = args.config.resolve().parent / output_dir
        output_report = args.reclassify_output_report
        if not output_report.is_absolute():
            output_report = args.config.resolve().parent / output_report
        report = _reclassify_existing_report(
            args.reclassify_report.resolve(),
            output_report,
            output_dir,
            config,
            dry_run=not args.apply_copies,
        )
        summary = report["summary"]
        print(
            "Hoàn tất phân loại lại từ OCR có sẵn (không chạy OCR): "
            f"{summary['processed_files']} processed, "
            f"{summary['error_files']} errors, "
            f"{summary['copied_files']} copied, "
            f"{summary['auto_confirmed_classified_files']} auto-confirmed, "
            f"{summary['fallback_classified_files']} best-effort fallback."
        )
        print(f"Thư mục kết quả: {output_dir.resolve()}")
        print(f"JSON report: {output_report.resolve()}")
        return 0 if report["status"] == "completed" else 1
    if (
        (args.template_from_report or args.template_from_input)
        and args.ground_truth
    ):
        parser.error("Template creation cannot be combined with --ground-truth.")
    if (
        args.evaluation_output != PROJECT_ROOT / "ocr_test_evaluation.json"
        and not args.evaluate_report
    ):
        parser.error("--evaluation-output requires --evaluate-report.")
    if args.evaluate_report:
        if not args.ground_truth:
            parser.error("--evaluate-report requires --ground-truth")
        if (
            args.template_from_report
            or args.template_from_input
            or args.write_ground_truth_template
        ):
            parser.error("--evaluate-report cannot be combined with template options.")
        existing_report = json.loads(
            args.evaluate_report.read_text(encoding="utf-8-sig")
        )
        report_files = existing_report.get("files")
        if not isinstance(report_files, list):
            raise ValueError("OCR report must contain a 'files' list.")
        evaluation = _evaluate_ground_truth(report_files, args.ground_truth)
        args.evaluation_output.parent.mkdir(parents=True, exist_ok=True)
        _atomic_json(args.evaluation_output, evaluation)
        print(json.dumps(evaluation, ensure_ascii=False, indent=2))
        print(f"Evaluation JSON: {args.evaluation_output.resolve()}")
        return 0
    if args.template_from_report and args.template_from_input:
        parser.error("Choose either --template-from-report or --template-from-input.")
    if args.template_from_input:
        if not args.write_ground_truth_template:
            parser.error("--template-from-input requires --write-ground-truth-template")
        config = _load_local_config(args.config)
        output_dir = Path(config.get("output_dir", "ket_qua"))
        if not output_dir.is_absolute():
            output_dir = args.config.resolve().parent / output_dir
        input_dir = args.input_dir.resolve()
        sorted_root = input_dir / config.get("organization", {}).get(
            "sorted_folder_name", "Da_phan_loai"
        )
        template_files = [
            {
                "source_path": str(path),
                "relative_path": str(path.relative_to(input_dir)),
                "sha256": _file_sha256(path),
            }
            for path in _discover_inputs(input_dir, output_dir, sorted_root)
        ]
        _write_ground_truth_template(
            template_files, args.write_ground_truth_template
        )
        print(
            f"Ground-truth template ({len(template_files)} hồ sơ): "
            f"{args.write_ground_truth_template.resolve()}"
        )
        print(
            "Các trường trong fields để trống; chỉ nhập nhãn sau khi người "
            "kiểm tra đối chiếu văn bản gốc."
        )
        return 0
    if args.template_from_report:
        if not args.write_ground_truth_template:
            parser.error("--template-from-report requires --write-ground-truth-template")
        existing_report = json.loads(
            args.template_from_report.read_text(encoding="utf-8-sig")
        )
        report_files = existing_report.get("files")
        if not isinstance(report_files, list):
            raise ValueError("OCR report must contain a 'files' list.")
        _write_ground_truth_template(
            report_files, args.write_ground_truth_template
        )
        print(
            f"Ground-truth template: "
            f"{args.write_ground_truth_template.resolve()}"
        )
        print(
            "Các trường trong fields để trống; chỉ nhập nhãn sau khi người "
            "kiểm tra đối chiếu văn bản gốc."
        )
        return 0

    config = _load_local_config(args.config)
    run_config = copy.deepcopy(config)
    run_config["_apply_classification_copies"] = args.apply_copies
    input_dir = args.input_dir.resolve()
    report_path = args.report.resolve()
    output_dir = Path(config.get("output_dir", "ket_qua"))
    if not output_dir.is_absolute():
        output_dir = args.config.resolve().parent / output_dir
    if args.apply_copies:
        (output_dir / config.get("organization", {}).get(
            "sorted_folder_name", "ĐÃ PHÂN LOẠI"
        )).mkdir(parents=True, exist_ok=True)
    # Uploads are isolated in a fresh input directory. Include every user folder,
    # even one whose name matches the configured sorted-output folder.
    discovered_files = _discover_all_files(input_dir, output_dir, None)
    files = [
        path for path in discovered_files
        if path.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    unsupported_files = [
        {
            "relative_path": str(path.relative_to(input_dir)),
            "extension": path.suffix.lower() or "(không có phần mở rộng)",
            "reason": (
                "Tệp nén chưa được giải nén; hãy giải nén trước khi chọn thư mục."
                if path.suffix.lower() in {".zip", ".rar"}
                else "Định dạng này chưa được bộ đọc tài liệu hỗ trợ."
            ),
        }
        for path in discovered_files
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS
    ]
    cache_namespace = _ocr_cache_namespace(config)
    classification_signature = _classification_cache_signature(config)

    report = {
        "report_version": 5,
        "created_at": _now(),
        "finished_at": None,
        "status": "running",
        "progress": {
            "phase": "ocr",
            "completed": 0,
            "total": len(files),
            "discovered": len(discovered_files),
            "unsupported": len(unsupported_files),
        },
        "input_directory": str(input_dir),
        "report_path": str(report_path),
        "input_inventory": {
            "discovered_files": len(discovered_files),
            "supported_files": len(files),
            "unsupported_files": unsupported_files,
        },
        "ocr_cache": {
            "enabled": not args.reprocess_all,
            "version": OCR_CACHE_VERSION,
        },
        "configuration": _diagnostic_configuration(run_config),
        "summary": {"input_files": len(files)},
        "files": [],
    }
    _write_report(report, report_path)

    if not files:
        report["status"] = "completed"
        report["progress"]["phase"] = "completed"
        report["finished_at"] = _now()
        if args.write_ground_truth_template:
            _write_ground_truth_template([], args.write_ground_truth_template)
            report["ground_truth_template_path"] = str(
                args.write_ground_truth_template.resolve()
            )
        _write_report(report, report_path)
        print("Không tìm thấy file đầu vào.")
        print(f"JSON report: {report_path}")
        return 0

    def _should_checkpoint_report(idx: int, total: int) -> bool:
        return total <= 20 or idx == 1 or idx % 5 == 0 or idx == total

    try:
        for index, path in enumerate(files, start=1):
            relative_path = str(path.relative_to(input_dir))
            source_hash = _file_sha256(path)
            cache_path = _ocr_cache_path(cache_namespace, source_hash, path)
            entry = None
            if not args.reprocess_all:
                entry = _load_cached_ocr_entry(
                    cache_path,
                    source_hash,
                    path,
                    relative_path,
                    args.apply_copies,
                    classification_signature,
                )
            if entry is None:
                layout_report = _layout_first_page_ocr(path, run_config)
                status = layout_report.get("status")
                if status in {"COMPLETED", "SKIPPED"}:
                    layout_report["metadata_ocr_version"] = (
                        METADATA_OCR_VERSION
                    )
                entry_status = (
                    "processed"
                    if status == "COMPLETED"
                    else "skipped"
                    if status == "SKIPPED"
                    else "error"
                )
                blocks = layout_report.get("blocks", [])
                entry = {
                    "status": entry_status,
                    "ocr_status": entry_status,
                    "source_path": str(path),
                    "relative_path": relative_path,
                    "sha256": source_hash,
                    "recognized_text": "\n".join(
                        block.get("recognized_text", "") for block in blocks
                    ),
                    "diagnostics": {"layout_ocr": layout_report},
                }
                if _file_sha256(path) != source_hash:
                    entry_status = "error"
                    entry["status"] = entry_status
                    entry["ocr_status"] = entry_status
                    entry["ocr_error"] = {
                        "type": "SOURCE_CHANGED_DURING_OCR",
                        "message": (
                            "Tệp nguồn đã thay đổi trong lúc OCR; "
                            "hãy chạy lại để xử lý phiên bản mới."
                        ),
                    }
                elif entry_status == "error":
                    entry["ocr_error"] = {
                        "type": layout_report.get("error_type", status),
                        "message": (
                            layout_report.get("error")
                            or layout_report.get("reason")
                            or "Layout/OCR did not complete."
                        ),
                    }
                else:
                    _save_cached_ocr_entry(cache_path, entry)
                entry["ocr_cache_hit"] = False
                entry["classification_cache_hit"] = False

            entry_status = entry["ocr_status"]
            layout_report = entry["diagnostics"]["layout_ocr"]
            blocks = layout_report.get("blocks", [])

            report["files"].append(entry)
            report["progress"]["completed"] = index
            if _should_checkpoint_report(index, len(files)):
                _write_report(report, report_path)
            print(
                f"[OCR {index}/{len(files)}] {path.name} | {entry_status} "
                f"| {len(blocks)} block(s)"
                f"| pages={layout_report.get('pages_processed', [1])}"
                f"{' | cache hit' if entry.get('ocr_cache_hit') else ''}"
            )

        orgs_for_refresh = run_config.get("organizations", [])
        for entry in report["files"]:
            if entry.get("ocr_cache_hit") and not entry.get("classification_cache_hit"):
                layout_report = entry["diagnostics"]["layout_ocr"]
                blocks = layout_report.get("blocks") or []
                for block in blocks:
                    label = str(block.get("label") or "")
                    cands = block.get("ocr_candidates") or []
                    for cand in cands:
                        if isinstance(cand, dict):
                            cand["catalog_matches"] = _catalog_matches(
                                str(cand.get("recognized_text") or ""),
                                orgs_for_refresh,
                                label,
                            )
                    if "catalog_matches" in block or not cands:
                        block["catalog_matches"] = _catalog_matches(
                            str(block.get("recognized_text") or ""),
                            orgs_for_refresh,
                            label,
                        )
                    if cands:
                        block["catalog_match_comparison"] = _compare_catalog_matches([
                            {**cand, "block_order": block.get("order")}
                            for cand in cands
                            if isinstance(cand, dict)
                        ])
                layout_report["field_candidates"] = _extract_document_fields(
                    blocks, Path(entry["source_path"])
                )

        batch_issuer_hints = _batch_issuer_hints(
            report["files"],
            run_config.get("organizations", []),
        )
        report["progress"] = {
            "phase": "classification",
            "completed": 0,
            "total": len(files),
            "discovered": len(discovered_files),
            "unsupported": len(unsupported_files),
        }
        _write_report(report, report_path)
        for index, entry in enumerate(report["files"], start=1):
            path = Path(entry["source_path"])
            layout_report = entry["diagnostics"]["layout_ocr"]
            if entry.get("classification_cache_hit"):
                report["progress"]["completed"] = index
                if _should_checkpoint_report(index, len(files)):
                    _write_report(report, report_path)
                print(
                    f"[CLASSIFY {index}/{len(files)}] {path.name} | "
                    "reused saved result"
                )
                continue
            if entry.get("ocr_status") == "error":
                report["progress"]["completed"] = index
                if _should_checkpoint_report(index, len(files)):
                    _write_report(report, report_path)
                _print_ocr_diagnostic(path, layout_report)
                print(
                    f"[CLASSIFY {index}/{len(files)}] {path.name} | "
                    "skipped | OCR error"
                )
                continue
            preview = _temporary_classification_preview(
                path,
                layout_report.get("field_candidates") or {},
                layout_report.get("blocks") or [],
                run_config,
                batch_issuer_hints,
            )
            layout_report["temporary_classification"] = preview
            if not args.apply_copies:
                file_operation = {
                    "status": "dry_run",
                    "reason": "classification_copy_disabled_by_default",
                }
            else:
                try:
                    file_operation = _copy_classified_file(path, preview)
                except OSError as exc:
                    file_operation = {
                        "status": "failed",
                        "error": f"{type(exc).__name__}: {exc}",
                    }
            preview["file_operation_result"] = file_operation
            preview["file_operation_applied"] = file_operation.get("status") in {
                "copied",
                "already_copied",
                "copied_for_review",
                "already_copied_for_review",
            }
            entry["file_operation"] = file_operation
            entry["status"] = (
                "error"
                if file_operation.get("status") == "failed"
                else "processed"
            )
            if entry["status"] == "error":
                entry["error"] = {
                    "type": "FILE_COPY_FAILED",
                    "message": file_operation.get("error") or "File copy failed.",
                }
            _save_cached_ocr_entry(
                _ocr_cache_path(cache_namespace, entry["sha256"], path),
                entry,
                args.apply_copies,
                classification_signature,
            )
            report["progress"]["completed"] = index
            if _should_checkpoint_report(index, len(files)):
                _write_report(report, report_path)
            _print_ocr_diagnostic(path, layout_report)
            print(
                f"[CLASSIFY {index}/{len(files)}] {path.name} | "
                f"{entry['status']} | {file_operation.get('status')}"
            )
    except KeyboardInterrupt:
        report["status"] = "interrupted"
        report["progress"]["phase"] = "interrupted"
        report["finished_at"] = _now()
        _write_report(report, report_path)
        print("Đã dừng; báo cáo OCR từng khối đã được lưu.")
        print(f"JSON report: {report_path}")
        return 130

    report["status"] = (
        "completed_with_errors"
        if report["summary"]["error_files"]
        else "completed"
    )
    report["progress"] = {
        "phase": "completed",
        "completed": len(files),
        "total": len(files),
        "discovered": len(discovered_files),
        "unsupported": len(unsupported_files),
    }
    if args.ground_truth:
        report["ground_truth_evaluation"] = _evaluate_ground_truth(
            report["files"], args.ground_truth
        )
    if args.write_ground_truth_template:
        _write_ground_truth_template(report["files"], args.write_ground_truth_template)
        report["ground_truth_template_path"] = str(
            args.write_ground_truth_template.resolve()
        )
    report["finished_at"] = _now()
    _write_report(report, report_path)

    summary = report["summary"]
    print(
        "Hoàn tất OCR/phân loại: "
        f"{summary['processed_files']} processed, "
        f"{summary['skipped_files']} skipped, "
        f"{summary['error_files']} errors, "
        f"{summary['copied_files']} copied, "
        f"{summary['pending_confirmation_files']} cần xác nhận."
    )
    if args.ground_truth:
        print(
            "Đã đối chiếu các trường với nhãn do người kiểm tra xác nhận: "
            f"{report['ground_truth_evaluation']['verified_documents']} hồ sơ."
        )
    if args.write_ground_truth_template:
        print(
            "Ground-truth template: "
            f"{args.write_ground_truth_template.resolve()}"
        )
    print(f"JSON report: {report_path}")
    return 0 if report["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
