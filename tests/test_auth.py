"""Tests for health and authentication endpoints."""

from fastapi.testclient import TestClient
import pytest

from app.api.auth import reset_user_store
from app.main import app


@pytest.fixture(autouse=True)
def _clean_users() -> None:
    """Reset the in-memory user store before each test."""
    reset_user_store()


client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_signup_success() -> None:
    response = client.post(
        "/auth/signup",
        json={"email": "Alice@Example.com", "password": "strongpassword123"},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["user"]["email"] == "alice@example.com"
    assert data["user"]["role"] == "engineer"
    assert data["token_type"] == "bearer"
    assert data["access_token"]


def test_signup_duplicate_email_returns_409() -> None:
    payload = {"email": "dup@example.com", "password": "strongpassword123"}
    first = client.post("/auth/signup", json=payload)
    assert first.status_code == 201

    second = client.post("/auth/signup", json=payload)
    assert second.status_code == 409


def test_signup_short_password_returns_422() -> None:
    response = client.post(
        "/auth/signup",
        json={"email": "short@example.com", "password": "123"},
    )
    assert response.status_code == 422


def test_signin_and_login_success() -> None:
    client.post(
        "/auth/signup",
        json={
            "email": "bob@example.com",
            "password": "strongpassword123",
            "role": "admin",
        },
    )

    signin_resp = client.post(
        "/auth/signin",
        json={"email": "bob@example.com", "password": "strongpassword123"},
    )
    assert signin_resp.status_code == 200
    assert signin_resp.json()["user"]["role"] == "admin"
    assert signin_resp.json()["access_token"]

    login_resp = client.post(
        "/auth/login",
        json={"email": "bob@example.com", "password": "strongpassword123"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["access_token"]


def test_signin_invalid_credentials_returns_401() -> None:
    client.post(
        "/auth/signup",
        json={"email": "bob@example.com", "password": "strongpassword123"},
    )
    wrong_pw = client.post(
        "/auth/signin",
        json={"email": "bob@example.com", "password": "wrongpassword"},
    )
    assert wrong_pw.status_code == 401

    unknown_user = client.post(
        "/auth/signin",
        json={"email": "nobody@example.com", "password": "strongpassword123"},
    )
    assert unknown_user.status_code == 401


def test_me_requires_valid_jwt() -> None:
    missing = client.get("/auth/me")
    assert missing.status_code == 401

    invalid = client.get(
        "/auth/me",
        headers={"Authorization": "Bearer not-a-real-token"},
    )
    assert invalid.status_code == 401

    signup = client.post(
        "/auth/signup",
        json={"email": "me@example.com", "password": "strongpassword123"},
    )
    token = signup.json()["access_token"]

    me_resp = client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "me@example.com"
