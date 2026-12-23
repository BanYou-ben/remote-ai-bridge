"""R9 repair acceptance with local stores and synthetic supervisors."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.desktop import SESSION_HEADER, create_desktop_app
from app.domain.errors import RABError
from app.domain.health import CheckResult, CheckStatus
from app.domain.profile import Profile
from app.domain.supervisor import SupervisorSnapshot, SupervisorState, utc_now
from app.infrastructure.profile_store import ProfileStore
from app.services.authorized_repair import AuthorizedRepair
from app.services.doctor import DoctorService
from app.services.local_proxy import LocalProxyReport
from app.services.profile_service import ProfileService
from app.services.runtime_manager import RuntimeManager
from tests.phase24_helpers import runtime_state

ORIGIN = "http://127.0.0.1:52529"
PASS = CheckStatus.PASS
FAIL = CheckStatus.FAIL
SKIP = CheckStatus.SKIP


def check(status=PASS, code=None):
    return CheckResult("fixture", status, "PRIVATE FIXTURE DETAILS", code)


def healthy():
    return LocalProxyReport(check(), check(), check())


def unhealthy():
    return LocalProxyReport(check(FAIL, "LOCAL_PROXY_REFUSED"), check(SKIP), check(SKIP))


class SyntheticSupervisor:
    def __init__(self, name, store, gate):
        self.name = name
        self.store = store
        self.expected_profile = None
        self.gate = gate
        self.started = threading.Event()
        self.ready = threading.Event()
        self._snapshot = SupervisorSnapshot(name, SupervisorState.STARTING, utc_now())
        self.run_calls = 0

    def snapshot(self):
        return self._snapshot

    def run(self, stop_event):
        self.run_calls += 1
        self.started.set()
        with self.store.supervisor_lock(self.name):
            profile = self.store.load_profile(self.name)
            assert profile == self.expected_profile
            self._snapshot = SupervisorSnapshot(self.name, SupervisorState.CONNECTING, utc_now())
            while not self.gate.wait(.01):
                if stop_event.is_set():
                    self._snapshot = SupervisorSnapshot(self.name, SupervisorState.STOPPED, utc_now())
                    return self._snapshot
            if not stop_event.is_set():
                state = replace(runtime_state(profile_name=self.name), remote_port=profile.remote_port)
                self.store.save_runtime(state)
                self._snapshot = SupervisorSnapshot(self.name, SupervisorState.READY, utc_now(),
                    pid=state.pid,tunnel_id=state.tunnel_id,remote_port=state.remote_port,
                    runtime_present=True,process_alive=True)
                self.ready.set()
                stop_event.wait(10)
                self.store.clear_runtime(self.name)
            self._snapshot = SupervisorSnapshot(self.name, SupervisorState.STOPPED, utc_now())
            return self._snapshot

    def fail_unexpected(self, exc):
        self._snapshot = SupervisorSnapshot(self.name, SupervisorState.FAILED, utc_now(), error_code="SUPERVISOR_FAILED")


@pytest.fixture
def env(tmp_path):
    store = ProfileStore(tmp_path / "fixture-store")
    tunnel = MagicMock()
    tunnel.inspector.matches.return_value = True
    tunnel.process_check.side_effect = lambda name: check() if store.load_runtime(name) is not None else check(FAIL, "NO_RUNTIME_STATE")
    profiles = ProfileService(store, tunnel)
    for name in ("alpha", "beta"):
        profiles.create(Profile(1, name, name+"-fixture"))
    local = MagicMock()
    ports = {7897: healthy(), 7890: healthy(), 10809: unhealthy()}
    local.inspect.side_effect = lambda profile: ports.get(profile.local_proxy_port, unhealthy())
    ssh = MagicMock()
    ssh.check.return_value = check()
    remote = MagicMock()
    remote.check_listener.return_value = check()
    remote.check_endpoint.return_value = check()
    doctor = DoctorService(local, ssh, tunnel, remote)
    workers = []
    gate = threading.Event()
    gate.set()
    def factory(name):
        item = SyntheticSupervisor(name, store, gate)
        workers.append(item)
        return item
    runtime = RuntimeManager(profiles, store, local, tunnel, supervisor_factory=factory)
    now = [0.]
    repairs = AuthorizedRepair(runtime, doctor, local, clock=lambda: now[0])
    fixture = SimpleNamespace(store=store,profiles=profiles,local_proxy=local,ports=ports,
        tunnel=tunnel,remote=remote,ssh=ssh,doctor=doctor,runtime=runtime,workers=workers,gate=gate,repairs=repairs,now=now)
    try:
        yield fixture
    finally:
        gate.set()
        runtime.shutdown()


def prepare(env, action="retry_connection", port=None, name="alpha"):
    return env.repairs.prepare(name, action, port)


def confirm(env, plan, name="alpha"):
    return env.repairs.confirm(name, plan["confirmation_token"], True)


def ready(env):
    assert env.workers[-1].ready.wait(2)


def test_retry_prepare_read_only_confirm_once_and_independent_seven_checks(env):
    initial = env.profiles.get("alpha")
    plan = prepare(env)
    assert plan["old_local_proxy_port"] == plan["new_local_proxy_port"] == initial.local_proxy_port
    assert plan["expires_in_seconds"] == 60 and len(plan["evidence"]) == 7
    assert not env.workers and env.store.load_runtime("alpha") is None
    assert "PRIVATE" not in str(plan)
    env.remote.check_listener.assert_not_called()
    env.remote.check_endpoint.assert_not_called()
    started = confirm(env,plan)
    assert started["status"] == "initiated" and started["verification_token"]
    assert env.profiles.get("alpha") == initial
    ready(env)
    result = env.repairs.verify("alpha",started["verification_token"])
    assert result["status"] == "verified" and len(result["evidence"]) == 7
    assert all(item["status"] == "PASS" for item in result["evidence"])
    env.remote.check_listener.assert_called_once()
    env.remote.check_endpoint.assert_called_once()
    assert len(env.workers) == 1 and env.workers[0].run_calls == 1
    env.tunnel.disconnect.assert_not_called()
    with pytest.raises(RABError,match="invalid"):
        confirm(env,plan)


def test_explicit_candidate_port_changes_only_local_port_after_confirmation(env):
    env.ports[7897] = unhealthy()
    original = env.profiles.get("alpha")
    plan = prepare(env,"replace_local_proxy_port",7890)
    assert plan["old_local_proxy_port"] == 7897 and plan["new_local_proxy_port"] == 7890
    assert len(plan["candidate_evidence"]) == 3 and all(x["status"]=="PASS" for x in plan["candidate_evidence"])
    assert env.profiles.get("alpha") == original
    assert not env.workers
    result = confirm(env,plan)
    assert result["status"] == "initiated"
    ready(env)
    assert env.profiles.get("alpha") == replace(original,local_proxy_port=7890)
    assert env.workers[0].expected_profile == replace(original,local_proxy_port=7890)
    assert env.workers[0].expected_no_runtime is True
    assert env.profiles.get("beta").local_proxy_port == 7897


@pytest.mark.parametrize("port", [None, False, 0, 65536, 7897, 10809])
def test_replacement_unsafe_candidate_never_changes_profile(env,port):
    env.ports[7897]=unhealthy()
    before=env.profiles.get("alpha")
    with pytest.raises(RABError):
        prepare(env,"replace_local_proxy_port",port)
    assert env.profiles.get("alpha")==before and not env.workers


def test_old_proxy_healthy_or_candidate_deteriorated_disallows_replace(env):
    with pytest.raises(RABError): prepare(env,"replace_local_proxy_port",7890)
    env.ports[7897]=unhealthy()
    plan=prepare(env,"replace_local_proxy_port",7890)
    env.ports[7890]=unhealthy()
    with pytest.raises(RABError) as exc: confirm(env,plan)
    assert exc.value.code=="REPAIR_CANDIDATE_UNHEALTHY"
    assert env.profiles.get("alpha").local_proxy_port==7897 and not env.workers


def test_retry_requires_actual_healthy_proxy_and_ssh(env):
    env.ports[7897]=unhealthy()
    with pytest.raises(RABError):prepare(env)
    env.ports[7897]=healthy()
    env.ssh.check.return_value=check(FAIL,"SSH_CONFIG_INVALID")
    with pytest.raises(RABError):prepare(env)
    assert not env.workers


def test_token_profile_scope_cancel_and_expiry(env):
    plan=prepare(env)
    with pytest.raises(RABError):confirm(env,plan,"beta")
    assert env.repairs.confirm("alpha",plan["confirmation_token"],False)["status"]=="cancelled"
    with pytest.raises(RABError):confirm(env,plan)
    second=prepare(env)
    env.now[0]=61
    with pytest.raises(RABError):confirm(env,second)
    assert not env.workers


def test_expiry_during_revalidation_never_commits(env):
    plan=prepare(env)
    def slow(_):
        env.now[0]=61
        return healthy()
    env.local_proxy.inspect.side_effect=slow
    with pytest.raises(RABError) as exc:confirm(env,plan)
    assert exc.value.code=="REPAIR_CONFIRMATION_INVALID"
    assert not env.workers


def test_changed_profile_cas_and_same_name_recreation_rejected(env):
    plan=prepare(env)
    env.profiles.update("alpha",{"auto_reconnect":False})
    env.local_proxy.inspect.reset_mock()
    with pytest.raises(RABError) as exc:confirm(env,plan)
    assert exc.value.code=="REPAIR_EVIDENCE_CHANGED"
    env.local_proxy.inspect.assert_not_called()
    plan=prepare(env)
    profile=env.profiles.get("alpha")
    env.profiles.delete("alpha");env.profiles.create(profile)
    with pytest.raises(RABError) as exc:confirm(env,plan)
    assert exc.value.code=="REPAIR_EVIDENCE_CHANGED"
    assert not env.workers


def test_profile_cas_checks_in_store_lock(env):
    before=env.profiles.get("alpha")
    env.profiles.update("alpha",{"remote_port":17891})
    with pytest.raises(RABError) as exc:
        env.profiles.update("alpha",{"local_proxy_port":7890},expected_profile=before)
    assert exc.value.code=="REPAIR_EVIDENCE_CHANGED"
    assert env.profiles.get("alpha").remote_port==17891


def test_generation_change_cancelled_plan_does_not_reconnect(env):
    plan=prepare(env)
    env.runtime.start("alpha",expected_profile=env.profiles.get("alpha"))
    ready(env)
    assert env.runtime.stop("alpha").worker_exited
    with pytest.raises(RABError) as exc:confirm(env,plan)
    assert exc.value.code=="REPAIR_EVIDENCE_CHANGED"
    assert len(env.workers)==1


def test_unknown_runtime_or_active_worker_no_probe_or_mutation(env):
    env.store.save_runtime(runtime_state(profile_name="alpha"))
    with pytest.raises(RABError) as exc:prepare(env)
    assert exc.value.code=="REPAIR_PROFILE_BUSY"
    env.local_proxy.inspect.assert_not_called()
    env.remote.check_listener.assert_not_called()
    env.tunnel.disconnect.assert_not_called()
    env.store.clear_runtime("alpha")
    env.runtime.start("alpha",expected_profile=env.profiles.get("alpha"));ready(env)
    with pytest.raises(RABError):prepare(env)
    env.local_proxy.inspect.assert_not_called()


def test_remote_conflict_exposes_manual_port_but_no_candidate_mutation(env,monkeypatch):
    monkeypatch.setattr(env.runtime,"status",lambda name:SupervisorSnapshot(
        name,SupervisorState.FAILED,utc_now(),error_code="REMOTE_PORT_CONFLICT",suggested_port=17900,supervised=False))
    with pytest.raises(RABError) as exc:prepare(env)
    assert exc.value.details["suggested_remote_port"]==17900
    assert env.profiles.get("alpha").remote_port==17890
    env.local_proxy.inspect.assert_not_called()


def test_per_profile_reservation_blocks_same_profile_not_other_profiles(env):
    entered,release=threading.Event(),threading.Event()
    def slow(profile):
        if profile.name=="alpha":
            entered.set();assert release.wait(5)
        return healthy()
    env.local_proxy.inspect.side_effect=slow
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(prepare,env)
        try:
            assert entered.wait(2)
            with pytest.raises(RABError):env.runtime.start("alpha")
            with pytest.raises(RABError):env.runtime.stop("alpha")
            with pytest.raises(RABError):env.profiles.delete("alpha")
            env.runtime.start("beta",expected_profile=env.profiles.get("beta"))
            ready(env)
            assert env.runtime.stop("beta").worker_exited
        finally:
            release.set()
        assert future.result(timeout=5)["profile_name"]=="alpha"
    assert [w.name for w in env.workers]==["beta"]


def test_partial_commit_returns_unknown_never_automatically_retries(env,monkeypatch):
    env.ports[7897]=unhealthy()
    plan=prepare(env,"replace_local_proxy_port",7890)
    monkeypatch.setattr(env.runtime,"start",MagicMock(side_effect=RuntimeError("fixture start failure")))
    result=confirm(env,plan)
    assert result=={"profile_name":"alpha","status":"unknown"}
    assert env.profiles.get("alpha").local_proxy_port==7890
    env.runtime.start.assert_called_once()
    with pytest.raises(RABError):confirm(env,plan)


def test_verify_pending_then_ready_and_reject_wrong_profile(env):
    env.gate.clear()
    result=confirm(env,prepare(env))
    token=result["verification_token"]
    assert env.workers[-1].started.wait(2)
    with pytest.raises(RABError):env.repairs.verify("beta",token)
    assert env.repairs.verify("alpha",token)["status"]=="pending"
    env.gate.set();ready(env)
    assert env.repairs.verify("alpha",token)["status"]=="verified"
    with pytest.raises(RABError):env.repairs.verify("alpha",token)


def test_verify_cannot_claim_success_if_remote_check_fails(env):
    result=confirm(env,prepare(env));ready(env)
    env.remote.check_endpoint.return_value=check(FAIL,"REMOTE_ENDPOINT_TIMEOUT")
    assert env.repairs.verify("alpha",result["verification_token"])["status"]=="failed"


def test_verify_identity_changed_during_doctor_is_unknown(env):
    result=confirm(env,prepare(env));ready(env)
    def change(_):
        state=env.store.load_runtime("alpha")
        env.store.save_runtime(replace(state,tunnel_id="different-identity"))
        return check()
    env.remote.check_endpoint.side_effect=change
    verified=env.repairs.verify("alpha",result["verification_token"])
    assert verified["status"]=="unknown" and verified["evidence"]==[]


def test_verify_expired_token_no_probe(env):
    result=confirm(env,prepare(env));ready(env)
    env.now[0]=601
    with pytest.raises(RABError):env.repairs.verify("alpha",result["verification_token"])
    env.remote.check_listener.assert_not_called()


@pytest.mark.parametrize("desktop",[False,True])
def test_real_routes_hold_confirmation_boundary_and_origin(env,tmp_path,desktop):
    services=SimpleNamespace(profiles=env.profiles,runtime_manager=env.runtime,doctor=env.doctor,local_proxy=env.local_proxy)
    if desktop:
        dist=tmp_path/"dist";dist.mkdir();(dist/"index.html").write_text("fixture")
        app=create_desktop_app(dist,52529,"fixture-session",services=services)
        prefix="/api";headers={SESSION_HEADER:"fixture-session","Origin":ORIGIN}
    else:
        app=create_app(services=services)
        prefix="";headers={"Origin":ORIGIN}
    with TestClient(app,base_url=ORIGIN,headers=headers) as client:
        path=prefix+"/repair/alpha/"
        assert client.post(path+"prepare",json={"action":"retry_connection"},headers={"Origin":"http://127.0.0.1:52530"}).status_code>=400
        assert client.post(path+"prepare",json={"action":"exec","command":"fixture"}).status_code==422
        assert not env.workers
        response=client.post(path+"prepare",json={"action":"retry_connection"})
        assert response.status_code==200
        token=response.json()["confirmation_token"]
        assert response.headers["cache-control"]=="no-store"
        assert not env.workers
        cancel=client.post(path+"confirm",json={"confirmation_token":token,"accepted":False})
        assert cancel.json()["status"]=="cancelled" and not env.workers
        assert client.post(path+"confirm",json={"confirmation_token":token,"accepted":True}).status_code>=400
        plan=client.post(path+"prepare",json={"action":"retry_connection"}).json()
        result=client.post(path+"confirm",json={"confirmation_token":plan["confirmation_token"],"accepted":True}).json()
        assert result["status"]=="initiated"
        ready(env)
        verified=client.post(path+"verify",json={"verification_token":result["verification_token"]}).json()
        assert verified["status"]=="verified"
