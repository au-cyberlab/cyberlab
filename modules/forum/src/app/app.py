"""CyberLab Forum - a minimal pin-board style forum.

Threads are "notes" pinned to a cork board; anyone can pin a new note or reply
to an existing one by giving a username and some content. There is no
authentication by design.

JSON API
--------
GET  /api/posts                 List all threads (newest activity first)
GET  /api/posts/<id>            Read one thread and its replies
POST /api/posts                 Create a thread   {"username", "content"}
POST /api/posts/<id>/replies    Reply to a thread {"username", "content"}
GET  /health                    Liveness check
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Flask, Response, g, jsonify, render_template, request

MAX_USERNAME_LEN = 50
MAX_CONTENT_LEN = 5000

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id   INTEGER REFERENCES posts(id) ON DELETE CASCADE,
    username    TEXT    NOT NULL,
    content     TEXT    NOT NULL,
    created_at  TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_posts_parent ON posts(parent_id);
"""


class ValidationError(Exception):
    """Raised when a request body is missing or has invalid fields."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_app(db_path: str | None = None) -> Flask:
    """Application factory."""
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.environ.get(
        "FORUM_DB_PATH", str(Path(__file__).resolve().parent.parent / "forum.db")
    )
    app.json.sort_keys = False  # type: ignore[attr-defined]

    Path(app.config["DB_PATH"]).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(app.config["DB_PATH"]) as conn:
        conn.executescript(SCHEMA)

    # ── database helpers ────────────────────────────────────────────────
    def get_db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DB_PATH"])
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        return g.db

    @app.teardown_appcontext
    def close_db(_exc: BaseException | None) -> None:
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "parent_id": row["parent_id"],
            "username": row["username"],
            "content": row["content"],
            "created_at": row["created_at"],
        }

    def validate_body() -> tuple[str, str]:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            data = request.form.to_dict() if request.form else None
        if not isinstance(data, dict):
            raise ValidationError("Request body must be JSON with 'username' and 'content'.")

        username = data.get("username")
        content = data.get("content")
        if not isinstance(username, str) or not username.strip():
            raise ValidationError("'username' is required.")
        if not isinstance(content, str) or not content.strip():
            raise ValidationError("'content' is required.")

        username, content = username.strip(), content.strip()
        if len(username) > MAX_USERNAME_LEN:
            raise ValidationError(f"'username' must be at most {MAX_USERNAME_LEN} characters.")
        if len(content) > MAX_CONTENT_LEN:
            raise ValidationError(f"'content' must be at most {MAX_CONTENT_LEN} characters.")
        return username, content

    def get_thread(post_id: int) -> dict[str, Any] | None:
        db = get_db()
        row = db.execute(
            "SELECT * FROM posts WHERE id = ? AND parent_id IS NULL", (post_id,)
        ).fetchone()
        if row is None:
            return None
        replies = db.execute(
            "SELECT * FROM posts WHERE parent_id = ? ORDER BY id", (post_id,)
        ).fetchall()
        thread = row_to_dict(row)
        thread["reply_count"] = len(replies)
        thread["replies"] = [row_to_dict(r) for r in replies]
        return thread

    def error(message: str, status: int) -> tuple[Response, int]:
        return jsonify({"error": message}), status

    @app.errorhandler(ValidationError)
    def handle_validation(exc: ValidationError) -> tuple[Response, int]:
        return error(str(exc), 400)

    @app.errorhandler(404)
    def handle_404(_exc: Exception) -> tuple[Response, int] | tuple[str, int]:
        if request.path.startswith("/api/"):
            return error("Not found.", 404)
        return "Not found", 404

    @app.errorhandler(405)
    def handle_405(_exc: Exception) -> tuple[Response, int]:
        return error("Method not allowed.", 405)

    # ── routes ──────────────────────────────────────────────────────────
    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/health")
    def health() -> Response:
        return jsonify({"status": "ok"})

    @app.get("/api/posts")
    def list_posts() -> Response:
        rows = get_db().execute(
            """
            SELECT p.*,
                   COUNT(r.id)                          AS reply_count,
                   COALESCE(MAX(r.created_at), p.created_at) AS last_activity
            FROM posts p
            LEFT JOIN posts r ON r.parent_id = p.id
            WHERE p.parent_id IS NULL
            GROUP BY p.id
            ORDER BY last_activity DESC, p.id DESC
            """
        ).fetchall()
        posts = []
        for row in rows:
            post = row_to_dict(row)
            post["reply_count"] = row["reply_count"]
            post["last_activity"] = row["last_activity"]
            posts.append(post)
        return jsonify({"posts": posts, "count": len(posts)})

    @app.get("/api/posts/<int:post_id>")
    def read_post(post_id: int) -> Response | tuple[Response, int]:
        thread = get_thread(post_id)
        if thread is None:
            return error(f"Post {post_id} not found.", 404)
        return jsonify(thread)

    @app.post("/api/posts")
    def create_post() -> tuple[Response, int]:
        username, content = validate_body()
        db = get_db()
        cur = db.execute(
            "INSERT INTO posts (parent_id, username, content, created_at) "
            "VALUES (NULL, ?, ?, ?)",
            (username, content, _now()),
        )
        db.commit()
        return jsonify(get_thread(cur.lastrowid)), 201

    @app.post("/api/posts/<int:post_id>/replies")
    def reply_to_post(post_id: int) -> tuple[Response, int]:
        username, content = validate_body()
        db = get_db()
        target = db.execute(
            "SELECT id, parent_id FROM posts WHERE id = ?", (post_id,)
        ).fetchone()
        if target is None:
            return error(f"Post {post_id} not found.", 404)
        # Replying to a reply attaches to the same thread (threads are one level deep).
        thread_id = target["parent_id"] or target["id"]
        cur = db.execute(
            "INSERT INTO posts (parent_id, username, content, created_at) "
            "VALUES (?, ?, ?, ?)",
            (thread_id, username, content, _now()),
        )
        db.commit()
        reply = db.execute("SELECT * FROM posts WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(row_to_dict(reply)), 201

    return app


if __name__ == "__main__":
    create_app().run(
        host=os.environ.get("FORUM_HOST", "0.0.0.0"),
        port=int(os.environ.get("FORUM_PORT", "8080")),
        debug=os.environ.get("FORUM_DEBUG") == "1",
    )
