from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
import threading
import uuid
from typing import Callable

from app.domain.errors import RABError
from app.domain.supervisor import SupervisorSnapshot, SupervisorState, utc_now
from app.infrastructure.profile_store import ProfileLockError, ProfileStore
from app.services.local_proxy import LocalProxyService
from app.services.profile_service import ProfileService
from app.services.tunnel import TunnelManager
from app.services.tunnel_supervisor import SupervisorPolicy, TunnelSupervisor


@dataclass(frozen=True)
class RuntimeStopResult:
    profile_name: str
    stop_requested: bool
    worker_exited: bool
    snapshot: SupervisorSnapshot


@dataclass(frozen=True)
class RuntimeShutdownResult:
    results: tuple[RuntimeStopResult, ...]

    @property
    def completed(self) -> bool:
        return all(
            result.worker_exited and result.snapshot.state is SupervisorState.STOPPED
            for result in self.results
        )


@dataclass
class _Worker:
    supervisor: TunnelSupervisor
    stop_event: threading.Event
    finished_event: threading.Event
    thread: threading.Thread


SupervisorFactory = Callable[[str], TunnelSupervisor]


class RuntimeManager:
    """Process-local registry and lifecycle owner for profile supervisors."""

    def __init__(
        self,
        profiles: ProfileService,
        store: ProfileStore,
        local_proxy: LocalProxyService,
        tunnel_manager: TunnelManager,
        *,
        policy: SupervisorPolicy | None = None,
        shutdown_timeout: float = 10.0,
        supervisor_factory: SupervisorFactory | None = None,
    ) -> None:
        self.profiles = profiles
        self.store = store
        self.local_proxy = local_proxy
        self.tunnel_manager = tunnel_manager
        self.policy = policy or SupervisorPolicy()
        self.shutdown_timeout = shutdown_timeout
        self._registry_lock = threading.RLock()
        self._workers: dict[str, _Worker] = {}
        self._stopping_profiles: set[str] = set()
        self._deleting_profiles: set[str] = set()
        self._repairing_profiles: set[str] = set()
        self._runtime_generations: dict[str, str] = {}
        self._closed = False
        self._supervisor_factory = supervisor_factory or self._new_supervisor
        if isinstance(self.profiles, ProfileService):
            self.profiles.bind_runtime_delete_guard(self._guard_profile_delete)

    def start(self, name: str, *, expected_profile=None, expected_no_runtime: bool = False) -> SupervisorSnapshot:
        with self._registry_lock:
            self._ensure_start_allowed(name)
            profile = self.profiles.get(name)
            if expected_profile is not None and profile != expected_profile:
                raise RABError('CONNECT_PROFILE_CHANGED', 'profile changed; request confirmation again')
            current = self._workers.get(name)
            if current is not None and not current.finished_event.is_set():
                return current.supervisor.snapshot()

            supervisor = self._supervisor_factory(name)
            if expected_profile is not None:
                supervisor.expected_profile = expected_profile
            if expected_no_runtime:
                supervisor.expected_no_runtime = True
            stop_event = threading.Event()
            finished_event = threading.Event()
            thread = threading.Thread(
                target=self._run_worker,
                args=(supervisor, stop_event, finished_event),
                name=f"rab-supervisor-{name}",
                daemon=False,
            )
            worker = _Worker(supervisor, stop_event, finished_event, thread)
            self._workers[name] = worker
            self._runtime_generations[name] = uuid.uuid4().hex
            thread.start()
            return supervisor.snapshot()

    def stop(self, name: str, timeout: float | None = None) -> RuntimeStopResult:
        with self._registry_lock:
            self._begin_profile_stop(name)
            self._runtime_generations[name] = uuid.uuid4().hex
            worker = self._workers.get(name)
            if worker is not None and not worker.finished_event.is_set():
                worker.stop_event.set()
                thread = worker.thread
            else:
                thread = None

        if thread is not None:
            try:
                worker_exited = worker.finished_event.wait(
                    self.shutdown_timeout if timeout is None else timeout
                )
                if worker_exited:
                    thread.join(0)
                snapshot = worker.supervisor.snapshot()
                if worker_exited:
                    snapshot = replace(snapshot, supervised=False)
                return RuntimeStopResult(name, True, worker_exited, snapshot)
            finally:
                with self._registry_lock:
                    self._stopping_profiles.discard(name)
        return self._stop_unsupervised_guarded(name, worker)

    def status(self, name: str) -> SupervisorSnapshot:
        with self._registry_lock:
            worker = self._workers.get(name)
            if worker is not None:
                snapshot = worker.supervisor.snapshot()
                if not worker.finished_event.is_set():
                    return replace(snapshot, supervised=True)
                # An independent process may delete a stopped profile. Only
                # prune the confirmed-stopped, ownership-free terminal cache.
                if (snapshot.state is SupervisorState.STOPPED
                        and not snapshot.runtime_present
                        and snapshot.process_alive is not True):
                    try:
                        self.profiles.get(name)
                    except RABError as exc:
                        if exc.code != "PROFILE_NOT_FOUND":
                            raise
                        if self.store.load_runtime(name) is None:
                            self._workers.pop(name, None)
                            raise
                return replace(snapshot, supervised=False)

        self.profiles.get(name)
        state = self.store.load_runtime(name)
        if state is None:
            return SupervisorSnapshot(
                profile_name=name,
                state=SupervisorState.UNSUPERVISED,
                updated_at=utc_now(),
                message="profile is not supervised and has no runtime evidence",
                supervised=False,
            )
        process_alive = self.tunnel_manager.inspector.matches(state)
        return SupervisorSnapshot(
            profile_name=name,
            state=SupervisorState.UNSUPERVISED,
            updated_at=utc_now(),
            message=(
                "runtime evidence exists and the owned process identity matches"
                if process_alive
                else "runtime evidence exists but the process identity is absent or mismatched"
            ),
            pid=state.pid,
            tunnel_id=state.tunnel_id,
            remote_port=state.remote_port,
            last_successful_probe_at=state.last_successful_probe_at,
            supervised=False,
            runtime_present=True,
            process_alive=process_alive,
        )

    def list_status(self) -> tuple[SupervisorSnapshot, ...]:
        with self._registry_lock:
            names = {profile.name for profile in self.profiles.list()}
            names.update(self._workers)
            rows = []
            for name in sorted(names):
                try:
                    rows.append(self.status(name))
                except RABError as exc:
                    if exc.code != "PROFILE_NOT_FOUND":
                        raise
            return tuple(rows)

    def request_shutdown(self) -> None:
        """Stop accepting connections and signal owned workers immediately."""
        with self._registry_lock:
            self._closed = True
            for worker in self._workers.values():
                if not worker.finished_event.is_set():
                    worker.stop_event.set()

    def shutdown(self, timeout: float | None = None) -> RuntimeShutdownResult:
        self.request_shutdown()
        with self._registry_lock:
            workers = tuple(self._workers.items())

        limit = self.shutdown_timeout if timeout is None else timeout
        results: list[RuntimeStopResult] = []
        for name, worker in workers:
            if not worker.finished_event.is_set():
                worker.finished_event.wait(limit)
            if not worker.finished_event.is_set():
                results.append(RuntimeStopResult(name, True, False, worker.supervisor.snapshot()))
                continue
            worker.thread.join(0)

            snapshot = replace(worker.supervisor.snapshot(), supervised=False)
            try:
                runtime_exists = self.store.load_runtime(name) is not None
            except Exception as exc:
                results.append(
                    RuntimeStopResult(
                        name,
                        True,
                        True,
                        SupervisorSnapshot(
                            profile_name=name,
                            state=SupervisorState.FAILED,
                            updated_at=utc_now(),
                            error_code="RUNTIME_STATE_UNAVAILABLE",
                            message=f"could not inspect runtime during shutdown: {exc}",
                            supervised=False,
                        ),
                    )
                )
                continue
            if snapshot.state is SupervisorState.STOPPED and not runtime_exists:
                results.append(RuntimeStopResult(name, True, True, snapshot))
                continue
            results.append(self._shutdown_unsupervised(name, worker, runtime_exists))
        return RuntimeShutdownResult(tuple(results))

    def wait(self, name: str, timeout: float | None = None) -> SupervisorSnapshot:
        with self._registry_lock:
            worker = self._workers.get(name)
        if worker is None:
            return self.status(name)
        worker.finished_event.wait(timeout)
        return self.status(name)

    @contextmanager
    def repair_guard(self, name: str):
        """Reserve just this profile while read-only preparation/confirmation runs."""
        with self._registry_lock:
            self._ensure_start_allowed(name)
            self._repairing_profiles.add(name)
        try:
            yield
        finally:
            with self._registry_lock:
                self._repairing_profiles.discard(name)

    def _repair_idle_locked(self, name: str):
        if name not in self._repairing_profiles or self._closed:
            raise RABError("REPAIR_PROFILE_BUSY", "repair operation is unavailable")
        current = self._workers.get(name)
        if (name in self._stopping_profiles or name in self._deleting_profiles
                or (current is not None and not current.finished_event.is_set())
                or self.store.load_runtime(name) is not None):
            raise RABError("REPAIR_PROFILE_BUSY", "safely stop and resolve existing runtime before repair")
        profile = self.profiles.get(name)
        snapshot = self.status(name)
        if (snapshot.state not in {SupervisorState.STOPPED, SupervisorState.FAILED, SupervisorState.UNSUPERVISED}
                or snapshot.supervised or snapshot.runtime_present or snapshot.process_alive is True
                or snapshot.pid is not None or snapshot.tunnel_id is not None
                or snapshot.error_code in {"PROCESS_IDENTITY_MISMATCH", "PROCESS_STOP_FAILED", "PROCESS_STOP_TIMEOUT", "RUNTIME_STATE_UNAVAILABLE", "SUPERVISOR_FAILED"}):
            raise RABError("REPAIR_PROFILE_BUSY", "runtime ownership or state is not safely resolved")
        return profile, snapshot, self._runtime_generations.get(name)

    @contextmanager
    def repair_observation(self, name: str):
        # Keep independent supervisors/profile changes out while checking.
        # The lock is nonblocking and no global registry lock spans probes.
        try:
            with self.store.supervisor_lock(name):
                with self._registry_lock:
                    baseline = self._repair_idle_locked(name)
                yield baseline
        except ProfileLockError as exc:
            raise RABError("REPAIR_PROFILE_BUSY", "another supervisor uses this profile") from exc

    def execute_repair(self, name: str, *, expected_profile, expected_generation, new_local_proxy_port=None):
        """CAS and start a single supervisor; never stop or overwrite unknown runtime."""
        with self._registry_lock:
            profile, _, generation = self._repair_idle_locked(name)
            if profile != expected_profile or generation != expected_generation:
                raise RABError("REPAIR_EVIDENCE_CHANGED", "profile or runtime changed; prepare repair again")
            if new_local_proxy_port is not None:
                profile = self.profiles.update(name, {"local_proxy_port": new_local_proxy_port}, expected_profile=profile)
            # Reenter start under the same registry lock. No other local
            # operation can acquire the reservation during this transition.
            self._repairing_profiles.discard(name)
            try:
                if self.store.load_runtime(name) is not None:
                    raise RABError('REPAIR_PROFILE_BUSY', 'runtime evidence changed before repair start')
                snapshot = self.start(name, expected_profile=profile, expected_no_runtime=True)
                return profile, self._runtime_generations.get(name), snapshot
            finally:
                self._repairing_profiles.add(name)

    def repair_verification_view(self, name: str):
        """Local proof of current owned worker identity, without remote commands."""
        with self._registry_lock:
            profile = self.profiles.get(name)
            snapshot = self.status(name)
            generation = self._runtime_generations.get(name)
            current = self._workers.get(name)
            identity = None
            if (current is not None and not current.finished_event.is_set()
                    and name not in self._stopping_profiles and not self._closed
                    and snapshot.state is SupervisorState.READY and snapshot.process_alive is True
                    and snapshot.runtime_present):
                state = self.store.load_runtime(name)
                if (state is not None and state.profile_name == name
                        and state.pid == snapshot.pid and state.tunnel_id == snapshot.tunnel_id
                        and state.remote_port == profile.remote_port
                        and self.tunnel_manager.inspector.matches(state)):
                    # A polling supervisor may refresh probe time, but all
                    # actual local/remote identity fields must remain equal.
                    identity = replace(state, last_successful_probe_at=None)
            return profile, generation, snapshot, identity

    def _new_supervisor(self, name: str) -> TunnelSupervisor:
        return TunnelSupervisor(
            name,
            self.store,
            self.local_proxy,
            self.tunnel_manager,
            self.policy,
        )

    @contextmanager
    def _guard_profile_delete(self, name: str, *, local_only: bool = False):
        # Called with the persisted per-profile supervisor lock held. Reserve
        # only this name, not the entire manager, while deletion checks run.
        with self._registry_lock:
            current = self._workers.get(name)
            if (name in self._stopping_profiles or name in self._deleting_profiles or name in self._repairing_profiles
                    or (current is not None and not current.finished_event.is_set())):
                raise RABError("PROFILE_BUSY", "stop the current runtime before deleting the profile",
                               retryable=True, details={"name": name})
            if current is not None:
                snapshot = current.supervisor.snapshot()
                if (snapshot.state is not SupervisorState.STOPPED
                        or snapshot.runtime_present or snapshot.process_alive is True
                        or (local_only and (
                            snapshot.pid is not None or snapshot.tunnel_id is not None
                            or snapshot.error_code in {
                                "PROCESS_IDENTITY_MISMATCH", "PROCESS_STOP_FAILED", "PROCESS_STOP_TIMEOUT",
                                "RUNTIME_STATE_UNAVAILABLE", "SUPERVISOR_FAILED",
                            }
                        ))):
                    raise RABError("PROFILE_BUSY", "confirm runtime cleanup before deleting the profile",
                                   retryable=True, details={"name": name})
            self._deleting_profiles.add(name)
        try:
            yield
        except BaseException:
            raise
        else:
            with self._registry_lock:
                # ProfileService has already verified no persisted runtime
                # remains; its store lock is still held.
                if current is not None and self._workers.get(name) is current:
                    self._workers.pop(name, None)
                self._runtime_generations[name] = uuid.uuid4().hex
        finally:
            with self._registry_lock:
                self._deleting_profiles.discard(name)

    def _ensure_start_allowed(self, name: str) -> None:
        if name in self._repairing_profiles:
            raise RABError("REPAIR_PROFILE_BUSY", "repair operation is in progress")
        if name in self._deleting_profiles:
            raise RABError("PROFILE_BUSY", "profile deletion is in progress", retryable=True,
                           details={"name": name})
        if self._closed:
            raise RABError(
                "RUNTIME_MANAGER_SHUTTING_DOWN",
                "runtime manager is shutting down and cannot start new supervisors",
            )
        if name in self._stopping_profiles:
            raise RABError(
                "RUNTIME_STOP_IN_PROGRESS",
                f"runtime stop is already in progress for profile '{name}'",
                retryable=True,
                details={"name": name},
            )

    def _begin_profile_stop(self, name: str) -> None:
        if name in self._repairing_profiles:
            raise RABError("REPAIR_PROFILE_BUSY", "repair operation is in progress")
        if name in self._deleting_profiles:
            raise RABError("PROFILE_BUSY", "profile deletion is in progress", retryable=True,
                           details={"name": name})
        if name in self._stopping_profiles:
            raise RABError(
                "RUNTIME_STOP_IN_PROGRESS",
                f"runtime stop is already in progress for profile '{name}'",
                retryable=True,
                details={"name": name},
            )
        self._stopping_profiles.add(name)

    def _stop_unsupervised_guarded(
        self,
        name: str,
        expected_worker: _Worker | None,
    ) -> RuntimeStopResult:
        try:
            return self._stop_unsupervised(name)
        finally:
            with self._registry_lock:
                current = self._workers.get(name)
                if current is expected_worker and current is not None and current.finished_event.is_set():
                    self._workers.pop(name, None)
                self._stopping_profiles.discard(name)

    def _shutdown_unsupervised(
        self,
        name: str,
        expected_worker: _Worker,
        runtime_exists: bool,
    ) -> RuntimeStopResult:
        with self._registry_lock:
            try:
                self._begin_profile_stop(name)
            except RABError as exc:
                return RuntimeStopResult(
                    name,
                    True,
                    True,
                    SupervisorSnapshot(
                        profile_name=name,
                        state=SupervisorState.FAILED,
                        updated_at=utc_now(),
                        error_code=exc.code,
                        message=exc.message,
                        supervised=False,
                        runtime_present=runtime_exists,
                    ),
                )
        try:
            return self._stop_unsupervised_guarded(name, expected_worker)
        except RABError as exc:
            return RuntimeStopResult(
                name,
                True,
                True,
                SupervisorSnapshot(
                    profile_name=name,
                    state=SupervisorState.FAILED,
                    updated_at=utc_now(),
                    error_code=exc.code,
                    message=exc.message,
                    supervised=False,
                    runtime_present=runtime_exists,
                ),
            )

    def _stop_unsupervised(self, name: str) -> RuntimeStopResult:
        self.profiles.get(name)
        try:
            with self.store.supervisor_lock(name):
                state = self.store.load_runtime(name)
                if state is None:
                    snapshot = SupervisorSnapshot(
                        profile_name=name,
                        state=SupervisorState.STOPPED,
                        updated_at=utc_now(),
                        message="already stopped; no runtime evidence exists",
                        supervised=False,
                    )
                    return RuntimeStopResult(name, False, True, snapshot)

                if not self.tunnel_manager.inspector.matches(state):
                    snapshot = SupervisorSnapshot(
                        profile_name=name,
                        state=SupervisorState.FAILED,
                        updated_at=utc_now(),
                        error_code="PROCESS_IDENTITY_MISMATCH",
                        message=(
                            "recorded process identity is absent or mismatched; "
                            "no process was terminated and runtime evidence was retained"
                        ),
                        pid=state.pid,
                        tunnel_id=state.tunnel_id,
                        remote_port=state.remote_port,
                        last_successful_probe_at=state.last_successful_probe_at,
                        supervised=False,
                        runtime_present=True,
                        process_alive=False,
                    )
                    return RuntimeStopResult(name, True, True, snapshot)

                try:
                    result = self.tunnel_manager.disconnect(name)
                except Exception as exc:
                    if self.store.load_runtime(name) is None:
                        self.store.save_runtime(state)
                    snapshot = SupervisorSnapshot(
                        profile_name=name,
                        state=SupervisorState.FAILED,
                        updated_at=utc_now(),
                        error_code="PROCESS_STOP_FAILED",
                        message=f"owned process disconnect failed: {exc}",
                        pid=state.pid,
                        tunnel_id=state.tunnel_id,
                        remote_port=state.remote_port,
                        last_successful_probe_at=state.last_successful_probe_at,
                        supervised=False,
                        runtime_present=True,
                        process_alive=self.tunnel_manager.inspector.matches(state),
                    )
                    return RuntimeStopResult(name, True, True, snapshot)
                if result.passed:
                    snapshot = SupervisorSnapshot(
                        profile_name=name,
                        state=SupervisorState.STOPPED,
                        updated_at=utc_now(),
                        message=result.detail,
                        supervised=False,
                    )
                    return RuntimeStopResult(name, True, True, snapshot)

                if self.store.load_runtime(name) is None:
                    self.store.save_runtime(state)
                snapshot = SupervisorSnapshot(
                    profile_name=name,
                    state=SupervisorState.FAILED,
                    updated_at=utc_now(),
                    error_code=result.error_code or "PROCESS_STOP_FAILED",
                    message=result.detail,
                    pid=state.pid,
                    tunnel_id=state.tunnel_id,
                    remote_port=state.remote_port,
                    last_successful_probe_at=state.last_successful_probe_at,
                    supervised=False,
                    runtime_present=True,
                    process_alive=self.tunnel_manager.inspector.matches(state),
                )
                return RuntimeStopResult(name, True, True, snapshot)
        except ProfileLockError as exc:
            snapshot = SupervisorSnapshot(
                profile_name=name,
                state=SupervisorState.FAILED,
                updated_at=utc_now(),
                error_code="PROFILE_BUSY",
                message=str(exc),
                supervised=False,
                runtime_present=self.store.load_runtime(name) is not None,
            )
            return RuntimeStopResult(name, True, True, snapshot)

    @staticmethod
    def _run_worker(
        supervisor: TunnelSupervisor,
        stop_event: threading.Event,
        finished_event: threading.Event,
    ) -> None:
        try:
            supervisor.run(stop_event)
        except Exception as exc:
            supervisor.fail_unexpected(exc)
        finally:
            finished_event.set()
