"""Narrow, user-confirmed repairs. No model-directed execution or retries."""
from __future__ import annotations

from dataclasses import dataclass, replace
import secrets
import threading
import time

from app.domain.errors import RABError
from app.domain.health import CheckStatus
from app.domain.profile import Profile
from app.domain.supervisor import SupervisorState
from app.services.agent.web_diagnostics import SAFE_FAILURES


ACTIONS = frozenset({"retry_connection", "replace_local_proxy_port"})
CONFIRM_SECONDS = 60
VERIFY_SECONDS = 600
TOKEN_LIMIT = 100
LOCAL_IDS = ("connection.proxy.tcp", "connection.proxy.handshake", "connection.proxy.endpoint")
DOCTOR_IDS = (*LOCAL_IDS, "connection.ssh.config", "connection.tunnel.process",
              "connection.remote.listener", "connection.remote.endpoint")


def _local_checks(report):
    return (report.tcp, report.handshake, report.endpoint)


def _doctor_checks(report):
    return (*_local_checks(report.local), report.ssh, report.tunnel, report.remote_listener, report.remote_endpoint)


def _signature(ids, checks):
    # Stable status and code only (not volatile time, PID text or remote detail).
    return tuple((identifier, item.status.value, item.error_code) for identifier, item in zip(ids, checks))


def _public_evidence(signature):
    entries = []
    for identifier, status, code in signature:
        row = {"id": identifier, "status": status}
        if isinstance(code, str) and code in SAFE_FAILURES:
            row["error_code"] = code
        entries.append(row)
    return entries


@dataclass(frozen=True)
class _Plan:
    name: str
    action: str
    profile: Profile
    generation: str | None
    runtime_signature: tuple
    evidence: tuple
    candidate: tuple
    new_port: int | None
    expires: float


@dataclass(frozen=True)
class _Verification:
    name: str
    profile: Profile
    generation: str
    expires: float


class AuthorizedRepair:
    def __init__(self, runtime, doctor, local_proxy, *, clock=time.monotonic):
        self.runtime = runtime
        self.doctor = doctor
        self.local_proxy = local_proxy
        self.clock = clock
        self._lock = threading.Lock()
        self._plans: dict[str, _Plan] = {}
        self._verifications: dict[str, _Verification] = {}
        self._verifying: set[str] = set()

    def _prune(self):
        now = self.clock()
        self._plans = {key: value for key, value in self._plans.items() if value.expires > now}
        self._verifications = {key: value for key, value in self._verifications.items()
                               if value.expires > now or key in self._verifying}

    @staticmethod
    def _validate_action(action, port):
        if action not in ACTIONS:
            raise RABError("REPAIR_NOT_APPLICABLE", "unsupported repair action")
        if action == "replace_local_proxy_port":
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise RABError("REPAIR_CANDIDATE_UNHEALTHY", "an explicit local loopback port is required")
        elif port is not None:
            raise RABError("REPAIR_NOT_APPLICABLE", "retry does not change a port")

    def _inspect(self, name, action, port, *, expected=None):
        # Caller holds the per-profile reservation; store lock also excludes
        # other processes while the Doctor checks are performed.
        with self.runtime.repair_observation(name) as (profile, snapshot, generation):
            profile.validate()
            runtime_signature = (snapshot.state, snapshot.error_code, snapshot.suggested_port,
                                 snapshot.runtime_present, snapshot.process_alive)
            if expected is not None and (
                profile != expected.profile or generation != expected.generation
                or runtime_signature != expected.runtime_signature
            ):
                raise RABError("REPAIR_EVIDENCE_CHANGED", "profile or runtime changed; no probe or mutation was run")
            if profile.local_proxy_host != "127.0.0.1":
                raise RABError("REPAIR_NOT_APPLICABLE", "only a local loopback proxy may be changed")
            if snapshot.error_code == "REMOTE_PORT_CONFLICT" or snapshot.suggested_port is not None:
                details = {}
                if type(snapshot.suggested_port) is int and 1 <= snapshot.suggested_port <= 65535:
                    details["suggested_remote_port"] = snapshot.suggested_port
                raise RABError("REPAIR_NOT_APPLICABLE", "remote port conflict requires manual review", details=details)
            try:
                report = self.doctor.run(profile)
            except Exception:
                raise RABError("REPAIR_EVIDENCE_CHANGED", "could not obtain fresh diagnostic evidence") from None
            checks = _doctor_checks(report)
            evidence = _signature(DOCTOR_IDS, checks)
            # No active owned tunnel is a required prerequisite, not a reason
            # to probe uncertain remote connections or bare SSH processes.
            if (report.ssh.status is not CheckStatus.PASS
                    or report.tunnel.status is not CheckStatus.FAIL
                    or report.tunnel.error_code != "NO_RUNTIME_STATE"
                    or report.remote_listener.status is not CheckStatus.SKIP
                    or report.remote_endpoint.status is not CheckStatus.SKIP):
                raise RABError("REPAIR_NOT_APPLICABLE", "current evidence does not permit this repair")
            local = _local_checks(report.local)
            candidate = ()
            if action == "retry_connection":
                if not all(item.status is CheckStatus.PASS for item in local):
                    raise RABError("REPAIR_NOT_APPLICABLE", "repair requires a healthy local proxy")
            else:
                if port == profile.local_proxy_port or not any(item.status is CheckStatus.FAIL for item in local):
                    raise RABError("REPAIR_NOT_APPLICABLE", "replacement requires an unhealthy existing proxy and a different port")
                try:
                    updated = replace(profile, local_proxy_port=port)
                    updated.validate()
                    candidate_report = self.local_proxy.inspect(updated)
                except Exception:
                    raise RABError("REPAIR_CANDIDATE_UNHEALTHY", "candidate proxy could not be verified") from None
                candidate_checks = _local_checks(candidate_report)
                candidate = _signature(LOCAL_IDS, candidate_checks)
                if not all(item.status is CheckStatus.PASS for item in candidate_checks):
                    raise RABError("REPAIR_CANDIDATE_UNHEALTHY", "candidate proxy did not pass all checks")
            return profile, generation, runtime_signature, evidence, candidate

    def prepare(self, name: str, action: str, local_proxy_port: int | None = None):
        self._validate_action(action, local_proxy_port)
        with self.runtime.repair_guard(name):
            profile, generation, runtime_signature, evidence, candidate = self._inspect(name, action, local_proxy_port)
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._prune()
            if len(self._plans) >= TOKEN_LIMIT:
                raise RABError("REPAIR_CONFIRMATION_BUSY", "too many pending repairs")
            self._plans[token] = _Plan(name, action, profile, generation, runtime_signature, evidence,
                                       candidate, local_proxy_port, self.clock() + CONFIRM_SECONDS)
        return {
            "profile_name": name, "action": action,
            "old_local_proxy_port": profile.local_proxy_port,
            "new_local_proxy_port": profile.local_proxy_port if local_proxy_port is None else local_proxy_port,
            "remote_port": profile.remote_port,
            "confirmation_token": token, "expires_in_seconds": CONFIRM_SECONDS,
            "evidence": _public_evidence(evidence), "candidate_evidence": _public_evidence(candidate),
        }

    def confirm(self, name: str, token: str, accepted: bool):
        with self._lock:
            self._prune()
            plan = self._plans.get(token)
            if plan is None or plan.name != name:
                raise RABError("REPAIR_CONFIRMATION_INVALID", "repair confirmation is invalid or expired")
            # Reserve/consume once before slow revalidation; no duplicate action.
            self._plans.pop(token)
            if accepted is not True:
                return {"profile_name": name, "status": "cancelled"}
            if len(self._verifications) >= TOKEN_LIMIT:
                raise RABError("REPAIR_CONFIRMATION_BUSY", "too many pending verifications")
        with self.runtime.repair_guard(name):
            # Re-evaluate every check under the reservation before any mutation.
            profile, generation, signature, evidence, candidate = self._inspect(name, plan.action, plan.new_port, expected=plan)
            if self.clock() >= plan.expires:
                raise RABError("REPAIR_CONFIRMATION_INVALID", "repair confirmation is expired")
            if (profile != plan.profile or generation != plan.generation or signature != plan.runtime_signature
                    or evidence != plan.evidence or candidate != plan.candidate):
                raise RABError("REPAIR_EVIDENCE_CHANGED", "configuration, runtime or diagnostic evidence changed")
            try:
                updated, new_generation, snapshot = self.runtime.execute_repair(
                    name, expected_profile=profile, expected_generation=generation,
                    new_local_proxy_port=plan.new_port,
                )
            except Exception:
                # Configuration may have been written before start failed.
                # Never claim rollback, success, or retry a possibly committed change.
                return {"profile_name": name, "status": "unknown"}
        if snapshot.state is SupervisorState.FAILED:
            return {"profile_name": name, "status": "failed", "runtime_state": snapshot.state.value}
        if not new_generation:
            return {"profile_name": name, "status": "unknown"}
        verification_token = secrets.token_urlsafe(32)
        with self._lock:
            self._prune()
            if len(self._verifications) >= TOKEN_LIMIT:
                return {"profile_name": name, "status": "unknown"}
            self._verifications[verification_token] = _Verification(
                name, updated, new_generation, self.clock() + VERIFY_SECONDS)
        return {"profile_name": name, "status": "initiated", "runtime_state": snapshot.state.value,
                "verification_token": verification_token, "verification_expires_in_seconds": VERIFY_SECONDS}

    def verify(self, name: str, token: str):
        with self._lock:
            self._prune()
            expected = self._verifications.get(token)
            if expected is None or expected.name != name or expected.expires <= self.clock():
                raise RABError("REPAIR_VERIFICATION_INVALID", "verification is invalid or expired")
            if token in self._verifying:
                raise RABError("REPAIR_CONFIRMATION_BUSY", "verification already in progress")
            self._verifying.add(token)
        status = "unknown"
        runtime_state = None
        evidence = ()
        try:
            profile, generation, before, identity = self.runtime.repair_verification_view(name)
            runtime_state = before.state.value
            if profile != expected.profile or generation != expected.generation:
                status = "unknown"
            elif before.state in {SupervisorState.STARTING, SupervisorState.CONNECTING, SupervisorState.DEGRADED}:
                status = "pending"
            elif before.state in {SupervisorState.FAILED, SupervisorState.STOPPED}:
                status = "failed"
            elif before.state is SupervisorState.READY and identity is not None:
                report = self.doctor.run(profile)
                checks = _doctor_checks(report)
                evidence = _signature(DOCTOR_IDS, checks)
                after_profile, after_generation, after, after_identity = self.runtime.repair_verification_view(name)
                runtime_state = after.state.value
                if (after_profile == expected.profile and after_generation == expected.generation
                        and after.state is SupervisorState.READY and after_identity == identity
                        and after_identity is not None):
                    status = "verified" if all(item.status is CheckStatus.PASS for item in checks) else "failed"
                else:
                    status = "unknown"
                    evidence = ()
        except Exception:
            status = "unknown"
        finally:
            with self._lock:
                self._verifying.discard(token)
                if expected.expires <= self.clock():
                    status = "unknown"
                if status != "pending":
                    self._verifications.pop(token, None)
        return {"profile_name": name, "status": status, "runtime_state": runtime_state,
                "evidence": _public_evidence(evidence)}
