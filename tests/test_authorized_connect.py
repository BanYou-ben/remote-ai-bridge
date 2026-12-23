from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.domain.errors import RABError
from app.domain.health import CheckStatus
from app.domain.supervisor import SupervisorState
from app.services.authorized_connect import AuthorizedConnect


def setup_service():
    profiles, runtime, doctor = MagicMock(), MagicMock(), MagicMock()
    entries = [SimpleNamespace(name='server', ssh_target='server.example', remote_port=17890),
               SimpleNamespace(name='server-test', ssh_target='test.example', remote_port=17891)]
    profiles.list.return_value = entries
    profiles.get.side_effect = lambda name: next(item for item in entries if item.name == name)
    runtime.start.return_value = SimpleNamespace(state=SupervisorState.STARTING)
    runtime.status.return_value = SimpleNamespace(state=SupervisorState.READY, process_alive=True)
    check = SimpleNamespace(status=CheckStatus.PASS)
    doctor.run.return_value = SimpleNamespace(local=SimpleNamespace(tcp=check, handshake=check, endpoint=check),
        ssh=check, tunnel=check, remote_listener=check, remote_endpoint=check)
    return AuthorizedConnect(profiles, runtime, doctor), profiles, runtime, doctor


def test_exact_profile_and_one_time_confirmation():
    service, _, runtime, _ = setup_service()
    plan = service.prepare('请连接 server-test')
    runtime.start.assert_not_called()
    assert plan['profile_name'] == 'server-test'
    result = service.confirm(plan['confirmation_token'], True)
    assert result['status'] == 'initiated'
    runtime.start.assert_called_once_with('server-test', expected_profile=service.profiles.get('server-test'))
    with pytest.raises(RABError): service.confirm(plan['confirmation_token'], True)


def test_failed_runtime_start_is_not_reported_as_initiated():
    service, _, runtime, _ = setup_service()
    runtime.start.return_value = SimpleNamespace(state=SupervisorState.FAILED)
    plan = service.prepare('连接 server')
    assert service.confirm(plan['confirmation_token'], True)['status'] == 'failed'


@pytest.mark.parametrize('text', ['不要连接 server', '连接 server-test; rm -rf /', '连接 server extra', '连接 missing'])
def test_invalid_requests_never_start(text):
    service, _, runtime, _ = setup_service()
    with pytest.raises(RABError): service.prepare(text)
    runtime.start.assert_not_called()


def test_rejection_and_expiry_do_not_start():
    service, _, runtime, _ = setup_service()
    now = [1.0]
    service.clock = lambda: now[0]
    first = service.prepare('连接 server')
    with pytest.raises(RABError): service.confirm(first['confirmation_token'], False)
    second = service.prepare('连接 server')
    now[0] = 62.0
    with pytest.raises(RABError): service.confirm(second['confirmation_token'], True)
    runtime.start.assert_not_called()


def test_changed_profile_requires_new_confirmation():
    service, profiles, runtime, _ = setup_service()
    plan = service.prepare('连接 server')
    profiles.get.side_effect = None
    profiles.get.return_value = SimpleNamespace(name='server', ssh_target='different', remote_port=17890)
    with pytest.raises(RABError) as error:
        service.confirm(plan['confirmation_token'], True)
    assert error.value.code == 'CONNECT_PROFILE_CHANGED'
    runtime.start.assert_not_called()


def test_supervisor_rechecks_confirmed_profile_after_acquiring_lock(tmp_path):
    import threading
    from app.domain.profile import Profile
    from app.infrastructure.profile_store import ProfileStore
    from app.services.tunnel_supervisor import TunnelSupervisor
    store = ProfileStore(tmp_path)
    store.save_profile(Profile(1, 'server', 'changed-target'))
    local, tunnel = MagicMock(), MagicMock()
    supervisor = TunnelSupervisor('server', store, local, tunnel)
    supervisor.expected_profile = Profile(1, 'server', 'confirmed-target')
    result = supervisor.run(threading.Event())
    assert result.state is SupervisorState.FAILED
    assert result.error_code == 'CONNECT_PROFILE_CHANGED'
    tunnel.acquire.assert_not_called()


def test_success_needs_ready_process_and_all_checks():
    service, _, runtime, doctor = setup_service()
    assert service.verify('server')['status'] == 'connected'
    doctor.run.return_value.remote_endpoint = SimpleNamespace(status=CheckStatus.FAIL)
    assert service.verify('server')['status'] == 'not_confirmed'
    runtime.status.return_value = SimpleNamespace(state=SupervisorState.CONNECTING, process_alive=True)
    doctor.reset_mock()
    assert service.verify('server')['status'] == 'not_confirmed'
    doctor.run.assert_not_called()


def test_postcheck_runtime_race_is_not_success():
    service, _, runtime, _ = setup_service()
    runtime.status.side_effect = [SimpleNamespace(state=SupervisorState.READY, process_alive=True),
                                  SimpleNamespace(state=SupervisorState.STOPPED, process_alive=False)]
    assert service.verify('server')['status'] == 'not_confirmed'


def test_http_requires_local_origin_and_confirmation():
    service, profiles, runtime, doctor = setup_service()
    services = SimpleNamespace(profiles=profiles, runtime_manager=runtime, doctor=doctor)
    runtime.shutdown.return_value = SimpleNamespace(completed=True)
    with TestClient(create_app(services=services), base_url='http://127.0.0.1:8000') as client:
        assert client.post('/assistant/connect/prepare', json={'text':'连接 server'}, headers={'origin':'https://evil.example'}).status_code == 400
        plan = client.post('/assistant/connect/prepare', json={'text':'连接 server'}).json()
        runtime.start.assert_not_called()
        assert client.post('/assistant/connect/confirm', json={'confirmation_token':plan['confirmation_token'], 'accepted':True}).json()['status'] == 'initiated'
        assert client.post('/assistant/connect/server/verify').json()['status'] == 'connected'
        assert client.post('/assistant/connect/confirm', json={'confirmation_token':plan['confirmation_token'], 'accepted':True}).status_code == 400
