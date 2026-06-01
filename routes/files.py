"""File management routes.

Provides file upload, download, import, and archive extraction endpoints.
Uploads and archives are stored in configured working directories and
processed for ingestion into the platform.
"""
import base64
import json
import os
import tempfile
import zipfile

from flask import Blueprint, jsonify, request
from werkzeug.utils import secure_filename

from models.auth import require_auth

files_bp = Blueprint("files", __name__)

UPLOAD_DIR = os.path.join(tempfile.gettempdir(), "mdash_uploads")
EXPORT_DIR = os.path.join(tempfile.gettempdir(), "mdash_exports")


def _ensure_storage_dirs():
    """Create the upload and export working directories on first use.

    Performed lazily so module import succeeds on hosts with a
    read-only application root.
    """
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    os.makedirs(EXPORT_DIR, exist_ok=True)

# Resource limits to prevent abuse
MAX_IMPORT_BYTES = 5 * 1024 * 1024          # 5 MB cap on imported payloads
MAX_UPLOAD_BYTES = 25 * 1024 * 1024         # 25 MB cap on uploaded files
MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024     # 100 MB total uncompressed
MAX_ZIP_FILES = 1000                        # cap number of zip members
MAX_ZIP_RATIO = 100                         # compression ratio guard
ALLOWED_UPLOAD_EXTENSIONS = {
    ".csv", ".json", ".txt", ".pdf", ".png", ".jpg", ".jpeg",
    ".gif", ".zip", ".xml", ".log",
}


def _is_within_directory(directory, target):
    """Return True if target resolves inside directory."""
    abs_dir = os.path.realpath(directory)
    abs_target = os.path.realpath(target)
    # Append the path separator so /var/foo doesn't accidentally match /var/foobar
    return abs_target == abs_dir or abs_target.startswith(abs_dir + os.sep)


@files_bp.route("/download")
@require_auth
def download_file():
    """Download a file from the exports directory by name.

    Accepts a 'name' query parameter specifying the file to retrieve.
    Files are served from the configured export directory.
    """
    filename = request.args.get("name")
    if not filename:
        return jsonify({"error": "File 'name' parameter required"}), 400

    filename = secure_filename(filename)
    if not filename:
        return jsonify({"error": "Invalid filename"}), 400

    _ensure_storage_dirs()
    file_path = os.path.realpath(os.path.join(EXPORT_DIR, filename))
    if not _is_within_directory(EXPORT_DIR, file_path):
        return jsonify({"error": "Access denied"}), 403

    if not os.path.exists(file_path):
        return jsonify({"error": "File not found"}), 404

    try:
        with open(file_path, "r") as f:
            content = f.read()
        return jsonify({"filename": filename, "content": content})
    except Exception as e:
        return jsonify({"error": f"Failed to read file: {str(e)}"}), 500


@files_bp.route("/upload", methods=["POST"])
@require_auth
def upload_file():
    """Upload a file to the uploads directory.

    Accepts a multipart file upload. The file is saved with its original
    filename to the upload directory.
    """
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    if file.filename == "":
        return jsonify({"error": "Empty filename"}), 400

    filename = secure_filename(file.filename)
    if not filename:
        return jsonify({"error": "Invalid filename"}), 400

    # Validate file extension against allowlist
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        return jsonify({
            "error": f"File type '{ext}' not allowed",
            "allowed_extensions": sorted(ALLOWED_UPLOAD_EXTENSIONS),
        }), 400

    # Enforce maximum upload size by reading the stream length
    file.stream.seek(0, os.SEEK_END)
    upload_size = file.stream.tell()
    file.stream.seek(0)
    if upload_size > MAX_UPLOAD_BYTES:
        return jsonify({
            "error": f"File exceeds maximum allowed size of {MAX_UPLOAD_BYTES} bytes",
        }), 413

    save_path = os.path.realpath(os.path.join(UPLOAD_DIR, filename))
    if not _is_within_directory(UPLOAD_DIR, save_path):
        return jsonify({"error": "Invalid upload path"}), 400

    _ensure_storage_dirs()
    file.save(save_path)

    return jsonify({
        "message": "File uploaded successfully",
        "filename": filename,
        "path": save_path,
        "size": os.path.getsize(save_path),
    }), 201


@files_bp.route("/import", methods=["POST"])
@require_auth
def import_data():
    """Import structured data from partner integrations.

    Accepts a JSON body with a 'data' field containing base64-encoded
    records from external systems. The records are decoded and
    processed for ingestion into the platform.
    """
    data = request.get_json()
    if not data or "data" not in data:
        return jsonify({"error": "'data' field required (base64-encoded)"}), 400

    encoded_data = data["data"]
    label = data.get("label", "unnamed_import")

    # Enforce size cap on the incoming payload to prevent excessive
    # memory allocation during decode/deserialization.
    if not isinstance(encoded_data, str) or len(encoded_data) > MAX_IMPORT_BYTES:
        return jsonify({
            "error": f"Payload exceeds maximum allowed size of {MAX_IMPORT_BYTES} bytes",
        }), 413

    try:
        raw_data = base64.b64decode(encoded_data, validate=True)
    except Exception:
        return jsonify({"error": "Invalid base64 encoding"}), 400

    if len(raw_data) > MAX_IMPORT_BYTES:
        return jsonify({
            "error": f"Decoded payload exceeds maximum allowed size of {MAX_IMPORT_BYTES} bytes",
        }), 413

    try:
        imported_objects = json.loads(raw_data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return jsonify({"error": "Decoded payload must be JSON"}), 400

    result_summary = str(imported_objects)[:500]

    return jsonify({
        "message": "Data imported successfully",
        "label": label,
        "object_type": type(imported_objects).__name__,
        "summary": result_summary,
    })


@files_bp.route("/extract", methods=["POST"])
@require_auth
def extract_archive():
    """Process a batch upload of product images or documents.

    Accepts a ZIP archive containing files to be added to the
    content library. Files are extracted and cataloged.
    """
    if "archive" not in request.files:
        return jsonify({"error": "No archive file provided"}), 400

    archive = request.files["archive"]
    if archive.filename == "":
        return jsonify({"error": "Empty filename"}), 400

    safe_name = secure_filename(archive.filename)
    if not safe_name:
        return jsonify({"error": "Invalid filename"}), 400

    _ensure_storage_dirs()

    # Save uploaded archive to temp location
    tmp_path = os.path.join(tempfile.gettempdir(), safe_name)
    archive.save(tmp_path)

    extract_dir = os.path.join(EXPORT_DIR, "extracted_" + os.path.splitext(safe_name)[0])
    os.makedirs(extract_dir, exist_ok=True)

    try:
        with zipfile.ZipFile(tmp_path, "r") as zf:
            members = zf.infolist()

            # Cap on the number of members in the archive
            if len(members) > MAX_ZIP_FILES:
                return jsonify({
                    "error": f"Archive contains too many entries (max {MAX_ZIP_FILES})",
                }), 413

            total_uncompressed = 0
            for info in members:
                if info.is_dir():
                    continue

                # Reject symlinks and non-regular file types
                external_attr = info.external_attr >> 16
                file_type = external_attr & 0o170000
                if file_type and file_type != 0o100000:
                    return jsonify({
                        "error": f"Only regular files are permitted in archives: {info.filename}",
                    }), 400

                # Reject absolute paths and traversal sequences before resolving
                if info.filename.startswith(("/", "\\")) or ".." in info.filename.replace("\\", "/").split("/"):
                    return jsonify({
                        "error": f"Zip entry with unsafe path detected: {info.filename}",
                    }), 400

                # Resolve against extract_dir and ensure containment
                member_path = os.path.realpath(os.path.join(extract_dir, info.filename))
                if not _is_within_directory(extract_dir, member_path):
                    return jsonify({
                        "error": f"Zip entry with path traversal detected: {info.filename}",
                    }), 400
                ext = os.path.splitext(info.filename)[1].lower()
                if ext not in ALLOWED_UPLOAD_EXTENSIONS - {".zip"}:
                    return jsonify({
                        "error": f"Archive entry type '{ext}' not allowed: {info.filename}",
                    }), 400

                # Compression bomb guard
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_ZIP_TOTAL_BYTES:
                    return jsonify({
                        "error": "Archive uncompressed size exceeds limit",
                    }), 413
                if info.compress_size > 0 and info.file_size / info.compress_size > MAX_ZIP_RATIO:
                    return jsonify({
                        "error": f"Suspicious compression ratio for entry: {info.filename}",
                    }), 400

            extracted_files = []
            for info in members:
                if info.is_dir():
                    continue
                member_path = os.path.realpath(os.path.join(extract_dir, info.filename))
                os.makedirs(os.path.dirname(member_path), exist_ok=True)
                bytes_written = 0
                with zf.open(info, "r") as source, open(member_path, "wb") as target:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        bytes_written += len(chunk)
                        if bytes_written > MAX_UPLOAD_BYTES:
                            return jsonify({"error": f"Archive entry too large: {info.filename}"}), 413
                        target.write(chunk)
                extracted_files.append(info.filename)
    except zipfile.BadZipFile:
        return jsonify({"error": "Invalid ZIP file"}), 400
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    return jsonify({
        "message": "Archive extracted",
        "extract_dir": extract_dir,
        "files": extracted_files,
        "count": len(extracted_files),
    })
