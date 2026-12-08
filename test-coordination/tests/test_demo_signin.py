"""Demo super-user sign-in: a gate before "Choose who to act as", only in AUTH_MODE=dev with both settings present."""
from __future__ import annotations

from dataclasses import replace

import pytest

from app import config, main

URL = "/api/v1/dev/demo-sign-in"


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setattr(config, "settings", replace(config.settings, auth_mode="dev",
                                                   demo_username="superuser", demo_password="Demo-Pass-1"))
    main._demo_failures.clear()
    yield
    main._demo_failures.clear()


def test_off_by_default(client):
    assert "demo_signin" not in client.get("/api/v1/auth/config").json()
    assert client.post(URL, json={"username": "superuser", "password": "x"}).status_code == 404
    assert client.get("/api/v1/dev/directory").status_code == 200


def test_sign_in_then_directory(client, demo):
    assert client.get("/api/v1/auth/config").json()["demo_signin"] is True
    assert client.get("/api/v1/dev/directory").status_code == 401
    bad = client.post(URL, json={"username": "superuser", "password": "wrong"})
    assert bad.status_code == 401 and "wrong" in bad.json()["error"]
    ok = client.post(URL, json={"username": " SuperUser ", "password": "Demo-Pass-1"})
    assert ok.status_code == 200
    token = ok.json()["token"]
    assert "Demo-Pass-1" not in token
    assert client.get("/api/v1/dev/directory", headers={"X-Demo-Token": "nope"}).status_code == 401
    d = client.get("/api/v1/dev/directory", headers={"X-Demo-Token": token})
    assert d.status_code == 200 and d.json()["users"]


def test_too_many_wrong_attempts(client, demo):
    for _ in range(main.DEMO_MAX_FAILURES):
        assert client.post(URL, json={"username": "superuser", "password": "wrong"}).status_code == 401
    r = client.post(URL, json={"username": "superuser", "password": "Demo-Pass-1"})
    assert r.status_code == 429


def test_not_offered_with_single_sign_on(client, monkeypatch):
    monkeypatch.setattr(config, "settings", replace(config.settings, auth_mode="oidc", entra_client_id="c",
                                                   entra_tenant_id="t", demo_username="u", demo_password="p"))
    assert client.post(URL, json={"username": "u", "password": "p"}).status_code == 404


def test_refused_in_production():
    s = replace(config.settings, app_env="production", auth_mode="oidc", entra_client_id="c", entra_tenant_id="t",
                demo_username="u", demo_password="p")
    assert any("DEMO_USERNAME" in p for p in config.check_production(s))
