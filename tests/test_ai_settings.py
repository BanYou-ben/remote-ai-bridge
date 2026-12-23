"""Synthetic local credentials only. No network/model calls."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import os

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.desktop import create_desktop_app, SESSION_HEADER
from app.infrastructure.ai import key_store
from app.infrastructure.ai.key_store import DeepSeekKeyStore, CredentialStoreError
from app.services.agent.agent_contract import AgentRunResult
from app.services.agent.tool_registry import ToolRegistry

KEY = "fixture-key-not-real"
ORIGIN = "http://127.0.0.1:52525"
SESSION = "fixture-session"
UUID = "bef7d8bc-0878-423d-9972-ab1f744aad80"


@pytest.fixture
def fake_dpapi(monkeypatch):
    def protect(value):
        return b"fixture-cipher:" + value[::-1]
    def unprotect(value):
        if not value.startswith(b"fixture-cipher:"):
            raise CredentialStoreError("invalid ciphertext")
        return value[len(b"fixture-cipher:"):][::-1]
    monkeypatch.setattr(key_store, "protect", protect)
    monkeypatch.setattr(key_store, "unprotect", unprotect)


def services(tmp_path):
    result = SimpleNamespace(store=SimpleNamespace(root=tmp_path / "isolated-data"),
        profiles=MagicMock(), runtime_manager=MagicMock(), agent_tool_registry=ToolRegistry())
    result.runtime_manager.shutdown.return_value = SimpleNamespace(completed=True)
    return result


def desktop_app(tmp_path, svc):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("fixture", encoding="utf-8")
    return create_desktop_app(dist, 52525, SESSION, services=svc)


@pytest.mark.parametrize("desktop", [False, True])
def test_settings_store_replace_clear_and_never_echo(tmp_path, fake_dpapi, desktop):
    svc = services(tmp_path)
    app = desktop_app(tmp_path, svc) if desktop else create_app(services=svc)
    prefix = "/api" if desktop else ""
    headers = {"Origin": ORIGIN}
    if desktop:
        headers[SESSION_HEADER] = SESSION
    path = prefix + "/ai/settings"
    blob_path = svc.store.root / "deepseek-key.dpapi"
    with TestClient(app, base_url=ORIGIN, headers=headers) as client:
        assert client.get(path).json() == {"configured": False}
        for value in (KEY, "replacement-fixture-key"):
            reply = client.put(path, json={"api_key": value})
            assert reply.status_code == 200 and reply.json() == {"configured": True}
            assert reply.headers["cache-control"] == "no-store"
            assert value not in reply.text
            assert value.encode() not in blob_path.read_bytes()
            assert DeepSeekKeyStore(svc.store.root).load() == value
            assert client.get(path).json() == {"configured": True}
        assert client.delete(path).json() == {"configured": False}
        assert client.delete(path).json() == {"configured": False}
        assert not blob_path.exists()
        assert list(svc.store.root.iterdir()) == []
    svc.runtime_manager.start.assert_not_called()


def test_windows_real_dpapi_roundtrip_synthetic_key_only(tmp_path):
    if os.name != "nt":
        pytest.skip("Windows DPAPI native test")
    store = DeepSeekKeyStore(tmp_path)
    store.save(KEY)
    blob = store.path.read_bytes()
    assert KEY.encode() not in blob
    assert store.configured() and store.load() == KEY
    # Corrupt synthetic ciphertext is not treated as a usable credential.
    store.path.write_bytes(blob[:len(blob)//2])
    assert not store.configured()
    store.clear()
    assert not store.path.exists()


def test_non_windows_protection_never_creates_plaintext_file(tmp_path, monkeypatch):
    # Exercise fail-closed path independent of platform by replacing protection.
    def unavailable(_):
        raise CredentialStoreError("unavailable")
    monkeypatch.setattr(key_store, "protect", unavailable)
    store = DeepSeekKeyStore(tmp_path)
    with pytest.raises(CredentialStoreError):
        store.save(KEY)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("header", [{}, {"Origin": "https://evil.invalid"},
    {"Origin": "http://127.0.0.1:52524"}, {"Origin": ORIGIN, "Sec-Fetch-Site": "same-site"}])
def test_settings_and_configured_diagnosis_reject_wrong_or_missing_origin(tmp_path, fake_dpapi, monkeypatch, header):
    svc = services(tmp_path)
    monkeypatch.setattr("app.api.routes.create_deepseek_model", MagicMock(side_effect=AssertionError("must not call")))
    with TestClient(create_app(services=svc), base_url=ORIGIN) as client:
        for result in (client.put("/ai/settings", headers=header, json={"api_key": KEY}),
                       client.delete("/ai/settings", headers=header),
                       client.post("/ai/diagnose/server", headers=header, json={"question": "check"}),
                       client.post("/ai/diagnose/server/cancel", headers=header, json={"request_id": UUID})):
            assert result.status_code >= 400 and result.json()["error"]["code"] == "AI_ORIGIN_UNSAFE"
    assert not svc.store.root.exists()


def test_stored_key_diagnosis_only_question_and_legacy_explicit_credentials_compatible(tmp_path, fake_dpapi, monkeypatch):
    svc = services(tmp_path)
    factory = MagicMock(return_value=object())
    runner = MagicMock(return_value=AgentRunResult("failed", None, (), 0, "FIXTURE"))
    monkeypatch.setattr("app.api.routes.create_deepseek_model", factory)
    monkeypatch.setattr("app.api.routes.run_web_diagnostics", runner)
    with TestClient(create_app(services=svc), base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        missing = client.post("/ai/diagnose/server", json={"question": "check"})
        assert missing.status_code == 409 and missing.json()["error"]["code"] == "AI_KEY_NOT_CONFIGURED"
        factory.assert_not_called()
        assert client.put("/ai/settings", json={"api_key": KEY}).status_code == 200
        response = client.post("/ai/diagnose/server", json={"question": "check"})
        assert response.status_code == 200 and KEY not in response.text
        factory.assert_called_once_with(KEY)
        assert runner.call_args.args[4] == KEY
        for malformed in ({"api_key": KEY}, {"consent": True}, {"api_key": KEY,"consent":False},
                          {"api_key": None,"consent":None}):
            assert client.post("/ai/diagnose/server", json={"question": "check", **malformed}).status_code >= 400
        assert factory.call_count == 1
        assert client.post("/ai/diagnose/server", json={"question": "check", "api_key": "explicit-key", "consent":True}).status_code == 200
        assert factory.call_args.args[0] == "explicit-key"
        assert DeepSeekKeyStore(svc.store.root).load() == KEY


def test_no_saved_key_or_raw_response_leaked_when_dpapi_unavailable(tmp_path, monkeypatch):
    svc = services(tmp_path)
    def fail(_):
        raise CredentialStoreError("DO NOT ECHO fixture marker")
    monkeypatch.setattr(key_store, "protect", fail)
    with TestClient(create_app(services=svc), base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        result = client.put("/ai/settings", json={"api_key": KEY})
        assert result.status_code == 503 and result.json()["error"]["code"] == "AI_SETTINGS_UNAVAILABLE"
        assert KEY not in result.text and "fixture marker" not in result.text
        assert client.get("/ai/settings").json() == {"configured":False}
    assert not svc.store.root.exists()


def test_settings_rejects_empty_or_whitespace_credential(tmp_path, fake_dpapi):
    svc = services(tmp_path)
    with TestClient(create_app(services=svc), base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        for value in ("", " ", "invalid space", "x"*513):
            response = client.put("/ai/settings", json={"api_key": value})
            assert response.status_code >= 400 and response.json()["error"]["code"] == "AI_KEY_INVALID"
        assert client.get("/ai/settings").json() == {"configured":False}
    assert not svc.store.root.exists()
