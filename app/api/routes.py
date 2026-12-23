from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from urllib.parse import urlsplit
import ipaddress
import threading

from app.api.errors import stop_failure_error, validated_profile_name
from app.api.schemas import (
    AIDiagnosisRequest,
    AIChatRequest,
    AISettingsRequest,
    AIDiagnosisCancelRequest,
    ConnectIntentRequest,
    ConnectConfirmationRequest,
    DoctorReportResponse,
    HealthResponse,
    HostConfirmRequest,
    HostPreparationResponse,
    HostPrepareRequest,
    LocalProxyDiscoverRequest,
    LocalProxyDiscoveryResponse,
    ManagedSetupRequest,
    ProfileDeleteResponse,
    ProfileResponse,
    ProfileUpdateRequest,
    RuntimeSnapshotResponse,
    RepairPrepareRequest,
    RepairConfirmRequest,
    RepairVerifyRequest,
)
from app.bootstrap import AppServices
from app.domain.supervisor import SupervisorState
from app.domain.errors import RABError
from app.services.agent.web_diagnostics import DIAGNOSIS_GATE, create_deepseek_model, public_result, run_web_diagnostics, safe_question
from app.services.agent.web_diagnostics import create_deepseek_model as create_chat_model
from app.services.agent.general_chat import run_general_chat, GeneralChatError, validate_chat_text
from app.services.local_proxy import DEFAULT_CANDIDATE_PORTS
from app.services.runtime_manager import RuntimeManager
from app.services.authorized_connect import AuthorizedConnect
from app.services.authorized_repair import AuthorizedRepair
from app.services.ai.settings_service import AISettingsService, AISettingsError, valid_api_key


router = APIRouter()
_connect_service_lock = threading.Lock()
_diagnosis_state_lock = threading.Lock()
_active_diagnosis = None


def cancel_active_diagnosis() -> bool:
    """Request cancellation of this process's active run on desktop close."""
    with _diagnosis_state_lock:
        if _active_diagnosis is None:
            return False
        _active_diagnosis[3].set()
        return True


def _runtime(request: Request) -> RuntimeManager:
    return _services(request).runtime_manager


def _services(request: Request) -> AppServices:
    return request.app.state.services


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", service="remote-ai-bridge")


@router.get("/runtime", response_model=list[RuntimeSnapshotResponse])
def list_runtime(request: Request) -> list[RuntimeSnapshotResponse]:
    return [RuntimeSnapshotResponse.from_snapshot(item) for item in _runtime(request).list_status()]


@router.get("/runtime/{name}", response_model=RuntimeSnapshotResponse)
def runtime_status(name: str, request: Request) -> RuntimeSnapshotResponse:
    selected_name = validated_profile_name(name)
    return RuntimeSnapshotResponse.from_snapshot(_runtime(request).status(selected_name))


@router.post("/runtime/{name}/connect", response_model=RuntimeSnapshotResponse)
def connect_runtime(name: str, request: Request) -> RuntimeSnapshotResponse:
    selected_name = validated_profile_name(name)
    return RuntimeSnapshotResponse.from_snapshot(_runtime(request).start(selected_name))


@router.post("/runtime/{name}/disconnect", response_model=RuntimeSnapshotResponse)
def disconnect_runtime(name: str, request: Request) -> RuntimeSnapshotResponse:
    selected_name = validated_profile_name(name)
    snapshot = _runtime(request).stop(selected_name).snapshot
    if snapshot.state is SupervisorState.FAILED:
        raise stop_failure_error(snapshot)
    return RuntimeSnapshotResponse.from_snapshot(snapshot)


@router.get("/profiles", response_model=list[ProfileResponse])
def list_profiles(request: Request) -> list[ProfileResponse]:
    return [ProfileResponse.from_profile(item) for item in _services(request).profiles.list()]


@router.get("/profiles/{name}", response_model=ProfileResponse)
def get_profile(name: str, request: Request) -> ProfileResponse:
    selected_name = validated_profile_name(name)
    return ProfileResponse.from_profile(_services(request).profiles.get(selected_name))


@router.patch("/profiles/{name}", response_model=ProfileResponse)
def update_profile(name: str, payload: ProfileUpdateRequest, request: Request) -> ProfileResponse:
    selected_name = validated_profile_name(name)
    changes = payload.model_dump(exclude_unset=True)
    return ProfileResponse.from_profile(_services(request).profiles.update(selected_name, changes))


@router.delete("/profiles/{name}", response_model=ProfileDeleteResponse, response_model_exclude_none=True)
def delete_profile(name: str, request: Request, local_only: bool = False) -> ProfileDeleteResponse:
    selected_name = validated_profile_name(name)
    if local_only:
        _same_origin_ai(request, mutation=True)
        return ProfileDeleteResponse.from_result(_services(request).profiles.delete(selected_name, local_only=True))
    return ProfileDeleteResponse.from_result(_services(request).profiles.delete(selected_name))


@router.post("/setup/host/prepare", response_model=HostPreparationResponse)
def prepare_host(payload: HostPrepareRequest, request: Request) -> HostPreparationResponse:
    result = _services(request).setup.prepare(payload.host, payload.username, payload.port)
    return HostPreparationResponse.from_preparation(result)


@router.post("/setup/host/confirm", response_model=HostPreparationResponse)
def confirm_host(payload: HostConfirmRequest, request: Request) -> HostPreparationResponse:
    result = _services(request).setup.confirm_host_key(
        payload.host,
        payload.port,
        payload.expected_fingerprint,
        accepted=payload.accepted,
    )
    return HostPreparationResponse.from_preparation(result)


@router.post("/setup/local-proxy/discover", response_model=LocalProxyDiscoveryResponse)
def discover_local_proxy(
    payload: LocalProxyDiscoverRequest,
    request: Request,
) -> LocalProxyDiscoveryResponse:
    candidate_ports = (
        DEFAULT_CANDIDATE_PORTS if payload.candidate_ports is None else payload.candidate_ports
    )
    result = _services(request).local_proxy.discover(
        payload.endpoint_probe_url,
        candidate_ports=candidate_ports,
        selected_port=payload.selected_local_proxy_port,
    )
    return LocalProxyDiscoveryResponse.from_discovery(result)


@router.post("/setup/managed", response_model=ProfileResponse)
def setup_managed_profile(payload: ManagedSetupRequest, request: Request) -> ProfileResponse:
    password = payload.password.get_secret_value()
    try:
        profile = _services(request).setup.setup_managed_profile(
            payload.name,
            payload.host,
            payload.username,
            password,
            port=payload.port,
            confirmed_fingerprint=payload.confirmed_fingerprint,
            selected_local_proxy_port=payload.selected_local_proxy_port,
            candidate_proxy_ports=(
                DEFAULT_CANDIDATE_PORTS
                if payload.candidate_proxy_ports is None
                else payload.candidate_proxy_ports
            ),
            start_remote_port=payload.start_remote_port,
            max_remote_port_attempts=payload.max_remote_port_attempts,
            auto_reconnect=payload.auto_reconnect,
            endpoint_probe_url=payload.endpoint_probe_url,
        )
        return ProfileResponse.from_profile(profile)
    finally:
        # This only drops this binding; immutable Python strings cannot be securely erased.
        password = ""


@router.post("/doctor/{name}", response_model=DoctorReportResponse)
def run_doctor(name: str, request: Request) -> DoctorReportResponse:
    selected_name = validated_profile_name(name)
    profile = _services(request).profiles.get(selected_name)
    return DoctorReportResponse.from_report(_services(request).doctor.run(profile))


def _loopback_host(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _local_request(request: Request) -> None:
    host = urlsplit("//" + request.headers.get("host", "")).hostname
    origin_header = request.headers.get("origin")
    origin = urlsplit(origin_header) if origin_header else None
    if not _loopback_host(host) or (origin is not None and (origin.scheme not in {"http", "https"} or not _loopback_host(origin.hostname))):
        raise RABError("AI_ORIGIN_UNSAFE", "this operation requires a local origin")


def _authorized_connect(request: Request) -> AuthorizedConnect:
    with _connect_service_lock:
        if not hasattr(request.app.state, 'authorized_connect'):
            services = _services(request)
            request.app.state.authorized_connect = AuthorizedConnect(services.profiles, services.runtime_manager, services.doctor)
        return request.app.state.authorized_connect


@router.post('/assistant/connect/prepare')
def prepare_natural_connect(payload: ConnectIntentRequest, request: Request) -> JSONResponse:
    _local_request(request)
    return JSONResponse(_authorized_connect(request).prepare(payload.text), headers={'Cache-Control': 'no-store'})


@router.post('/assistant/connect/confirm')
def confirm_natural_connect(payload: ConnectConfirmationRequest, request: Request) -> JSONResponse:
    _local_request(request)
    return JSONResponse(_authorized_connect(request).confirm(payload.confirmation_token, payload.accepted), headers={'Cache-Control': 'no-store'})


@router.post('/assistant/connect/{name}/verify')
def verify_natural_connect(name: str, request: Request) -> JSONResponse:
    _local_request(request)
    return JSONResponse(_authorized_connect(request).verify(validated_profile_name(name)), headers={'Cache-Control': 'no-store'})


def _same_origin_ai(request: Request, *, mutation: bool) -> None:
    # Settings and configured-key requests use a strict same-origin boundary
    # even in the standalone Web API. The desktop session middleware is an
    # additional independent protection.
    hosts = request.headers.getlist("host")
    origins = request.headers.getlist("origin")
    sites = request.headers.getlist("sec-fetch-site")
    try:
        parsed = urlsplit("//" + hosts[0]) if len(hosts) == 1 else None
        valid_host = bool(parsed and _loopback_host(parsed.hostname)
                          and parsed.username is None and parsed.password is None
                          and not parsed.path and not parsed.query and not parsed.fragment)
        if parsed:
            _ = parsed.port
    except ValueError:
        valid_host = False
    expected = f"{request.url.scheme}://{hosts[0]}" if valid_host else ""
    if (
        not valid_host
        or request.url.scheme not in {"http", "https"}
        or len(origins) > 1
        or (origins and origins != [expected])
        or (mutation and origins != [expected])
        or len(sites) > 1
        or (sites and sites[0] not in {"same-origin", "none"})
    ):
        raise RABError("AI_ORIGIN_UNSAFE", "this operation requires the local application origin")


def _ai_settings_service(request: Request) -> AISettingsService:
    return AISettingsService(_services(request).store.root)


def _settings_response(configured: bool) -> JSONResponse:
    return JSONResponse({"configured": configured}, headers={"Cache-Control": "no-store"})


@router.get("/ai/settings")
def ai_settings(request: Request) -> JSONResponse:
    _same_origin_ai(request, mutation=False)
    try:
        return _settings_response(_ai_settings_service(request).configured())
    except AISettingsError:
        return _settings_response(False)


@router.put("/ai/settings")
def save_ai_settings(payload: AISettingsRequest, request: Request) -> JSONResponse:
    _same_origin_ai(request, mutation=True)
    secret = payload.api_key.get_secret_value()
    if not valid_api_key(secret):
        raise RABError("AI_KEY_INVALID", "API key is invalid")
    try:
        _ai_settings_service(request).save(secret)
        return _settings_response(True)
    except AISettingsError:
        raise RABError("AI_SETTINGS_UNAVAILABLE", "protected credential storage is unavailable") from None
    finally:
        secret = ""


@router.delete("/ai/settings")
def clear_ai_settings(request: Request) -> JSONResponse:
    _same_origin_ai(request, mutation=True)
    try:
        _ai_settings_service(request).clear()
        return _settings_response(False)
    except AISettingsError:
        raise RABError("AI_SETTINGS_UNAVAILABLE", "protected credential storage is unavailable") from None


@router.post("/ai/diagnose/{name}/cancel")
def cancel_ai_diagnosis(name: str, payload: AIDiagnosisCancelRequest, request: Request) -> JSONResponse:
    _same_origin_ai(request, mutation=True)
    selected_name = validated_profile_name(name)
    with _diagnosis_state_lock:
        active = _active_diagnosis
        matched = bool(active and active[0] is request.app and active[1] == selected_name and active[2] == payload.request_id)
        if matched:
            active[3].set()
    return JSONResponse({"cancelled": matched}, headers={"Cache-Control": "no-store"})


@router.post("/ai/chat/cancel")
def cancel_ai_chat(payload: AIDiagnosisCancelRequest, request: Request) -> JSONResponse:
    _same_origin_ai(request, mutation=True)
    with _diagnosis_state_lock:
        active = _active_diagnosis
        matched = bool(active and active[0] is request.app and active[1] is None
                       and active[2] == payload.request_id)
        if matched:
            active[3].set()
    return JSONResponse({"cancelled": matched}, headers={"Cache-Control": "no-store"})


@router.post("/ai/chat")
def ai_chat(payload: AIChatRequest, request: Request) -> JSONResponse:
    global _active_diagnosis
    _same_origin_ai(request, mutation=True)

    def result(status, **fields):
        return JSONResponse({"status": status, "request_id": payload.request_id, **fields},
                            headers={"Cache-Control": "no-store"})

    # Same process gate as diagnosis; no model, store or registry work when busy.
    if not DIAGNOSIS_GATE.acquire(blocking=False):
        return result("failed", error_code="AI_CHAT_BUSY")
    cancel_event = threading.Event()
    secret = ""
    model = None
    try:
        with _diagnosis_state_lock:
            _active_diagnosis = (request.app, None, payload.request_id, cancel_event)
        try:
            secret = _ai_settings_service(request).load() or ""
        except AISettingsError:
            secret = ""
        if not secret:
            return result("failed", error_code="AI_KEY_NOT_CONFIGURED")
        history = [(item.role, item.content) for item in payload.history]
        for value in [payload.question, *(content for _, content in history)]:
            validate_chat_text(value, secret)
        if cancel_event.is_set():
            return result("failed", error_code="AI_CHAT_CANCELLED")
        model = create_chat_model(secret)
        answer = run_general_chat(model, payload.question, history, secret, cancel_event)
        # No late reply after a matching cancellation. The SDK call itself
        # cannot necessarily be revoked and may have incurred provider charges.
        with _diagnosis_state_lock:
            if cancel_event.is_set():
                return result("failed", error_code="AI_CHAT_CANCELLED")
            _active_diagnosis = None
        return result("completed", answer=answer)
    except GeneralChatError as exc:
        return result("failed", error_code="AI_CHAT_CANCELLED" if cancel_event.is_set() else exc.code)
    except Exception:
        return result("failed", error_code="AI_CHAT_CANCELLED" if cancel_event.is_set() else "AI_CHAT_PROVIDER_ERROR")
    finally:
        secret = ""
        # Close only this invocation's sync client. Never expose exception text.
        try:
            if model is not None and getattr(model, "root_client", None) is not None:
                model.root_client.close()
        except Exception:
            pass
        with _diagnosis_state_lock:
            _active_diagnosis = None
        DIAGNOSIS_GATE.release()


@router.post("/ai/diagnose/{name}")
def ai_diagnose(name: str, payload: AIDiagnosisRequest, request: Request) -> JSONResponse:
    global _active_diagnosis
    # Legacy explicit-key Web request remains compatible but cannot silently
    # fall back to a saved key if consent or credentials are missing.
    provided = payload.model_fields_set
    legacy = bool({"api_key", "consent"} & provided)
    if legacy:
        _local_request(request)
        if payload.api_key is None or payload.consent is not True:
            raise RABError("AI_CONSENT_REQUIRED", "explicit consent and API key are required")
        if payload.request_id is not None:
            _same_origin_ai(request, mutation=True)
    else:
        _same_origin_ai(request, mutation=True)

    selected_name = validated_profile_name(name)
    if not payload.question.strip() or len(payload.question) > 500:
        raise RABError("AI_QUESTION_INVALID", "question must contain 1 to 500 characters")
    services = _services(request)
    services.profiles.get(selected_name)
    if not DIAGNOSIS_GATE.acquire(blocking=False):
        raise RABError("AI_DIAGNOSIS_BUSY", "an AI diagnosis is already running", retryable=True)

    cancel_event = threading.Event()
    secret = ""
    try:
        with _diagnosis_state_lock:
            _active_diagnosis = (request.app, selected_name, payload.request_id, cancel_event)
        if legacy:
            secret = payload.api_key.get_secret_value()
            if not secret.strip() or len(secret) > 512:
                raise RABError("AI_KEY_INVALID", "API key is invalid")
        else:
            try:
                secret = _ai_settings_service(request).load() or ""
            except AISettingsError:
                secret = ""
            if not secret:
                raise RABError("AI_KEY_NOT_CONFIGURED", "configure the API key in settings first")
        if cancel_event.is_set():
            return JSONResponse({"status": "failed", "error_code": "AGENT_DIAGNOSIS_CANCELLED",
                                 "tools": [], "evidence": [], "diagnosis": None},
                                headers={"Cache-Control": "no-store"})
        model = create_deepseek_model(secret)
        args = (services.agent_tool_registry, model, selected_name, safe_question(payload.question, secret), secret)
        # Desktop shutdown can request cancellation even for the old console.
        result = run_web_diagnostics(*args, cancel_event=cancel_event)
        if cancel_event.is_set():
            return JSONResponse({"status": "failed", "error_code": "AGENT_DIAGNOSIS_CANCELLED",
                                 "tools": [], "evidence": [], "diagnosis": None},
                                headers={"Cache-Control": "no-store"})
        return JSONResponse(content=public_result(result, secret), headers={"Cache-Control": "no-store"})
    finally:
        secret = ""
        with _diagnosis_state_lock:
            _active_diagnosis = None
        DIAGNOSIS_GATE.release()


def _authorized_repair(request: Request) -> AuthorizedRepair:
    with _connect_service_lock:
        if not hasattr(request.app.state, "authorized_repair"):
            services = _services(request)
            request.app.state.authorized_repair = AuthorizedRepair(
                services.runtime_manager, services.doctor, services.local_proxy)
        return request.app.state.authorized_repair


@router.post("/repair/{name}/prepare")
def prepare_repair(name: str, payload: RepairPrepareRequest, request: Request) -> JSONResponse:
    _same_origin_ai(request, mutation=True)
    result = _authorized_repair(request).prepare(validated_profile_name(name), payload.action, payload.local_proxy_port)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/repair/{name}/confirm")
def confirm_repair(name: str, payload: RepairConfirmRequest, request: Request) -> JSONResponse:
    _same_origin_ai(request, mutation=True)
    result = _authorized_repair(request).confirm(validated_profile_name(name), payload.confirmation_token, payload.accepted)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/repair/{name}/verify")
def verify_repair(name: str, payload: RepairVerifyRequest, request: Request) -> JSONResponse:
    _same_origin_ai(request, mutation=True)
    result = _authorized_repair(request).verify(validated_profile_name(name), payload.verification_token)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})
