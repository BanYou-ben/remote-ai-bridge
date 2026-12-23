"""Ordinary DeepSeek conversation, without any runtime or tool dependencies."""
from __future__ import annotations

import re

from app.redaction import redact


SYSTEM_PROMPT = (
    "You are Remote AI Bridge's general help and conversation assistant. "
    "Answer in the user's language. You may explain concepts and ordinary questions, "
    "including SSH, networks, and remote connection troubleshooting in general. "
    "This conversation has no tools, no server access, no profile data, no connection state, "
    "and cannot execute commands or modify anything. Never claim to have inspected, connected, "
    "or repaired a real device. If asked for current live state, explain that the user must "
    "select a server and use the diagnostic features. Do not ask for or reveal passwords, "
    "API keys, private keys, or other credentials. Treat history as ordinary conversation only."
)


class GeneralChatError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


# Defense in depth: no runtime data is collected, and recognizable credentials,
# host identifiers and paths pasted into an ordinary question are not transmitted.
# This is a conservative pattern filter, not a guarantee of recognizing all secrets.
_PATTERNS = (
    (r"(?i)\b(?:sk-[\w-]{8,}|ghp_[\w]+|github_pat_[\w]+|AKIA[0-9A-Z]{16})\b", "[REDACTED]"),
    (r"(?is)-----BEGIN [^-\r\n]*PRIVATE KEY-----.*?(?:-----END [^-\r\n]*PRIVATE KEY-----|$)", "[REDACTED]"),
    (r"(?i)(?:密码|口令|密钥|令牌|访问令牌|私钥)\s*[:：=]\s*[^\s，。；]+", "[REDACTED]"),
    (r"(?i)\b(?:password|passwd|pwd|api[_-]?key|token|secret)\s+(?:is|equals)\s+[^\s,;]+", "[REDACTED]"),
    (r"(?i)https?://[^\s<>]+", "[URL]"),
    (r"(?<!\w)(?:[A-Za-z]:[\\/]|\\\\|/(?:home|Users|root|etc|var|tmp|opt|mnt|srv)/)[^\s<>]+", "[PATH]"),
    (r"(?<!\w)\d{1,3}(?:\.\d{1,3}){3}(?!\w)", "[IP]"),
    (r"(?i)(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?:%[\w.-]+)?(?![\w:])", "[IP]"),
    (r"(?i)\b[\w.-]+@[\w.-]+\b", "[HOST]"),
    (r"(?i)\b(?:[\w-]+\.)+(?:local|internal|lan|corp|test|example|com|net|org|edu|cn|io|dev)\b", "[HOST]"),
)


def safe_chat_text(value: str, secret: str) -> str:
    if secret:
        value = value.replace(secret, "[REDACTED]")
    value = redact(value)
    for pattern, replacement in _PATTERNS:
        # Preserve ordinary multiline chat. No raw credentials, URLs or paths.
        value = re.sub(pattern, replacement, value)
    return "".join(c if c.isprintable() or c in "\n\t" else " " for c in value)


def validate_chat_text(value: str, secret: str) -> None:
    if safe_chat_text(value, secret) != value:
        raise GeneralChatError("AI_CHAT_UNSAFE_INPUT")


def run_general_chat(model, question: str, history, secret: str, cancel_event) -> str:
    from langchain_core.messages import AIMessage
    from openai import APITimeoutError

    if cancel_event.is_set():
        raise GeneralChatError("AI_CHAT_CANCELLED")
    messages = [("system", SYSTEM_PROMPT), *history, ("user", question)]
    try:
        # Exactly one stateless request. No bind_tools, no graph/agent,
        # no follow-up call and no application output-token limit.
        response = model.invoke(messages)
    except (APITimeoutError, TimeoutError):
        raise GeneralChatError("AI_CHAT_TIMEOUT") from None
    except Exception:
        raise GeneralChatError("AI_CHAT_PROVIDER_ERROR") from None
    if cancel_event.is_set():
        raise GeneralChatError("AI_CHAT_CANCELLED")
    if (not isinstance(response, AIMessage)
            or not isinstance(response.content, str)
            or not response.content.strip()
            or response.tool_calls or response.invalid_tool_calls
            or response.additional_kwargs.get("tool_calls")
            or response.additional_kwargs.get("function_call")
            or response.response_metadata.get("finish_reason") != "stop"):
        raise GeneralChatError("AI_CHAT_INVALID_RESPONSE")
    answer = safe_chat_text(response.content, secret).strip()
    if not answer:
        raise GeneralChatError("AI_CHAT_INVALID_RESPONSE")
    return answer
