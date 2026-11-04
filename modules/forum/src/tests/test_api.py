"""API tests. Run from modules/forum/src:  python -m pytest tests"""

import pytest

from app.app import MAX_CONTENT_LEN, create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path / "test.db"))
    app.testing = True
    return app.test_client()


def make_post(client, username="alice", content="Hello board"):
    res = client.post("/api/posts", json={"username": username, "content": content})
    assert res.status_code == 201
    return res.get_json()


def test_health(client):
    assert client.get("/health").get_json() == {"status": "ok"}


def test_index_renders(client):
    res = client.get("/")
    assert res.status_code == 200
    assert b"Notice Board" in res.data


def test_list_empty(client):
    assert client.get("/api/posts").get_json() == {"posts": [], "count": 0}


def test_create_and_read(client):
    post = make_post(client, "alice", "  First note  ")
    assert post["username"] == "alice"
    assert post["content"] == "First note"
    assert post["parent_id"] is None
    assert post["replies"] == []

    res = client.get(f"/api/posts/{post['id']}")
    assert res.status_code == 200
    assert res.get_json()["content"] == "First note"


def test_reply_and_list(client):
    a = make_post(client, "alice", "A")
    b = make_post(client, "bob", "B")

    res = client.post(f"/api/posts/{a['id']}/replies",
                      json={"username": "carol", "content": "re A"})
    assert res.status_code == 201
    reply = res.get_json()
    assert reply["parent_id"] == a["id"]

    thread = client.get(f"/api/posts/{a['id']}").get_json()
    assert thread["reply_count"] == 1
    assert thread["replies"][0]["username"] == "carol"

    listing = client.get("/api/posts").get_json()
    assert listing["count"] == 2  # replies aren't listed as threads
    by_id = {p["id"]: p for p in listing["posts"]}
    assert by_id[a["id"]]["reply_count"] == 1
    assert by_id[b["id"]]["reply_count"] == 0


def test_reply_to_reply_attaches_to_thread(client):
    a = make_post(client)
    r1 = client.post(f"/api/posts/{a['id']}/replies",
                     json={"username": "x", "content": "1"}).get_json()
    r2 = client.post(f"/api/posts/{r1['id']}/replies",
                     json={"username": "y", "content": "2"}).get_json()
    assert r2["parent_id"] == a["id"]
    # A reply id is not itself a thread.
    assert client.get(f"/api/posts/{r1['id']}").status_code == 404


def test_form_encoded_body_accepted(client):
    res = client.post("/api/posts", data={"username": "dave", "content": "via form"})
    assert res.status_code == 201


@pytest.mark.parametrize("body", [
    None,
    {},
    {"username": "alice"},
    {"content": "hi"},
    {"username": "   ", "content": "hi"},
    {"username": "alice", "content": ""},
    {"username": 5, "content": "hi"},
    {"username": "a" * 51, "content": "hi"},
    {"username": "alice", "content": "x" * (MAX_CONTENT_LEN + 1)},
])
def test_validation(client, body):
    res = client.post("/api/posts", json=body)
    assert res.status_code == 400
    assert "error" in res.get_json()


def test_not_found(client):
    assert client.get("/api/posts/999").status_code == 404
    res = client.post("/api/posts/999/replies", json={"username": "a", "content": "b"})
    assert res.status_code == 404
    assert "error" in res.get_json()


def test_content_is_stored_verbatim(client):
    """HTML is stored as text; the front end renders it with textContent."""
    post = make_post(client, "<b>eve</b>", "<script>alert(1)</script>")
    assert post["content"] == "<script>alert(1)</script>"
