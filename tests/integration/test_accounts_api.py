from __future__ import annotations

import base64
import json

import pytest

from app.core.auth import generate_unique_account_id

pytestmark = pytest.mark.integration


def _encode_jwt(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    return f"header.{body}.sig"


@pytest.mark.asyncio
async def test_import_and_list_accounts(async_client):
    email = "tester@example.com"
    raw_account_id = "acc_explicit"
    payload = {
        "email": email,
        "chatgpt_account_id": "acc_payload",
        "https://api.openai.com/auth": {"chatgpt_plan_type": "plus"},
    }
    auth_json = {
        "tokens": {
            "idToken": _encode_jwt(payload),
            "accessToken": "access",
            "refreshToken": "refresh",
            "accountId": raw_account_id,
        },
    }

    expected_account_id = generate_unique_account_id(raw_account_id, email)
    files = {"auth_json": ("auth.json", json.dumps(auth_json), "application/json")}
    response = await async_client.post("/api/accounts/import", files=files)
    assert response.status_code == 200
    data = response.json()
    assert data["accountId"] == expected_account_id
    assert data["email"] == email
    assert data["planType"] == "plus"

    list_response = await async_client.get("/api/accounts")
    assert list_response.status_code == 200
    accounts = list_response.json()["accounts"]
    assert any(account["accountId"] == expected_account_id for account in accounts)


@pytest.mark.asyncio
async def test_reactivate_missing_account_returns_404(async_client):
    response = await async_client.post("/api/accounts/missing/reactivate")
    assert response.status_code == 404
    payload = response.json()
    assert payload["error"]["code"] == "account_not_found"


@pytest.mark.asyncio
async def test_pause_missing_account_returns_404(async_client):
    response = await async_client.post("/api/accounts/missing/pause")
    assert response.status_code == 404
    payload = response.json()
    assert payload["error"]["code"] == "account_not_found"


@pytest.mark.asyncio
async def test_pause_account(async_client):
    email = "pause@example.com"
    raw_account_id = "acc_pause"
    payload = {
        "email": email,
        "chatgpt_account_id": raw_account_id,
        "https://api.openai.com/auth": {"chatgpt_plan_type": "plus"},
    }
    auth_json = {
        "tokens": {
            "idToken": _encode_jwt(payload),
            "accessToken": "access",
            "refreshToken": "refresh",
            "accountId": raw_account_id,
        },
    }

    expected_account_id = generate_unique_account_id(raw_account_id, email)
    files = {"auth_json": ("auth.json", json.dumps(auth_json), "application/json")}
    response = await async_client.post("/api/accounts/import", files=files)
    assert response.status_code == 200

    pause = await async_client.post(f"/api/accounts/{expected_account_id}/pause")
    assert pause.status_code == 200
    assert pause.json()["status"] == "paused"

    accounts = await async_client.get("/api/accounts")
    assert accounts.status_code == 200
    data = accounts.json()["accounts"]
    matched = next((account for account in data if account["accountId"] == expected_account_id), None)
    assert matched is not None
    assert matched["status"] == "paused"


@pytest.mark.asyncio
async def test_delete_missing_account_returns_404(async_client):
    response = await async_client.delete("/api/accounts/missing")
    assert response.status_code == 404
    payload = response.json()
    assert payload["error"]["code"] == "account_not_found"


@pytest.mark.asyncio
async def test_accounts_endpoint_accepts_api_key_when_auth_enabled(async_client):
    """When dashboard auth is enabled (password set), /api/accounts must
    accept a valid Bearer api-key as an alternative to a session cookie.
    Used by codex-multi for machine-to-machine access."""
    from app.core.config.settings_cache import get_settings_cache

    setup = await async_client.post(
        "/api/dashboard-auth/password/setup",
        json={"password": "correct horse battery staple"},
    )
    assert setup.status_code == 200

    create_key = await async_client.post(
        "/api/api-keys/",
        json={"name": "codex-multi", "allowedModels": [], "limits": []},
    )
    assert create_key.status_code == 200
    api_key = create_key.json()["key"]
    assert api_key.startswith("sk-clb-")

    from app.db.models import DashboardSettings
    from app.db.session import SessionLocal

    async with SessionLocal() as session:
        settings_row = await session.get(DashboardSettings, 1)
        assert settings_row is not None
        settings_row.api_key_auth_enabled = True
        await session.commit()

    await get_settings_cache().invalidate()
    async_client.cookies.clear()

    no_auth = await async_client.get("/api/accounts")
    assert no_auth.status_code == 401

    bad_key = await async_client.get(
        "/api/accounts",
        headers={"Authorization": "Bearer sk-clb-not-a-real-key"},
    )
    assert bad_key.status_code == 401

    good_key = await async_client.get(
        "/api/accounts",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    assert good_key.status_code == 200
    assert "accounts" in good_key.json()
