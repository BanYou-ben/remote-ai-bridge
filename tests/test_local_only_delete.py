from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import threading
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.domain.errors import RABError
from app.domain.profile import Profile
from app.domain.supervisor import SupervisorState
from app.infrastructure.profile_store import ProfileStore
from app.infrastructure.ssh_key_store import SSHKeyStore
from app.services.profile_service import ProfileService
from app.services.runtime_manager import RuntimeManager
from tests.phase24_helpers import runtime_state
from tests.test_runtime_manager import FakeSupervisor
from tests.test_profile_service import managed_profile
from tests.test_setup_service import managed_setup_service
from tests.test_ssh_key_store import RecordingRunner


def fixture(tmp_path, profile=None, *, terminal=None):
    store = ProfileStore(tmp_path)
    tunnel = MagicMock()
    profiles = ProfileService(store, tunnel)
    profiles.create(profile or Profile(1, 'server', 'fixture'))
    workers = []

    def factory(name):
        worker = FakeSupervisor(name, terminal=terminal)
        workers.append(worker)
        return worker

    manager = RuntimeManager(profiles, store, MagicMock(), tunnel, supervisor_factory=factory)
    return store, profiles, manager, workers, tunnel


def test_local_only_managed_delete_preserves_artifacts_and_readd_with_fresh_key(tmp_path):
    store, profiles, manager, workers, tunnel = fixture(tmp_path, managed_profile())
    keys = SSHKeyStore(tmp_path, RecordingRunner(), ssh_keygen='ssh-keygen.exe')
    old_pair = keys.ensure_key()
    original = replace(managed_profile(), key_id=old_pair.key_id)
    store.update_profile(original)
    artifacts = [Path(old_pair.private_key_path), Path(old_pair.public_key_path),
                 tmp_path / 'ssh' / 'known_hosts', tmp_path / 'ssh' / 'empty_config',
                 tmp_path / 'remote-authorized-keys-fixture']
    for path in artifacts[2:]:
        path.write_bytes(b'only synthetic artifact')
    before = {path: path.read_bytes() for path in artifacts}
    manager.start('server')
    assert workers[0].started.wait(1)
    assert manager.stop('server').worker_exited
    result = profiles.delete('server', local_only=True)
    assert result.local_only and result.credentials_retained
    assert not result.stopped_owned_process and not result.removed_stale_runtime
    assert not profiles.list() and manager.list_status() == ()
    assert all(path.read_bytes() == data for path, data in before.items())
    assert not tunnel.mock_calls

    # Same real setup and key-store code; fake SSH adapter and keygen runner.
    service, _, _, adapter, _, _, _ = managed_setup_service(profiles=profiles)
    service.ssh_keys = keys
    new = service.setup_managed_profile('server', 'server.example', 'tester',
                                        'synthetic-password', selected_local_proxy_port=7897)
    assert new.key_id != old_pair.key_id
    assert keys.load(old_pair.key_id).public_key == old_pair.public_key
    assert adapter.install_calls == [keys.load(new.key_id).public_key]
    assert all(path.read_bytes() == data for path, data in before.items())
    assert manager.status('server').state is SupervisorState.UNSUPERVISED
    manager.start('server')
    try:
        assert workers[1].started.wait(1)
    finally:
        manager.stop('server')
    assert len(workers) == 2 and not tunnel.mock_calls


@pytest.mark.parametrize('managed', [False, True])
def test_local_only_refuses_active_worker_even_without_persisted_runtime(tmp_path, managed):
    store, profiles, manager, workers, tunnel = fixture(tmp_path, managed_profile() if managed else None)
    manager.start('server')
    try:
        assert workers[0].started.wait(1)
        with pytest.raises(RABError) as exc:
            profiles.delete('server', local_only=True)
        assert exc.value.code == 'PROFILE_BUSY'
        assert store.profile_exists('server')
        assert manager.status('server').state is SupervisorState.READY
        assert not tunnel.mock_calls
    finally:
        manager.stop('server')


@pytest.mark.parametrize('metadata', ['valid', 'corrupt', 'unreadable'])
def test_local_only_refuses_all_runtime_evidence_without_probing(tmp_path, metadata, monkeypatch):
    store, profiles, manager, _, tunnel = fixture(tmp_path, managed_profile())
    state = runtime_state()
    store.save_runtime(state)
    path = store.runtime_dir / 'server.json'
    if metadata == 'corrupt':
        path.write_bytes(b'{corrupt metadata')
    elif metadata == 'unreadable':
        def denied(_):
            raise PermissionError('synthetic stat failure')
        monkeypatch.setattr(store, 'runtime_evidence_exists', denied)
    prior = path.read_bytes()
    with pytest.raises(RABError) as exc:
        profiles.delete('server', local_only=True)
    assert exc.value.code == 'PROFILE_DELETE_RUNTIME_REMAINS'
    assert store.profile_exists('server')
    assert path.read_bytes() == prior
    assert not tunnel.mock_calls


@pytest.mark.parametrize('change', [{'pid': 51}, {'tunnel_id': 'unresolved'}, {'error_code': 'PROCESS_STOP_TIMEOUT'}])
def test_local_only_refuses_unresolved_finished_worker_snapshot(tmp_path, change):
    store, profiles, manager, workers, tunnel = fixture(tmp_path)
    manager.start('server')
    assert workers[0].started.wait(1)
    manager.stop('server')
    worker = workers[0]
    worker._snapshot = replace(worker.snapshot(), **change)
    with pytest.raises(RABError) as exc:
        profiles.delete('server', local_only=True)
    assert exc.value.code == 'PROFILE_BUSY'
    assert profiles.get('server').name == 'server'
    assert not tunnel.mock_calls


def test_local_only_delete_blocks_concurrent_start_and_independent_recreate(tmp_path):
    store, profiles, manager, workers, tunnel = fixture(tmp_path)
    original = store.delete_profile
    entered, release = threading.Event(), threading.Event()
    exceptions = []

    def slow_delete(name):
        entered.set()
        assert release.wait(5)
        original(name)

    def delete():
        try:
            profiles.delete('server', local_only=True)
        except BaseException as e:
            exceptions.append(e)

    store.delete_profile = slow_delete
    t = threading.Thread(target=delete)
    t.start()
    try:
        assert entered.wait(5)
        with pytest.raises(RABError) as exc:
            manager.start('server')
        assert exc.value.code == 'PROFILE_BUSY'
        independent = ProfileService(ProfileStore(tmp_path), MagicMock())
        with pytest.raises(RABError) as exc:
            independent.create(Profile(1, 'server', 'new-fixture'))
        assert exc.value.code == 'PROFILE_BUSY'
        assert workers == []
    finally:
        release.set()
        t.join(5)
    assert not t.is_alive() and not exceptions
    profiles.create(Profile(1, 'server', 'new-fixture'))
    assert manager.status('server').state is SupervisorState.UNSUPERVISED
    assert not tunnel.mock_calls


def test_local_only_api_requires_origin_and_has_explicit_credentials_retained(tmp_path):
    store, profiles, manager, _, tunnel = fixture(tmp_path, managed_profile())
    app = create_app(services=SimpleNamespace(profiles=profiles, runtime_manager=manager))
    url = 'http://127.0.0.1:8000'
    with TestClient(app, base_url=url) as client:
        path = '/profiles/server?local_only=true'
        for invalid_headers in ({}, {'Origin': 'https://example.test'}):
            denied = client.delete(path, headers=invalid_headers)
            assert denied.status_code == 400
            assert denied.json()['error']['code'] == 'AI_ORIGIN_UNSAFE'
        assert store.profile_exists('server')
        # Legacy default still refuses managed credential cleanup.
        assert client.delete('/profiles/server').json()['error']['code'] == 'MANAGED_PROFILE_CREDENTIAL_CLEANUP_REQUIRED'
        headers = {'Origin': url, 'Sec-Fetch-Site': 'same-origin'}
        removed = client.delete(path, headers=headers)
        assert removed.status_code == 200
        assert removed.json() == {'name': 'server', 'stopped_owned_process': False,
                                  'removed_stale_runtime': False, 'local_only': True,
                                  'credentials_retained': True}
        assert client.get('/runtime').json() == []
        assert client.get('/runtime/server').status_code == 404
        assert client.delete(path, headers=headers).status_code == 404
        assert not tunnel.mock_calls
