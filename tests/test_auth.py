"""Account auth and per-organization access control."""

import pytest
from httpx import AsyncClient

from src.core.security import hash_password, verify_password
from tests.conftest import signup


def test_password_hash_roundtrip() -> None:
    stored = hash_password("s3cret-password")
    assert stored.startswith("scrypt$")
    assert verify_password("s3cret-password", stored)
    assert not verify_password("wrong-password", stored)
    assert not verify_password("s3cret-password", "garbage")


@pytest.mark.asyncio
async def test_signup_login_me(client: AsyncClient) -> None:
    session = await signup(client, "Founder@Example.com", "Acme Cloud Pvt Ltd")
    assert session["user"]["email"] == "founder@example.com"
    assert session["organizations"] == [
        {
            "id": session["organizations"][0]["id"],
            "name": "Acme Cloud Pvt Ltd",
            "slug": "acme-cloud-pvt-ltd",
            "role": "owner",
        }
    ]

    dup = await client.post(
        "/api/v1/auth/signup",
        json={"name": "X", "email": "founder@example.com", "password": "another-password"},
    )
    assert dup.status_code == 409

    bad = await client.post("/api/v1/auth/login", json={"email": "founder@example.com", "password": "nope-nope"})
    assert bad.status_code == 401

    ok = await client.post(
        "/api/v1/auth/login", json={"email": "FOUNDER@example.com", "password": "correct-horse-battery"}
    )
    assert ok.status_code == 200, ok.text
    token = ok.json()["access_token"]

    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["organizations"][0]["slug"] == "acme-cloud-pvt-ltd"

    assert (await client.get("/api/v1/auth/me")).status_code == 401
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer forged"})).status_code == 401


@pytest.mark.asyncio
async def test_slug_collision_gets_suffix(client: AsyncClient) -> None:
    a = await signup(client, "a@example.com", "Same Co")
    b = await signup(client, "b@example.com", "Same Co")
    assert a["organizations"][0]["slug"] == "same-co"
    assert b["organizations"][0]["slug"].startswith("same-co-")


@pytest.mark.asyncio
async def test_protected_routes_require_login(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/finops/dashboard", params={"organization_slug": "x"})).status_code == 401
    assert (await client.get("/api/v1/intelligence/organizations")).status_code == 401
    assert (await client.post("/api/v1/ai/chat", json={"message": "hi"})).status_code == 401


@pytest.mark.asyncio
async def test_users_cannot_reach_other_organizations(client: AsyncClient) -> None:
    alice = await signup(client, "alice@example.com", "Alice Co")
    bob = await signup(client, "bob@example.com", "Bob Co")
    alice_h = {"Authorization": f"Bearer {alice['access_token']}"}
    bob_h = {"Authorization": f"Bearer {bob['access_token']}"}
    alice_org = alice["organizations"][0]

    own = await client.get("/api/v1/finops/dashboard", params={"organization_slug": "alice-co"}, headers=alice_h)
    assert own.status_code == 200, own.text

    # Query-string slug, JSON-body slug and path org id are all checked.
    r = await client.get("/api/v1/finops/dashboard", params={"organization_slug": "alice-co"}, headers=bob_h)
    assert r.status_code == 404
    rec_id = own.json()["top_actions"][0]["recommendation_id"]
    r = await client.post(
        f"/api/v1/finops/recommendations/{rec_id}/accept",
        json={"organization_slug": "alice-co", "actor": "bob"},
        headers=bob_h,
    )
    assert r.status_code == 404
    r = await client.get(f"/api/v1/intelligence/organizations/{alice_org['id']}", headers=bob_h)
    assert r.status_code == 404

    listed = await client.get("/api/v1/intelligence/organizations", headers=bob_h)
    assert [o["slug"] for o in listed.json()] == ["bob-co"]

    board = await client.get("/api/v1/finops/growth/leaderboard", headers=bob_h)
    assert board.status_code == 200
    assert all(row["organization_slug"] != "alice-co" for row in board.json()["leaderboard"])
