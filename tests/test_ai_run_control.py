"""Production adapter and cooperative cancellation, entirely offline."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock
import threading
import json

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.api.routes import cancel_active_diagnosis
from app.infrastructure.ai.key_store import DeepSeekKeyStore
from app.services.agent.web_diagnostics import create_deepseek_model, run_web_diagnostics
from app.services.agent.tool_contract import ProfileNameArguments, Tool, ToolResult, profile_tool_definition
from app.services.agent.tool_registry import ToolRegistry

ORIGIN = "http://127.0.0.1:52526"
KEY = "fixture-only-model-key"
UUID = "5650461b-0c36-4071-9c96-081e05420dbf"
WRONG = "4193a834-0d95-40d5-8ba6-34e08377b9bc"
PROOF = "connection.proxy.tcp"
NAMES = ["check_local_proxy", "run_doctor", "check_ssh_config", "check_ssh_transport",
         "check_tunnel_process", "check_remote_listener", "check_remote_endpoint"]


def registry(names=NAMES, *, on_tool=None):
    ran = []
    result = ToolRegistry()
    def handler(name):
        def inspect(args):
            ran.append((name,args.profile_name))
            if on_tool:
                on_tool()
            return ToolResult(name, True, {"evidence": [{
                "id": PROOF, "category":"connection","status":"FAIL","name":"fixture",
                "detail":"fixture","error_code":"LOCAL_PROXY_REFUSED","http_status":None,
            }]})
        return inspect
    for name in names:
        result.register(Tool(profile_tool_definition(name,"Read-only fixture"),ProfileNameArguments,handler(name)))
    return result, ran


def chat_response(request, name, count):
    arguments = {"profile_name":"selected_profile"} if name != "DiagnosisOutput" else {
        "summary":"proxy failed", "diagnosis_stage":PROOF,"verdict":"fault","evidence_ids":[PROOF],
        "possible_causes":[],"recommended_actions":[],"confidence":"low",
    }
    return httpx2.Response(200, request=request, json={
        "id":"fixture","object":"chat.completion","created":1,"model":"deepseek-flash",
        "choices":[{"index":0,"finish_reason":"tool_calls","message":{"role":"assistant","content":None,
            "tool_calls":[{"id":f"call-{count}","type":"function","function":{"name":name,"arguments":json.dumps(arguments)}}]}}],
    })


def mock_model(send):
    model = create_deepseek_model(KEY)
    model.root_client._client._mounts = {}
    model.root_client._client._transport = httpx2.MockTransport(send)
    return model


def test_production_has_no_six_call_or_output_token_cap():
    planned = [*NAMES,"DiagnosisOutput"]
    packets = []
    tools, executed = registry()
    def send(request):
        payload = json.loads(request.content)
        packets.append(payload)
        assert "max_tokens" not in payload and "max_completion_tokens" not in payload
        assert payload["tool_choice"] == "auto"
        return chat_response(request, planned[len(packets)-1],len(packets))
    model = mock_model(send)
    try:
        result = run_web_diagnostics(tools,model,"server","check",KEY)
    finally:
        model.root_client.close()
    assert result.status == "completed", result.error_code
    assert len(packets) == 8 and len(executed) == 7


def test_repeated_identical_tool_stops_without_reexecution_or_extra_request():
    calls = []
    tools, executed = registry(["check_local_proxy"])
    def send(request):
        calls.append(1)
        return chat_response(request,"check_local_proxy",len(calls))
    model = mock_model(send)
    try:
        result = run_web_diagnostics(tools,model,"server","check",KEY)
    finally:
        model.root_client.close()
    assert result.error_code == "AGENT_NO_PROGRESS", result.error_code
    assert len(calls) == 2 and len(executed) == 1


def test_deadline_after_inflight_response_prevents_tool_or_another_model_call():
    now = [0]
    calls = []
    tools, executed = registry(["check_local_proxy"])
    def send(request):
        calls.append(1)
        now[0] = 121
        return chat_response(request,"check_local_proxy",len(calls))
    model = mock_model(send)
    try:
        result = run_web_diagnostics(tools,model,"server","check",KEY,clock=lambda:now[0])
    finally:
        model.root_client.close()
    assert result.error_code == "AGENT_DIAGNOSIS_DEADLINE"
    assert calls == [1] and not executed


def test_cancel_during_tool_prevents_next_model_call():
    event = threading.Event()
    calls = []
    tools, executed = registry(["check_local_proxy"],on_tool=event.set)
    def send(request):
        calls.append(1)
        return chat_response(request,"check_local_proxy",len(calls))
    model = mock_model(send)
    try:
        result = run_web_diagnostics(tools,model,"server","check",KEY,cancel_event=event)
    finally:
        model.root_client.close()
    assert result.error_code == "AGENT_DIAGNOSIS_CANCELLED"
    assert calls == [1] and len(executed) == 1


@pytest.mark.parametrize("mode", ["uuid", "desktop-close", "legacy-close"])
def test_actual_api_cancel_matches_profile_request_and_never_starts_next_step(monkeypatch,tmp_path,mode):
    tools, executed = registry(["check_local_proxy"])
    services = SimpleNamespace(store=SimpleNamespace(root=tmp_path/"data"),profiles=MagicMock(),
        runtime_manager=MagicMock(),agent_tool_registry=tools)
    services.runtime_manager.shutdown.return_value = SimpleNamespace(completed=True)
    monkeypatch.setattr(DeepSeekKeyStore,"load",lambda self:KEY)
    entered = threading.Event()
    release = threading.Event()
    calls = []
    def send(request):
        calls.append(1)
        entered.set()
        assert release.wait(timeout=10), "test cancel was not signalled"
        return chat_response(request,"check_local_proxy",len(calls))
    model = mock_model(send)
    monkeypatch.setattr("app.api.routes.create_deepseek_model",lambda _:model)
    payload = {"question":"check","request_id":UUID}
    if mode == "legacy-close":
        payload = {"question":"check","api_key":KEY,"consent":True}
    try:
        with TestClient(create_app(services=services),base_url=ORIGIN,headers={"Origin":ORIGIN}) as client:
            assert client.post("/ai/diagnose/server/cancel",json={"request_id":UUID}).json() == {"cancelled":False}
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(client.post,"/ai/diagnose/server",json=payload)
                try:
                    assert entered.wait(timeout=8)
                    wrong_profile = client.post("/ai/diagnose/other/cancel",json={"request_id":UUID})
                    wrong_id = client.post("/ai/diagnose/server/cancel",json={"request_id":WRONG})
                    assert wrong_profile.json() == wrong_id.json() == {"cancelled":False}
                    malformed = client.post("/ai/diagnose/server/cancel",json={"request_id":"not-a-uuid"})
                    assert malformed.status_code == 422
                    assert client.post("/ai/diagnose/server",json=payload).status_code == 409
                    if mode == "uuid":
                        assert client.post("/ai/diagnose/server/cancel",json={"request_id":UUID}).json() == {"cancelled":True}
                    else:
                        assert cancel_active_diagnosis()
                    assert not future.done(), "in-flight HTTP remains pending until provider returns"
                finally:
                    release.set()
                reply = future.result(timeout=10)
            assert reply.status_code == 200
            assert reply.json()["error_code"] == "AGENT_DIAGNOSIS_CANCELLED" and reply.json()["diagnosis"] is None
            assert client.post("/ai/diagnose/server/cancel",json={"request_id":UUID}).json() == {"cancelled":False}
            assert not cancel_active_diagnosis()
    finally:
        model.root_client.close()
    assert calls == [1] and not executed
    services.runtime_manager.start.assert_not_called()


def test_cancel_before_model_does_not_dispatch():
    event = threading.Event(); event.set()
    tools, executed = registry(["check_local_proxy"])
    model = mock_model(lambda _: pytest.fail("model call after cancellation"))
    try:
        result = run_web_diagnostics(tools,model,"server","check",KEY,cancel_event=event)
    finally:
        model.root_client.close()
    assert result.error_code == "AGENT_DIAGNOSIS_CANCELLED"
    assert not executed
