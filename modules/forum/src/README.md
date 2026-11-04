# CyberLab Forum

A minimal forum styled as a cork **notice board**. Each thread is a note pinned to
the board; click a note to read it and its replies, or pin a new one. Posting only
needs a username and a message — there is **no authentication** by design.

Built with Flask + SQLite, served by gunicorn on port **8080**.

## Layout

```
src/
├── app/
│   ├── app.py            Flask app + JSON API (create_app factory)
│   ├── wsgi.py           gunicorn entry point
│   ├── templates/index.html
│   └── static/           forum.css, forum.js (pin board GUI)
├── tests/test_api.py
├── requirements.txt
├── Dockerfile
└── docker-compose.yml
```

## Running

```bash
# Docker (data persisted in the forum_data volume)
docker compose up -d --build        # → http://forum_server.forum.lab:8080

# Locally
pip install -r requirements.txt
python app/app.py                   # FORUM_PORT / FORUM_HOST / FORUM_DEBUG=1 optional

# Tests
pip install pytest && python -m pytest tests
```

| Env var         | Default                              | Purpose            |
|-----------------|--------------------------------------|--------------------|
| `FORUM_DB_PATH` | `src/forum.db` (`/data/forum.db` in Docker) | SQLite file |
| `FORUM_HOST`    | `0.0.0.0`                            | `python app/app.py` only |
| `FORUM_PORT`    | `8080`                               | `python app/app.py` only |

## API

All bodies are JSON (`application/x-www-form-urlencoded` is also accepted).
`username` is 1–50 chars, `content` is 1–5000 chars; both are trimmed.
Errors return `{"error": "..."}` with status 400 or 404.

| Method | Path                         | Body                    | Returns |
|--------|------------------------------|-------------------------|---------|
| GET    | `/api/posts`                 | –                       | `{"posts": [...], "count": n}` — threads only, most recent activity first, each with `reply_count` and `last_activity` |
| GET    | `/api/posts/<id>`            | –                       | The thread plus a `replies` list (oldest first) |
| POST   | `/api/posts`                 | `{"username", "content"}` | 201 + the new thread |
| POST   | `/api/posts/<id>/replies`    | `{"username", "content"}` | 201 + the new reply |
| GET    | `/health`                    | –                       | `{"status": "ok"}` |

Threads are one level deep: replying to a reply's ID attaches the reply to the
same thread.

```bash
curl -X POST http://forum_server.forum.lab:8080/api/posts \
     -H 'Content-Type: application/json' \
     -d '{"username": "alice", "content": "Grid exercise moved to 2pm"}'

curl -X POST http://forum_server.forum.lab:8080/api/posts/1/replies \
     -H 'Content-Type: application/json' \
     -d '{"username": "bob", "content": "Thanks!"}'

curl http://forum_server.forum.lab:8080/api/posts
curl http://forum_server.forum.lab:8080/api/posts/1
```

Post objects look like:

```json
{"id": 1, "parent_id": null, "username": "alice",
 "content": "Grid exercise moved to 2pm", "created_at": "2026-10-01T03:33:05+00:00"}
```

## Notes

- Content is stored as plain text; the GUI renders it with `textContent`, so HTML
  in posts is shown literally rather than executed.
- The board auto-refreshes every 15 s and remembers your last-used username in the
  browser.
