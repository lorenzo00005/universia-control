from app.services import ratelimit


def bad(client, email="admin@test.com", ip="1.2.3.4"):
    return client.post("/auth/login", data={"username": email, "password": "mala"}, headers={"X-Forwarded-For": ip})


def test_locks_after_repeated_failures(client):
    codes = [bad(client).status_code for _ in range(ratelimit.LOGIN_MAX_PER_ACCOUNT)]
    assert codes == [401] * ratelimit.LOGIN_MAX_PER_ACCOUNT
    blocked = bad(client)
    assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) > 0
    # ni con la clave correcta se entra mientras dura el bloqueo
    ok = client.post("/auth/login", data={"username": "admin@test.com", "password": "admin-pass"}, headers={"X-Forwarded-For": "1.2.3.4"})
    assert ok.status_code == 429


def test_other_ip_is_not_locked(client):
    for _ in range(ratelimit.LOGIN_MAX_PER_ACCOUNT):
        bad(client)
    ok = client.post("/auth/login", data={"username": "admin@test.com", "password": "admin-pass"}, headers={"X-Forwarded-For": "9.9.9.9"})
    assert ok.status_code == 200


def test_success_clears_the_counter(client):
    for _ in range(ratelimit.LOGIN_MAX_PER_ACCOUNT - 1):
        bad(client)
    ok = client.post("/auth/login", data={"username": "admin@test.com", "password": "admin-pass"}, headers={"X-Forwarded-For": "1.2.3.4"})
    assert ok.status_code == 200
    assert bad(client).status_code == 401  # el contador arrancó de cero


def test_one_ip_spraying_many_emails_gets_blocked(client):
    for i in range(ratelimit.LOGIN_MAX_PER_IP):
        assert bad(client, email=f"user{i}@x.com", ip="5.5.5.5").status_code == 401
    assert bad(client, email="otro@x.com", ip="5.5.5.5").status_code == 429
