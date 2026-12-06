"""Auth routes through FastAPI's TestClient with MongoDB replaced by an in-memory fake."""

GOOD = {"name": "Asha", "email": "Asha@Example.com", "password": "Correct-horse-9battery"}


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_signup_login_me_logout_flow(client, fake_db):
    r = client.post("/api/auth/signup", json=GOOD)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["email"] == "asha@example.com"          # lower-cased
    assert "password_hash" not in body["user"]
    assert fake_db.users.docs[0]["password_hash"] != GOOD["password"]

    login = client.post("/api/auth/login", json={"email": "asha@example.com", "password": GOOD["password"]})
    assert login.status_code == 200
    token = login.json()["token"]

    assert client.get("/api/auth/me", headers=auth(token)).json()["user"]["name"] == "Asha"
    assert client.post("/api/auth/logout", headers=auth(token)).json() == {"ok": True}
    assert client.get("/api/auth/me", headers=auth(token)).status_code == 401   # session revoked


def test_duplicate_signup_is_conflict(client):
    assert client.post("/api/auth/signup", json=GOOD).status_code == 200
    assert client.post("/api/auth/signup", json={**GOOD, "email": "asha@example.com"}).status_code == 409


def test_weak_password_rejected(client, fake_db):
    r = client.post("/api/auth/signup", json={**GOOD, "password": "short"})
    assert r.status_code == 400
    assert fake_db.users.docs == []


def test_bad_email_rejected_by_validation(client):
    assert client.post("/api/auth/signup", json={**GOOD, "email": "nope"}).status_code == 422


def test_wrong_password_and_unknown_user_look_identical(client):
    client.post("/api/auth/signup", json=GOOD)
    a = client.post("/api/auth/login", json={"email": "asha@example.com", "password": "wrong-password-1"})
    b = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong-password-1"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_protected_routes_need_a_token(client):
    for path in ("/api/auth/me", "/api/live/state", "/api/live/scorecard"):
        assert client.get(path).status_code == 401
    assert client.get("/api/auth/me", headers=auth("garbage")).status_code == 401
