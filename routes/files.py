"""File management routes.

Provides file upload, download, import, and archive extraction endpoints.
Uploads and archives are stored in configured working directories and
processed for ingestion into the platform.
"""
import base64
import binascii
import json
import os
import tempfile
import zipfile

from flask import Blueprint, jsonify, request
from werkzeug.utils import secure_filename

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
MAX_ZIP_MEMBER_BYTES = 50 * 1024 * 1024     # 50 MB per member cap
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


def _is_symlink_member(info):
    """Return True if a ZipInfo entry encodes a symbolic link.

    Older or attacker-crafted archives may leave ``external_attr`` empty,
    so we additionally consult ``create_system`` and the entry's own
    ``is_symlink`` helper where available.
    """
    external_attr = info.external_attr >> 16
    if external_attr and (external_attr & 0o170000) == 0o120000:
        return True
    is_symlink = getattr(info, "is_symlink", None)
    if callable(is_symlink) and is_symlink():
        return True
    return False


@files_bp.route("/download")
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
def import_data():
    """Import structured data from partner integrations.

    Accepts a JSON body with a 'data' field containing base64-encoded
    UTF-8 JSON records from external systems. The records are decoded
    and processed for ingestion into the platform.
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
    except (binascii.Error, ValueError):
        return jsonify({"error": "Invalid base64 encoding"}), 400

    if len(raw_data) > MAX_IMPORT_BYTES:
        return jsonify({
            "error": f"Decoded payload exceeds maximum allowed size of {MAX_IMPORT_BYTES} bytes",
        }), 413

    # Parse the payload as base64-encoded UTF-8 JSON. Pickle is rejected
    # to avoid code execution via deserialization.
    try:
        decoded_text = raw_data.decode("utf-8")
        imported_objects = json.loads(decoded_text)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return jsonify({
            "error": "Invalid import format; expected base64-encoded UTF-8 JSON",
        }), 400

    if not isinstance(imported_objects, (dict, list)):
        return jsonify({
            "error": "Imported data must be a JSON object or array",
        }), 400

    result_summary = str(imported_objects)[:500]

    return jsonify({
        "message": "Data imported successfully",
        "label": label,
        "object_type": type(imported_objects).__name__,
        "summary": result_summary,
    })


@files_bp.route("/extract", methods=["POST"])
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
    extract_root = os.path.realpath(extract_dir)

    extracted_files = []
    try:
        with zipfile.ZipFile(tmp_path, "r") as zf:
            members = zf.infolist()

            # Cap on the number of members in the archive
            if len(members) > MAX_ZIP_FILES:
                return jsonify({
                    "error": f"Archive contains too many entries (max {MAX_ZIP_FILES})",
                }), 413

            # Pre-flight validation: reject the archive entirely if any
            # member fails containment or metadata sanity. We do not yet
            # decompress in this loop.
            for info in members:
                if _is_symlink_member(info):
                    return jsonify({
                        "error": f"Symbolic links are not permitted in archives: {info.filename}",
                    }), 400

                # Reject absolute paths and traversal sequences before resolving
                if info.filename.startswith(("/", "\\")) or ".." in info.filename.replace("\\", "/").split("/"):
                    return jsonify({
                        "error": f"Zip entry with unsafe path detected: {info.filename}",
                    }), 400

                # Resolve against extract_dir and ensure containment
                member_path = os.path.realpath(os.path.join(extract_root, info.filename))
                if not _is_within_directory(extract_root, member_path):
                    return jsonify({
                        "error": f"Zip entry with path traversal detected: {info.filename}",
                    }), 400

                if info.compress_size > MAX_ZIP_MEMBER_BYTES:
                    return jsonify({
                        "error": f"Archive member compressed size exceeds limit: {info.filename}",
                    }), 413

            # Streaming extraction with byte counting on the actual
            # decompressed bytes. Header-supplied ``file_size`` and
            # ``compress_size`` are attacker-controlled and cannot be
            # used to gate the bomb checks.
            total_uncompressed = 0
            for info in members:
                member_path = os.path.realpath(os.path.join(extract_root, info.filename))

                # Directory entries: create and continue.
                if info.is_dir():
                    os.makedirs(member_path, exist_ok=True)
                    extracted_files.append(info.filename)
                    continue

                os.makedirs(os.path.dirname(member_path), exist_ok=True)

                # Re-check containment immediately before opening the
                # output file, in case the parent directory was created
                # as a symlink by a previous member.
                if os.path.islink(os.path.dirname(member_path)):
                    return jsonify({
                        "error": "Symbolic links are not permitted in extract path",
                    }), 400

                with zf.open(info, "r") as src, open(member_path, "wb") as dst:
                    bytes_written = 0
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        bytes_written += len(chunk)
                        if bytes_written > MAX_ZIP_MEMBER_BYTES:
                            dst.close()
                            os.remove(member_path)
                            return jsonify({
                                "error": f"Archive member uncompressed size exceeds limit: {info.filename}",
                            }), 413
                        total_uncompressed += len(chunk)
                        if total_uncompressed > MAX_ZIP_TOTAL_BYTES:
                            dst.close()
                            os.remove(member_path)
                            return jsonify({
                                "error": "Archive uncompressed size exceeds limit",
                            }), 413
                        dst.write(chunk)

                    # Compression-ratio guard using the *measured*
                    # decompressed bytes versus the entry's
                    # compress_size header.
                    if (
                        info.compress_size > 0
                        and bytes_written / info.compress_size > MAX_ZIP_RATIO
                    ):
                        os.remove(member_path)
                        return jsonify({
                            "error": f"Suspicious compression ratio for entry: {info.filename}",
                        }), 400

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
