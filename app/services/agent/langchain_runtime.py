"""LangChain orchestration with local tool and evidence enforcement."""
from __future__ import annotations

from typing import Literal
import openai

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ModelCallLimitMiddleware
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain.agents.structured_output import StructuredOutputError, ToolStrategy
from langchain_core.messages import AIMessage
from langsmith import tracing_context
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, ConfigDict, Field

from app.services.agent.agent_contract import AgentObservation, AgentRunResult
from app.services.agent.langchain_tool_bridge import LangChainToolBridge
from app.services.ai.diagnosis import DiagnosisValidationError, StructuredDiagnosis, validate_diagnosis_against_evidence
from app.services.agent.agent_runner import _parse_evidence
from app.services.agent.run_control import RunControl, RunInterrupted


class DiagnosisOutput(BaseModel):
    """A diagnosis grounded in evidence returned by the diagnostic tools."""
    model_config = ConfigDict(extra="forbid", strict=True)
    summary: str = Field(min_length=1, max_length=1000)
    diagnosis_stage: str = Field(description="An evidence ID or its dotted stage prefix; unknown only for unknown verdict")
    verdict: Literal["fault", "healthy", "unknown"]
    evidence_ids: list[str] = Field(min_length=1, max_length=20)
    possible_causes: list[str] = Field(max_length=10)
    recommended_actions: list[str] = Field(max_length=10)
    confidence: Literal["low", "medium", "high"]


class _SingleCall(AgentMiddleware):
    def __init__(self, control):
        self.control = control

    def wrap_model_call(self, request, handler):
        self.control.check()
        response = handler(request)
        self.control.check()
        for message in response.result:
            if isinstance(message, AIMessage) and (len(message.tool_calls) > 1 or message.invalid_tool_calls):
                raise _InvalidToolCalls()
        return response


class _InvalidToolCalls(Exception):
    pass


def run_langchain_diagnostics(registry, model, profile_name, question, secret, *, max_model_calls=None, cancel_event=None, deadline_seconds=120, clock=None):
    # Imported lazily so that legacy CLI usage does not depend on this execution path.
    from app.services.agent.web_diagnostics import ALIAS, ALLOWED_TOOLS, _safe_evidence, _safe_metrics, safe_question

    control = RunControl(cancel_event, timeout_seconds=deadline_seconds,
                         guard_repeated_tools=max_model_calls is None, clock=clock)
    observations = []
    evidence = {}
    evidence_statuses = {}

    def sanitize(name, result):
        raw = result.get("data") if isinstance(result.get("data"), dict) else {}
        data = {}
        if name == "list_application_targets":
            data["targets"] = raw.get("targets", [])
        metrics = _safe_metrics(name, raw)
        if metrics:
            data["metrics"] = metrics
        safe_items = []
        entries = raw.get("evidence", [])
        ok = result.get("ok") is True
        if ok and isinstance(entries, list):
            for item in entries[:100]:
                if not isinstance(item, dict):
                    continue
                try:
                    candidate = _parse_evidence(item)
                    safe = _safe_evidence(candidate)
                except (TypeError, ValueError):
                    continue
                if safe:
                    evidence[safe.id] = safe
                    evidence_statuses.setdefault(safe.id, set()).add(safe.status)
                    safe_items.append(safe.to_dict())
        if safe_items:
            data["evidence"] = safe_items
        observations.append(AgentObservation(name, {"profile_name": ALIAS}, ok, data, None,
                                             "Tool completed" if ok else "Tool failed"))
        return {"ok": ok, "data": data, "error_code": None if ok else "TOOL_FAILED"}

    bridge = LangChainToolBridge(registry, profile_name, sanitize, profile_alias=ALIAS, allowed_names=ALLOWED_TOOLS, control=control)
    middleware = [_SingleCall(control)]
    # An explicit test/harness-only limit retains the budget acceptance contract.
    # The production default is governed by time, cancel and progress checks.
    if max_model_calls is not None:
        middleware.append(ModelCallLimitMiddleware(run_limit=max_model_calls, exit_behavior="error"))
    try:
        control.check()
        graph = create_agent(
            model=model,
            tools=bridge.build_tools(),
            system_prompt=("Diagnose using only the provided read-only tools. Use selected_profile. "
                           "Call at most one tool at a time. Application targets are opaque aliases. "
                           "Cite only evidence IDs returned by tools. A fault verdict requires cited FAIL evidence at the exact stage or a dotted child. "
                           "A healthy verdict requires cited PASS evidence and no related FAIL or SKIP. "
                           "Use unknown verdict, unknown stage and low confidence if insufficient. Do not infer untested health."),
            response_format=ToolStrategy(DiagnosisOutput, handle_errors=False),
            middleware=middleware,
        )
        with tracing_context(enabled=False):
            output = graph.invoke({"messages": [{"role": "user", "content": safe_question(question, secret).replace(profile_name, "[PROFILE]")}]},
                                  config={"recursion_limit": 256})
        control.check()
        value = output.get("structured_response")
        if not isinstance(value, DiagnosisOutput):
            raise ValueError("missing diagnosis")
        diagnosis = StructuredDiagnosis(summary=safe_question(value.summary, secret).replace(profile_name, "[PROFILE]"),
            diagnosis_stage=value.diagnosis_stage, evidence_ids=tuple(value.evidence_ids),
            possible_causes=tuple(safe_question(x, secret).replace(profile_name, "[PROFILE]") for x in value.possible_causes),
            recommended_actions=tuple(safe_question(x, secret).replace(profile_name, "[PROFILE]") for x in value.recommended_actions),
            confidence=value.confidence, verdict=value.verdict)
        validate_diagnosis_against_evidence(diagnosis, evidence.values())
        return AgentRunResult("completed", diagnosis, tuple(observations), len(observations))
    except RunInterrupted as exc:
        return AgentRunResult("failed", None, tuple(observations), len(observations), exc.code, exc.message)
    except (openai.APITimeoutError, TimeoutError):
        return AgentRunResult("failed", None, tuple(observations), len(observations),
                              "AGENT_MODEL_TIMEOUT", "AI model request timed out")
    except openai.APIStatusError as exc:
        # Classify using fixed codes and messages; never expose the provider body.
        from app.infrastructure.ai.openai_compatible_agent_model import _classify_status
        code, message, _ = _classify_status(exc.status_code, exc.body)
        return AgentRunResult("failed", None, tuple(observations), len(observations), code, message)
    except openai.APIConnectionError:
        return AgentRunResult("failed", None, tuple(observations), len(observations),
                              "AGENT_MODEL_CONNECTION_FAILED", "AI model connection failed")
    except (ModelCallLimitExceededError, GraphRecursionError):
        return AgentRunResult("failed", None, tuple(observations), len(observations),
                              "AGENT_MAX_STEPS", "AI diagnosis reached its execution limit")
    except _InvalidToolCalls:
        return AgentRunResult("failed", None, tuple(observations), len(observations),
                              "AGENT_MODEL_INVALID_RESPONSE", "AI model returned invalid tool calls")
    except (DiagnosisValidationError, StructuredOutputError, ValueError):
        # Missing or invalid model structure is never presented as a model
        # diagnosis. Use only evidence accepted in this very run; no retries
        # and no additional model calls or tool execution.
        return _incomplete_diagnosis(observations, evidence, evidence_statuses)
    except Exception:
        return AgentRunResult("failed", None, tuple(observations), len(observations),
                              "AGENT_DIAGNOSIS_FAILED", "AI diagnosis failed or was not grounded")


def _incomplete_diagnosis(observations, evidence, evidence_statuses):
    error_code = "AGENT_DIAGNOSIS_INVALID"
    message = "AI diagnosis is invalid or not grounded"
    if not evidence:
        return AgentRunResult("failed", None, tuple(observations), len(observations), error_code, message)
    # A single exact failing evidence ID can support that narrow fault.
    # Conflicting repeated observations, multiple failing IDs, and PASS/SKIP
    # alone do not justify another verdict. Never infer untested health.
    conflict = any(len(statuses) != 1 for statuses in evidence_statuses.values())
    failing_ids = [key for key, statuses in evidence_statuses.items() if statuses == {"FAIL"}]
    stage = failing_ids[0] if len(failing_ids) == 1 and not conflict else "unknown"
    diagnosis = StructuredDiagnosis(
        summary="\u57fa\u7840\u8bca\u65ad\uff08\u57fa\u4e8e\u5df2\u5b8c\u6210\u68c0\u6d4b\uff0cAI\u62a5\u544a\u672a\u5b8c\u6210\uff09",
        diagnosis_stage=stage,
        evidence_ids=tuple(sorted(evidence)),
        possible_causes=(),
        recommended_actions=("\u6838\u5bf9\u4e0b\u65b9\u5df2\u5b8c\u6210\u7684\u68c0\u6d4b\u8bc1\u636e\u3002", "\u5982\u9700\u91cd\u65b0\u6838\u9a8c\uff0c\u8bf7\u624b\u52a8\u8fd0\u884c\u8bca\u65ad\uff1b\u4e0d\u4f1a\u81ea\u52a8\u6267\u884c\u6216\u91cd\u590d\u8c03\u7528\u6a21\u578b\u3002"),
        confidence="low",
        verdict="unknown" if stage == "unknown" else "fault",
    )
    validate_diagnosis_against_evidence(diagnosis, evidence.values())
    return AgentRunResult("partial", diagnosis, tuple(observations), len(observations), error_code, message)
