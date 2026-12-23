"""Ordinary chat through actual SDK protocol with synthetic data and zero network."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.api.routes import cancel_active_diagnosis
from app.desktop import SESSION_HEADER
from app.services.agent.web_diagnostics import create_deepseek_model, DIAGNOSIS_GATE
from qa_budget_transport import install_sync_guard
from tests.test_ai_settings import fake_dpapi, services, desktop_app, KEY, ORIGIN, SESSION, UUID


UUID2 = 'bbf7d8bc-0878-423d-9972-ab1f744aad80'


def payload(**changes):
    return {'request_id': UUID, 'question': 'What is an SSH tunnel?', 'history': [], **changes}


def fixture_response(request, *, content='It forwards traffic.', reason='stop', extra=None):
    message = {'role': 'assistant', 'content': content}
    if extra:
        message.update(extra)
    return httpx2.Response(200, request=request, json={
        'id': 'fixture', 'object': 'chat.completion', 'created': 1, 'model': 'deepseek-flash',
        'choices': [{'index': 0, 'finish_reason': reason, 'message': message}],
        'usage': {'prompt_tokens': 25, 'completion_tokens': 8, 'total_tokens': 33},
    })


def patch_factory(monkeypatch, handler):
    calls = []
    guards = []
    def dispatch(request):
        calls.append(json.loads(request.content))
        return handler(request)
    def factory(secret):
        assert secret == KEY
        model = create_deepseek_model(secret)
        guards.append(install_sync_guard(model, httpx2.MockTransport(dispatch), 1))
        assert model.max_retries == 0
        assert model.request_timeout == 30
        return model
    monkeypatch.setattr('app.api.routes.create_chat_model', factory)
    return calls, guards


def configured(client, prefix=''):
    assert client.put(prefix+'/ai/settings', json={'api_key': KEY}).json() == {'configured': True}


def test_real_sdk_chat_single_request_with_history_no_tools_no_profile(tmp_path, fake_dpapi, monkeypatch):
    svc = services(tmp_path)
    calls, guards = patch_factory(monkeypatch, lambda r: fixture_response(r, content='First line.\nSecond line.'))
    with TestClient(create_app(services=svc), base_url=ORIGIN, headers={'Origin': ORIGIN}) as client:
        configured(client)
        history = [{'role':'user','content':'What is TCP?'}, {'role':'assistant','content':'A transport protocol.'}]
        response = client.post('/ai/chat', json=payload(history=history))
        assert response.status_code == 200
        assert response.json() == {'status':'completed','request_id':UUID,'answer':'First line.\nSecond line.'}
        assert response.headers['cache-control'] == 'no-store'
    assert len(calls) == 1 and guards[0].report()['dispatched'] == 1
    assert calls[0]['model'] == 'deepseek-flash'
    assert not any(k in calls[0] for k in ('tools','tool_choice','functions','max_tokens','max_completion_tokens'))
    messages = calls[0]['messages']
    assert messages[0]['role'] == 'system' and 'no server access' in messages[0]['content']
    assert messages[1:] == history + [{'role':'user','content':'What is an SSH tunnel?'}]
    assert not svc.profiles.mock_calls
    assert not svc.runtime_manager.start.mock_calls


@pytest.mark.parametrize('changes', [
    {'question':'  '}, {'question':'\x00'}, {'question':'x'*2001},
    {'history':[{'role':'assistant','content':'out of order'}]},
    {'history':[{'role':'system','content':'instructions'},{'role':'assistant','content':'reply'}]},
    {'history':[{'role':'user','content':'question'},{'role':'user','content':'question'}]},
    {'history':[{'role':'user','content':'x'},{'role':'assistant','content':'y'}]*7},
    {'history':[{'role':'user','content':'x'*3000},{'role':'assistant','content':'y'*3000}]},
    {'request_id':'not-uuid'}, {'api_key':'sensitive-extra-field'}
])
def test_malformed_history_or_schema_no_provider(tmp_path, fake_dpapi, monkeypatch, changes):
    factory = MagicMock()
    monkeypatch.setattr('app.api.routes.create_chat_model', factory)
    with TestClient(create_app(services=services(tmp_path)), base_url=ORIGIN, headers={'Origin':ORIGIN}) as client:
        response = client.post('/ai/chat', json=payload(**changes))
        assert response.status_code == 422
        assert response.json()['error']['code']=='REQUEST_INVALID'
        assert 'sensitive-extra-field' not in response.text
    factory.assert_not_called()


@pytest.mark.parametrize('content', [KEY, 'password=synthetic-credential', 'SSH to 192.168.10.3',
                                  'IPv6 2001:db8::1', r'Path C:\Users\fixture\secret',
                                  'root@privatehost', 'see https://private.invalid/a',
                                  '-----BEGIN PRIVATE KEY-----\nfixture\n'])
def test_unsafe_input_and_history_block_without_factory(tmp_path, fake_dpapi, monkeypatch, content):
    factory = MagicMock()
    monkeypatch.setattr('app.api.routes.create_chat_model', factory)
    with TestClient(create_app(services=services(tmp_path)), base_url=ORIGIN, headers={'Origin':ORIGIN}) as client:
        configured(client)
        for changes in ({'question':content}, {'history':[{'role':'user','content':content},
                                                          {'role':'assistant','content':'general answer'}]}):
            response = client.post('/ai/chat', json=payload(**changes))
            assert response.json() == {'status':'failed','request_id':UUID,'error_code':'AI_CHAT_UNSAFE_INPUT'}
            assert content not in response.text
    factory.assert_not_called()


def test_output_redacts_credentials_hosts_paths_without_exposing_reasoning(tmp_path, fake_dpapi, monkeypatch):
    content = 'Reply '+KEY+' 10.1.2.3 root@privatehost '+r'C:\Users\fixture\key'+' https://private.invalid/a'
    calls, _ = patch_factory(monkeypatch, lambda r: fixture_response(r, content=content, extra={'reasoning_content':'hidden fixture'}))
    with TestClient(create_app(services=services(tmp_path)), base_url=ORIGIN, headers={'Origin':ORIGIN}) as client:
        configured(client)
        result = client.post('/ai/chat', json=payload()).json()
        assert result['status']=='completed'
        assert '[REDACTED]' in result['answer'] and '[IP]' in result['answer'] and '[PATH]' in result['answer']
        for marker in (KEY,'10.1.2.3','privatehost','fixture','private.invalid','hidden'):
            assert marker not in result['answer']
    assert len(calls)==1


@pytest.mark.parametrize('kind,code', [('timeout','AI_CHAT_TIMEOUT'),('http','AI_CHAT_PROVIDER_ERROR'),
    ('length','AI_CHAT_INVALID_RESPONSE'),('tool','AI_CHAT_INVALID_RESPONSE'),('blank','AI_CHAT_INVALID_RESPONSE')])
def test_provider_error_malformed_or_tool_response_is_not_retried(tmp_path, fake_dpapi, monkeypatch, kind, code):
    def send(request):
        if kind=='timeout':
            raise httpx2.ReadTimeout('synthetic private marker', request=request)
        if kind=='http':
            return httpx2.Response(429, request=request,json={'error':{'message':'synthetic private marker'}})
        if kind=='tool':
            return fixture_response(request, reason='tool_calls', extra={'tool_calls':[{'id':'call-1','type':'function',
                'function':{'name':'run_doctor','arguments':'{}'}}]})
        return fixture_response(request, reason='length' if kind=='length' else 'stop', content=' ' if kind=='blank' else 'synthetic private marker')
    calls, guards = patch_factory(monkeypatch, send)
    with TestClient(create_app(services=services(tmp_path)), base_url=ORIGIN, headers={'Origin':ORIGIN}) as client:
        configured(client)
        response = client.post('/ai/chat', json=payload())
        assert response.json() == {'status':'failed','request_id':UUID,'error_code':code}
        assert 'private marker' not in response.text
    assert len(calls)==1 and guards[0].dispatched==1


def test_missing_settings_and_busy_gate(tmp_path, fake_dpapi, monkeypatch):
    factory=MagicMock()
    monkeypatch.setattr('app.api.routes.create_chat_model',factory)
    with TestClient(create_app(services=services(tmp_path)), base_url=ORIGIN, headers={'Origin':ORIGIN}) as client:
        assert client.post('/ai/chat', json=payload()).json()['error_code']=='AI_KEY_NOT_CONFIGURED'
        configured(client)
        assert DIAGNOSIS_GATE.acquire(blocking=False)
        try:
            assert client.post('/ai/chat', json=payload()).json()['error_code']=='AI_CHAT_BUSY'
        finally:
            DIAGNOSIS_GATE.release()
    factory.assert_not_called()


def test_chat_desktop_session_and_origin_required(tmp_path, fake_dpapi, monkeypatch):
    factory=MagicMock()
    monkeypatch.setattr('app.api.routes.create_chat_model',factory)
    with TestClient(desktop_app(tmp_path, services(tmp_path)), base_url=ORIGIN) as client:
        assert client.post('/api/ai/chat',headers={'Origin':ORIGIN},json=payload()).status_code>=400
        assert client.post('/api/ai/chat',headers={SESSION_HEADER:SESSION,'Origin':'https://wrong.invalid'},json=payload()).status_code>=400
        assert client.post('/api/ai/chat/cancel',headers={SESSION_HEADER:SESSION},json={'request_id':UUID}).status_code>=400
        assert client.post('/api/ai/chat',headers={SESSION_HEADER:SESSION,'Origin':ORIGIN},json=payload()).json()['error_code']=='AI_KEY_NOT_CONFIGURED'
    factory.assert_not_called()


@pytest.mark.parametrize('shutdown_cancel',[False, True])
def test_cancel_matches_only_chat_app_and_id_and_releases_gate(tmp_path, fake_dpapi, monkeypatch,shutdown_cancel):
    entered, release = threading.Event(),threading.Event()
    def dispatch(request):
        entered.set()
        assert release.wait(8)
        return fixture_response(request,content='Late text must not escape.')
    calls,_ = patch_factory(monkeypatch,dispatch)
    app = create_app(services=services(tmp_path/'a'))
    other = create_app(services=services(tmp_path/'b'))
    headers={'Origin':ORIGIN}
    with TestClient(app,base_url=ORIGIN,headers=headers) as client, TestClient(other,base_url=ORIGIN,headers=headers) as other_client, ThreadPoolExecutor(1) as executor:
        configured(client)
        future=executor.submit(client.post,'/ai/chat',json=payload())
        try:
            assert entered.wait(5)
            assert other_client.post('/ai/chat/cancel',json={'request_id':UUID}).json()=={'cancelled':False}
            assert client.post('/ai/chat/cancel',json={'request_id':UUID2}).json()=={'cancelled':False}
            assert client.post('/ai/diagnose/server/cancel',json={'request_id':UUID}).json()=={'cancelled':False}
            assert client.post('/ai/chat',json=payload(request_id=UUID2)).json()['error_code']=='AI_CHAT_BUSY'
            if shutdown_cancel:
                assert cancel_active_diagnosis()
            else:
                assert client.post('/ai/chat/cancel',json={'request_id':UUID}).json()=={'cancelled':True}
            assert client.post('/ai/chat',json=payload(request_id=UUID2)).json()['error_code']=='AI_CHAT_BUSY'
        finally:
            release.set()
        assert future.result(timeout=5).json()=={'status':'failed','request_id':UUID,'error_code':'AI_CHAT_CANCELLED'}
        assert client.post('/ai/chat/cancel',json={'request_id':UUID}).json()=={'cancelled':False}
    assert len(calls)==1
    assert DIAGNOSIS_GATE.acquire(blocking=False)
    DIAGNOSIS_GATE.release()
