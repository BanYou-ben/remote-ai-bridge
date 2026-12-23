from unittest.mock import MagicMock
import pytest
from app.domain.errors import RABError
from app.domain.profile import Profile
from app.domain.supervisor import SupervisorState
from app.infrastructure.profile_store import ProfileStore
from app.services.profile_service import ProfileService
from app.services.runtime_manager import RuntimeManager
from tests.test_runtime_manager import FakeSupervisor

def test_deleted_stopped_profile_does_not_appear_in_runtime(tmp_path):
    store = ProfileStore(tmp_path)
    tunnel = MagicMock()
    profiles = ProfileService(store,tunnel)
    profiles.create(Profile(1,'alpha','alpha-fixture'))
    worker = FakeSupervisor('alpha')
    manager = RuntimeManager(profiles,store,MagicMock(),tunnel,supervisor_factory=lambda _:worker)
    manager.start('alpha')
    assert worker.started.wait(0.5)
    result=manager.stop('alpha')
    assert result.worker_exited and result.snapshot.state is SupervisorState.STOPPED
    assert store.load_runtime('alpha') is None
    profiles.delete('alpha')
    assert profiles.list()==[]
    rows=manager.list_status()
    assert rows==()
    with pytest.raises(RABError) as exc: manager.status('alpha')
    assert exc.value.code=='PROFILE_NOT_FOUND'

def _fixture(tmp_path, *, terminal=None):
    store = ProfileStore(tmp_path)
    tunnel = MagicMock()
    profiles = ProfileService(store, tunnel)
    profiles.create(Profile(1, 'alpha', 'alpha-fixture'))
    workers = []

    def factory(name):
        worker = FakeSupervisor(name, terminal=terminal)
        workers.append(worker)
        return worker

    manager = RuntimeManager(profiles, store, MagicMock(), tunnel, supervisor_factory=factory)
    return store, profiles, manager, workers, tunnel


def test_recreate_same_name_does_not_inherit_terminal_snapshot(tmp_path):
    store, profiles, manager, workers, tunnel = _fixture(tmp_path)
    manager.start('alpha')
    assert workers[0].started.wait(0.5)
    assert manager.stop('alpha').worker_exited
    profiles.delete('alpha')
    profiles.create(Profile(1, 'alpha', 'new-fixture'))
    snapshot = manager.status('alpha')
    assert snapshot.state is SupervisorState.UNSUPERVISED
    assert not snapshot.runtime_present and snapshot.pid is None
    manager.start('alpha')
    try:
        assert len(workers) == 2
        assert workers[1].started.wait(0.5)
    finally:
        manager.stop('alpha')
    tunnel.disconnect.assert_not_called()


def test_active_worker_prevents_delete_even_before_store_lock(tmp_path):
    store, profiles, manager, workers, tunnel = _fixture(tmp_path)
    manager.start('alpha')
    try:
        assert workers[0].started.wait(0.5)
        with pytest.raises(RABError) as exc:
            profiles.delete('alpha')
        assert exc.value.code == 'PROFILE_BUSY'
        assert profiles.get('alpha').name == 'alpha'
        assert manager.status('alpha').state is SupervisorState.READY
        tunnel.disconnect.assert_not_called()
    finally:
        manager.stop('alpha')


def test_failed_worker_retains_runtime_and_refuses_profile_delete(tmp_path):
    from tests.phase24_helpers import runtime_state
    store, profiles, manager, workers, tunnel = _fixture(tmp_path, terminal=SupervisorState.FAILED)
    evidence = runtime_state(profile_name='alpha')
    store.save_runtime(evidence)
    manager.start('alpha')
    assert manager.wait('alpha', 0.5).state is SupervisorState.FAILED
    with pytest.raises(RABError) as exc:
        profiles.delete('alpha')
    assert exc.value.code == 'PROFILE_BUSY'
    assert store.load_runtime('alpha') == evidence
    assert profiles.get('alpha').name == 'alpha'
    assert manager.list_status()[0].state is SupervisorState.FAILED
    tunnel.disconnect.assert_not_called()


def test_external_delete_prunes_only_stopped_without_evidence(tmp_path):
    store, profiles, manager, workers, tunnel = _fixture(tmp_path)
    manager.start('alpha')
    assert workers[0].started.wait(0.5)
    assert manager.stop('alpha').worker_exited
    store.delete_profile('alpha')  # independent process, no lifecycle callback
    assert manager.list_status() == ()
    with pytest.raises(RABError) as exc:
        manager.status('alpha')
    assert exc.value.code == 'PROFILE_NOT_FOUND'


def test_api_delete_and_runtime_list_and_recreate(tmp_path):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app.api.app import create_app
    store, profiles, manager, workers, _ = _fixture(tmp_path)
    manager.start('alpha')
    assert workers[0].started.wait(0.5)
    assert manager.stop('alpha').worker_exited
    with TestClient(create_app(services=SimpleNamespace(profiles=profiles, runtime_manager=manager))) as client:
        assert client.delete('/profiles/alpha').status_code == 200
        assert client.get('/runtime').json() == []
        missing = client.get('/runtime/alpha')
        assert missing.status_code == 404
        assert missing.json()['error']['code'] == 'PROFILE_NOT_FOUND'
        profiles.create(Profile(1, 'alpha', 'new-fixture'))
        assert client.get('/runtime/alpha').json()['state'] == 'UNSUPERVISED'


def test_start_cannot_race_with_profile_delete(tmp_path):
    import threading
    store, profiles, manager, workers, tunnel = _fixture(tmp_path)
    original = store.delete_profile
    entered, release = threading.Event(), threading.Event()
    errors = []

    def slow_delete(name):
        entered.set()
        assert release.wait(5)
        original(name)

    def delete():
        try:
            profiles.delete('alpha')
        except BaseException as exc:
            errors.append(exc)

    store.delete_profile = slow_delete
    thread = threading.Thread(target=delete)
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(RABError) as exc:
            manager.start('alpha')
        assert exc.value.code == 'PROFILE_BUSY'
        assert workers == []
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert not errors
    assert manager.list_status() == ()
def test_external_missing_profile_retains_unresolved_worker(tmp_path):
    from tests.phase24_helpers import runtime_state
    store, profiles, manager, workers, _ = _fixture(tmp_path, terminal=SupervisorState.FAILED)
    evidence = runtime_state(profile_name='alpha')
    store.save_runtime(evidence)
    manager.start('alpha')
    assert manager.wait('alpha', 0.5).state is SupervisorState.FAILED
    store.delete_profile('alpha')
    assert manager.list_status()[0].state is SupervisorState.FAILED
    assert manager.status('alpha').state is SupervisorState.FAILED
    assert store.load_runtime('alpha') == evidence


def test_failed_profile_delete_preserves_worker_and_allows_retry(tmp_path):
    store, profiles, manager, workers, _ = _fixture(tmp_path)
    manager.start('alpha')
    assert workers[0].started.wait(0.5)
    assert manager.stop('alpha').worker_exited
    delete = store.delete_profile

    def fail(name):
        raise OSError('simulated disk failure')

    store.delete_profile = fail
    with pytest.raises(OSError):
        profiles.delete('alpha')
    assert profiles.get('alpha').name == 'alpha'
    assert manager.status('alpha').state is SupervisorState.STOPPED
    store.delete_profile = delete
    profiles.delete('alpha')
    assert manager.list_status() == ()