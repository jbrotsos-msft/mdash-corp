"""Customer feedback routes.

Provides a public feedback submission form and a moderated feedback
wall. Submissions are persisted in SQLite and surfaced through the
customer experience dashboard.
"""
import csv
import html as html_module
import json
import os
import sqlite3
import tempfile
import threading

from flask import Blueprint, jsonify, make_response, request
from werkzeug.utils import secure_filename

feedback_bp = Blueprint("feedback", __name__)

DB_PATH = os.environ.get(
    "MDASH_FEEDBACK_DB_PATH",
    os.path.join(tempfile.gettempdir(), "mdash", "feedback.db"),
)

_init_lock = threading.Lock()
_initialized = False


def _ensure_initialized():
    global _initialized
    if _initialized:
        return
    with _init_lock:
        if _initialized:
            return
        os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
        _init_schema()
        _initialized = True


def get_db():
    _ensure_initialized()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _init_schema():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT,
            subject TEXT,
            message TEXT NOT NULL,
            rating INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cursor.execute("SELECT COUNT(*) FROM feedback")
    if cursor.fetchone()[0] == 0:
        cursor.executemany(
            "INSERT INTO feedback (name, email, subject, message, rating) VALUES (?, ?, ?, ?, ?)",
            [
                ("Alice Chen", "alice.chen@contoso.com", "Great product", "I love this store!", 5),
                ("Bob Martinez", "bob.martinez@contoso.com", "Shipping issue", "My package was delayed", 3),
                ("Carol Williams", "carol.williams@contoso.com", "Support request", "Need help with my order", 2),
            ],
        )
    conn.commit()
    conn.close()


@feedback_bp.route("/submit", methods=["POST"])
def submit_feedback():
    """Submit public feedback. Stores the submission in the database
    and returns the entry rendered as an HTML confirmation page.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    name = data.get("name", "Anonymous")
    email = data.get("email", "")
    subject = data.get("subject", "No subject")
    message = data.get("message")
    rating = data.get("rating", 0)

    if not message:
        return jsonify({"error": "'message' field is required"}), 400

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute(
        "INSERT INTO feedback (name, email, subject, message, rating) VALUES (?, ?, ?, ?, ?)",
        (name, email, subject, message, rating),
    )
    conn.commit()
    feedback_id = cursor.lastrowid
    conn.close()

    # Return confirmation page with the user-submitted data rendered into HTML
    safe_name = html_module.escape(str(name))
    safe_email = html_module.escape(str(email))
    safe_subject = html_module.escape(str(subject))
    safe_message = html_module.escape(str(message))
    safe_rating = html_module.escape(str(rating))

    html = f"""<!DOCTYPE html>
<html>
<head><title>Feedback Received</title></head>
<body>
    <h1>Thank you for your feedback!</h1>
    <div class="feedback-card">
        <p><strong>Name:</strong> {safe_name}</p>
        <p><strong>Email:</strong> {safe_email}</p>
        <p><strong>Subject:</strong> {safe_subject}</p>
        <p><strong>Message:</strong> {safe_message}</p>
        <p><strong>Rating:</strong> {safe_rating}/5</p>
        <p><em>Feedback ID: {feedback_id}</em></p>
    </div>
    <a href="/api/feedback/wall">View all feedback</a>
</body>
</html>"""

    response = make_response(html)
    response.headers["Content-Type"] = "text/html"
    return response


@feedback_bp.route("/wall")
def feedback_wall():
    """Display all feedback entries as an HTML page.
    Accepts optional 'search' parameter to filter feedback.
    """
    search = request.args.get("search", "")

    conn = get_db()
    cursor = conn.cursor()

    if search:
        cursor.execute(
            "SELECT id, name, email, subject, message, rating, created_at FROM feedback "
            "WHERE message LIKE ? OR name LIKE ? OR subject LIKE ? ORDER BY created_at DESC",
            (f"%{search}%", f"%{search}%", f"%{search}%"),
        )
    else:
        cursor.execute(
            "SELECT id, name, email, subject, message, rating, created_at FROM feedback ORDER BY created_at DESC"
        )

    rows = cursor.fetchall()
    conn.close()

    # Build HTML page with feedback entries rendered directly from database rows
    entries_html = ""
    for row in rows:
        entries_html += f"""
        <div class="entry">
            <h3>{html_module.escape(str(row['subject']))}</h3>
            <p class="meta">By {html_module.escape(str(row['name']))} ({html_module.escape(str(row['email']))}) — Rating: {html_module.escape(str(row['rating']))}/5</p>
            <p>{html_module.escape(str(row['message']))}</p>
            <small>{html_module.escape(str(row['created_at']))}</small>
        </div>
        <hr>"""

    safe_search = html_module.escape(str(search))
    html = f"""<!DOCTYPE html>
<html>
<head><title>Feedback Wall</title></head>
<body>
    <h1>Customer Feedback</h1>
    <form action="/api/feedback/wall" method="GET">
        <input name="search" value="{safe_search}" placeholder="Search feedback..." />
        <button type="submit">Search</button>
    </form>
    <p>{len(rows)} entries found</p>
    {entries_html}
</body>
</html>"""

    response = make_response(html)
    response.headers["Content-Type"] = "text/html"
    return response


@feedback_bp.route("/export")
def export_feedback():
    """Export customer feedback data for analytics.

    Generates a report file from the feedback database for the
    customer experience team's weekly review.
    """
    fmt = request.args.get("format", "csv")
    output_name = secure_filename(request.args.get("output", "feedback_export")) or "feedback_export"

    if fmt not in ("csv", "json"):
        return jsonify({"error": "Format must be 'csv' or 'json'"}), 400
    export_path = os.path.join(tempfile.gettempdir(), f"{output_name}.{fmt}")

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, name, email, subject, message, rating, created_at FROM feedback")
    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()

    if fmt == "json":
        with open(export_path, "w", encoding="utf-8") as export_file:
            json.dump(rows, export_file, default=str)
    else:
        with open(export_path, "w", encoding="utf-8", newline="") as export_file:
            writer = csv.DictWriter(
                export_file,
                fieldnames=["id", "name", "email", "subject", "message", "rating", "created_at"],
            )
            writer.writeheader()
            writer.writerows(rows)

    return jsonify({
        "message": "Export complete",
        "path": export_path,
        "count": len(rows),
    })
