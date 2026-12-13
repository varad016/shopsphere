import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db import get_session_factory
from app.models import User


@pytest.mark.asyncio
async def test_register_lowercases_email_hashes_password_and_forces_customer_role(
    client: AsyncClient,
) -> None:
    resp = await client.post(
        "/api/auth/register",
        json={
            "email": "Alice.Smith@Example.COM",
            "password": "StrongPassword123!",
            "full_name": "Alice Smith",
            "role": "admin",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["user"]["email"] == "alice.smith@example.com"
    assert data["user"]["role"] == "customer"
    assert data["token_type"] == "bearer"
    assert data["access_token"]

    async with get_session_factory()() as session:
        stored = (
            await session.execute(select(User).where(User.email == "alice.smith@example.com"))
        ).scalar_one()
        assert stored.password_hash != "StrongPassword123!"
        assert stored.password_hash.startswith("$2")
        assert stored.role == "customer"

    # Duplicate email with different case must return 409
    dup = await client.post(
        "/api/auth/register",
        json={
            "email": "ALICE.SMITH@example.com",
            "password": "AnotherPassword123!",
            "full_name": "Alice Clone",
        },
    )
    assert dup.status_code == 409


@pytest.mark.asyncio
async def test_login_case_insensitive_and_me_endpoint(client: AsyncClient) -> None:
    await client.post(
        "/api/auth/register",
        json={
            "email": "bob@example.com",
            "password": "BobPassword123!",
            "full_name": "Bob Jones",
        },
    )

    bad_pw = await client.post(
        "/api/auth/login",
        json={"email": "bob@example.com", "password": "wrong"},
    )
    assert bad_pw.status_code == 401

    ok = await client.post(
        "/api/auth/login",
        json={"email": "  BOB@Example.COM ", "password": "BobPassword123!"},
    )
    assert ok.status_code == 200
    token = ok.json()["access_token"]

    me_ok = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_ok.status_code == 200
    assert me_ok.json()["email"] == "bob@example.com"
    assert me_ok.json()["role"] == "customer"

    me_no_auth = await client.get("/api/auth/me")
    assert me_no_auth.status_code == 401

    me_bad_token = await client.get(
        "/api/auth/me",
        headers={"Authorization": "Bearer not-a-jwt"},
    )
    assert me_bad_token.status_code == 401


@pytest.mark.asyncio
async def test_rejects_passwords_exceeding_72_utf8_bytes_with_422(client: AsyncClient) -> None:
    ascii_73 = "a" * 73
    multibyte_74_bytes = ("a" * 70) + "éé"  # 72 chars, 74 UTF-8 bytes

    for bad_pw in (ascii_73, multibyte_74_bytes):
        reg = await client.post(
            "/api/auth/register",
            json={
                "email": "longpw@example.com",
                "password": bad_pw,
                "full_name": "Long Password",
            },
        )
        assert reg.status_code == 422

        login = await client.post(
            "/api/auth/login",
            json={
                "email": "longpw@example.com",
                "password": bad_pw,
            },
        )
        assert login.status_code == 422
