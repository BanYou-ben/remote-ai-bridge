"""R7 offline tests. No actual provider, proxy, SSH or personal profiles."""
from types import SimpleNamespace
from unittest.mock import MagicMock
import json

import httpx2
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.api.app import create_app
from app.desktop import SESSION_HEADER, create_desktop_app
from app.domain.health import CheckResult, CheckStatus
from app.services.agent.agent_contract import AgentRunResult
from app.services.agent.network_tools import build_network_tools
from app.services.agent.tool_contract import ProfileNameArguments, Tool, ToolResult, profile_tool_definition
from app.services.agent.tool_registry import ToolRegistry
from app.services.agent.web_diagnostics import create_deepseek_model, public_result, run_web_diagnostics
from app.services.local_proxy import LocalProxyReport
from tests.test_langchain_runtime_integration import OfflineChat, call

SUMMARY = "\u57fa\u7840\u8bca\u65ad\uff08\u57fa\u4e8e\u5df2\u5b8c\u6210\u68c0\u6d4b\uff0cAI\u62a5\u544a\u672a\u5b8c\u6210\uff09"
TCP = "connection.proxy.tcp"
HANDSHAKE = "connection.proxy.handshake"
ENDPOINT = "connection.proxy.endpoint"
SSH = "connection.ssh.config"
SECRET = "fixture-secret-key"
RAW = "MODEL_PRIVATE_SENTENCE DO NOT DISPLAY fixture-raw-secret"
PROFILE = "fixture-server"


def proof(identifier, status, **changes):
    value = {"id": identifier, "category": identifier.split(".")[0],
             "name": "synthetic check", "status": status, "detail": "synthetic detail",
             "error_code": None, "http_status": None}
    value.update(changes)
    return value


def registry_with_observations(reports, *, ok=True):
    registry = ToolRegistry()
    reports = iter(reports)
    executed = []

    def handler(name):
        def doctor(args):
            executed.append(args.profile_name)
            return ToolResult(name, ok, {"evidence": next(reports)})
        return doctor
    for name in ("run_doctor", "check_local_proxy"):
        registry.register(Tool(profile_tool_definition(name, "Read-only check"), ProfileNameArguments, handler(name)))
    return registry, executed


def plain_stop():
    return AIMessage(content=RAW)


def run(reports, *, ok=True, final=None):
    registry, executed = registry_with_observations(reports, ok=ok)
    responses = [
        call(("run_doctor", "check_local_proxy")[i], {"profile_name": "selected_profile"}, str(i))
        for i in range(len(reports))
    ]
    responses.append(plain_stop() if final is None else final)
    model = OfflineChat(responses=responses)
    result = run_web_diagnostics(registry, model, PROFILE, "synthetic check", SECRET)
    return result, public_result(result, SECRET), executed


def test_fault_fallback_has_exact_scope_and_no_model_text():
    result, body, executed = run([[proof(TCP, "FAIL"), proof(HANDSHAKE, "SKIP"), proof(ENDPOINT, "SKIP")]])
    assert executed == [PROFILE]
    assert body["status"] == "partial"
    assert body["error_code"] == "AGENT_DIAGNOSIS_INVALID"
    assert body["diagnosis"]["verdict"] == "fault"
    assert body["diagnosis"]["stage"] == TCP
    assert body["diagnosis"]["confidence"] == "low"
    assert body["diagnosis"]["summary"] == SUMMARY
    assert body["diagnosis"]["possible_causes"] == []
    assert len(body["diagnosis"]["recommended_actions"]) == 2
    assert set(body["diagnosis"]["evidence_ids"]) == {TCP, HANDSHAKE, ENDPOINT}
    assert RAW not in json.dumps(body) and SECRET not in json.dumps(body)
    assert body["tools"] == [{"name": "run_doctor", "ok": True}]
    assert result.step_count == 1


@pytest.mark.parametrize("entries", [
    [proof(TCP, "PASS")],
    [proof(TCP, "SKIP")],
    [proof(TCP, "PASS"), proof(HANDSHAKE, "SKIP")],
    [proof(TCP, "FAIL"), proof(HANDSHAKE, "FAIL")],
    [proof(TCP, "FAIL"), proof(SSH, "FAIL")],
])
def test_partial_never_infers_health_or_selects_multiple_fault_stages(entries):
    result, body, executed = run([entries])
    assert body["status"] == "partial"
    assert body["diagnosis"]["verdict"] == "unknown"
    assert body["diagnosis"]["stage"] == "unknown"
    assert body["diagnosis"]["confidence"] == "low"
    assert set(body["diagnosis"]["evidence_ids"]) == {item["id"] for item in entries}
    assert executed == [PROFILE]


@pytest.mark.parametrize("first,second", [("FAIL","PASS"), ("PASS","FAIL"), ("SKIP","FAIL")])
def test_conflicting_repeated_checks_are_unknown_and_keep_actual_statuses(first, second):
    _, body, executed = run([[proof(TCP, first)], [proof(TCP, second)]])
    assert executed == [PROFILE, PROFILE]
    assert body["diagnosis"]["verdict"] == "unknown"
    assert body["diagnosis"]["stage"] == "unknown"
    assert body["evidence"] == [{"id": TCP, "status": second, "observed_statuses": sorted([first, second])}]


def test_repeated_consistent_fault_remains_narrow_fault():
    _, body, _ = run([[proof(TCP, "FAIL")], [proof(TCP, "FAIL")]])
    assert body["diagnosis"]["verdict"] == "fault"
    assert body["diagnosis"]["stage"] == TCP
    assert body["diagnosis"]["evidence_ids"] == [TCP]
    assert body["evidence"] == [{"id": TCP, "status": "FAIL"}]


@pytest.mark.parametrize("entries,ok", [
    ([], True),
    ([proof("connection.untrusted.unknown", "FAIL")], True),
    ([proof(TCP, "FAIL", category="system")], True),
    ([proof(TCP, "INVALID")], True),
    ([proof(TCP, "FAIL", error_code=["invalid"])], True),
    ([proof(TCP, "FAIL", name="")], True),
    ([proof(TCP, "FAIL", http_status=True)], True),
    ([proof(TCP, "FAIL")], False),
])
def test_invalid_or_failed_tool_evidence_cannot_produce_partial(entries, ok):
    _, body, _ = run([entries], ok=ok)
    assert body["status"] == "failed"
    assert body["diagnosis"] is None
    assert body["error_code"] == "AGENT_DIAGNOSIS_INVALID"
    assert body["evidence"] == []


def test_plain_stop_before_tools_is_failed():
    _, body, executed = run([])
    assert executed == []
    assert body["status"] == "failed" and body["diagnosis"] is None


def test_invalid_structured_claim_cannot_leak_raw_model_content():
    final = call("DiagnosisOutput", {
        "summary": RAW, "diagnosis_stage": SSH, "verdict": "fault",
        "evidence_ids": [SSH], "possible_causes": [RAW], "recommended_actions": [RAW],
        "confidence": "high",
    }, "bad")
    _, body, _ = run([[proof(TCP, "FAIL")]], final=final)
    assert body["status"] == "partial"
    assert body["diagnosis"]["stage"] == TCP
    assert body["diagnosis"]["summary"] == SUMMARY
    assert RAW not in json.dumps(body)


def test_valid_structured_claim_stays_completed_and_unmodified():
    final = call("DiagnosisOutput", {
        "summary": "actual structured answer", "diagnosis_stage": TCP, "verdict": "fault",
        "evidence_ids": [TCP], "possible_causes": ["hypothesis"], "recommended_actions": ["check manually"],
        "confidence": "medium",
    }, "good")
    _, body, _ = run([[proof(TCP, "FAIL")]], final=final)
    assert body["status"] == "completed" and body["error_code"] is None
    assert body["diagnosis"]["summary"] == "actual structured answer"
    assert body["diagnosis"]["confidence"] == "medium"


def test_parallel_invalid_tool_calls_remain_failed_even_after_evidence():
    final = AIMessage(content=RAW, tool_calls=[
        {"name": "run_doctor", "args": {"profile_name": "selected_profile"}, "id": "a", "type": "tool_call"},
        {"name": "run_doctor", "args": {"profile_name": "selected_profile"}, "id": "b", "type": "tool_call"},
    ])
    _, body, executed = run([[proof(TCP, "FAIL")]], final=final)
    assert executed == [PROFILE]
    assert body["status"] == "failed" and body["diagnosis"] is None
    assert body["error_code"] == "AGENT_MODEL_INVALID_RESPONSE"


def test_partial_contract_disallows_missing_evidence_diagnosis():
    with pytest.raises(ValueError, match="partial"):
        AgentRunResult("partial", None, (), 0, "AGENT_DIAGNOSIS_INVALID")


@pytest.mark.parametrize("desktop", [False, True])
def test_production_factory_two_http_200_plain_stop_returns_partial_through_real_api(monkeypatch, tmp_path, desktop):
    # The actual tool registry wrapper owns the reported evidence, not the
    # model. Synthetic LocalProxyReport has one FAIL and two dependent SKIPs.
    profiles, proxy = MagicMock(), MagicMock()
    profiles.get.return_value = SimpleNamespace(name=PROFILE)
    proxy.inspect.return_value = LocalProxyReport(
        CheckResult("TCP", CheckStatus.FAIL, "private detail", "LOCAL_PROXY_REFUSED"),
        CheckResult("Handshake", CheckStatus.SKIP, "prerequisite failed"),
        CheckResult("Endpoint", CheckStatus.SKIP, "prerequisite failed"),
    )
    registry = ToolRegistry()
    for tool in build_network_tools(profiles, proxy, MagicMock(), MagicMock(), MagicMock(), MagicMock()):
        registry.register(tool)
    services = SimpleNamespace(profiles=profiles, runtime_manager=MagicMock(), agent_tool_registry=registry)
    services.runtime_manager.shutdown.return_value = SimpleNamespace(completed=True)
    packets = []

    def send(request):
        packets.append(json.loads(request.content))
        assert len(packets) <= 2, "fallback must not trigger another paid call"
        if len(packets) == 1:
            reason = "tool_calls"
            message = {"role": "assistant", "content": None, "tool_calls": [
                {"id": "fixture-1", "type": "function", "function": {
                    "name": "check_local_proxy", "arguments": json.dumps({"profile_name": "selected_profile"}),
                }}
            ]}
        else:
            reason = "stop"
            message = {"role": "assistant", "content": RAW}
        return httpx2.Response(200, request=request, json={
            "id": "fixture", "object": "chat.completion", "created": 1, "model": "deepseek-flash",
            "choices": [{"index": 0, "finish_reason": reason, "message": message}],
        })

    model = create_deepseek_model(SECRET)
    model.root_client._client._mounts = {}
    model.root_client._client._transport = httpx2.MockTransport(send)
    monkeypatch.setattr("app.api.routes.create_deepseek_model", lambda _: model)
    origin = "http://127.0.0.1:52522"
    if desktop:
        (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
        app = create_desktop_app(tmp_path, 52522, "fixture-session", services=services)
        path = "/api/ai/diagnose/" + PROFILE
        headers = {SESSION_HEADER: "fixture-session", "Origin": origin}
    else:
        app = create_app(services=services)
        path = "/ai/diagnose/" + PROFILE
        headers = {}
    try:
        with TestClient(app, base_url=origin) as client:
            response = client.post(path, headers=headers, json={
                "question": "check local proxy", "api_key": SECRET, "consent": True,
            })
    finally:
        model.root_client.close()
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "partial"
    assert body["error_code"] == "AGENT_DIAGNOSIS_INVALID"
    assert body["diagnosis"]["stage"] == TCP and body["diagnosis"]["verdict"] == "fault"
    assert body["diagnosis"]["summary"] == SUMMARY
    assert len(packets) == 2 and all(item.get("tool_choice") == "auto" for item in packets)
    proxy.inspect.assert_called_once()
    services.runtime_manager.start.assert_not_called()
    assert RAW not in response.text and SECRET not in response.text
    assert [(item["id"], item["status"]) for item in body["evidence"]] == [
        (TCP, "FAIL"), (HANDSHAKE, "SKIP"), (ENDPOINT, "SKIP")
    ]
