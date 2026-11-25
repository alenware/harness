"""Chat-completions client protocol, OpenAI-compatible HTTP client, and scripted test client."""

from __future__ import annotations

import copy
import json
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import httpx

DEFAULT_TIMEOUT_S = 120.0
MAX_ATTEMPTS_CAP = 3
DEFAULT_MAX_ATTEMPTS = MAX_ATTEMPTS_CAP
DEFAULT_BACKOFF_BASE_S = 1.0
MAX_RETRY_AFTER_S = 30.0


class ProviderError(RuntimeError):
    """Raised when the chat-completions provider returns an unrecoverable error."""


@dataclass(frozen=True, slots=True)
class ToolCall:
    """One tool invocation requested by the model."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class ChatResponse:
    """Normalized response from one chat-completions request."""

    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    input_tokens: int = 0
    output_tokens: int = 0
    finish_reason: str = "stop"
    usage_known: bool = True


@runtime_checkable
class ChatClient(Protocol):
    """Minimal chat-completions client interface used by the native agent loop."""

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> ChatResponse: ...


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
    except ValueError:
        return None
    if seconds < 0:
        return None
    return min(seconds, MAX_RETRY_AFTER_S)


def _is_retryable_status(status_code: int) -> bool:
    return status_code == 429 or 500 <= status_code < 600


def _parse_chat_response(data: Any) -> ChatResponse:
    if not isinstance(data, Mapping):
        raise ProviderError("provider response JSON must be an object")

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ProviderError("provider response missing non-empty 'choices'")

    first = choices[0]
    if not isinstance(first, Mapping):
        raise ProviderError("provider response choice[0] is not an object")

    message = first.get("message")
    if not isinstance(message, Mapping):
        raise ProviderError("provider response choice[0] missing 'message' object")

    raw_content = message.get("content")
    if raw_content is None:
        text = ""
    elif isinstance(raw_content, str):
        text = raw_content
    else:
        raise ProviderError(
            f"provider response message.content has unsupported type {type(raw_content).__name__}"
        )

    raw_tool_calls = message.get("tool_calls")
    parsed_calls: list[ToolCall] = []
    if raw_tool_calls is not None:
        if not isinstance(raw_tool_calls, list):
            raise ProviderError("provider response message.tool_calls must be a list")
        for idx, item in enumerate(raw_tool_calls):
            if not isinstance(item, Mapping):
                raise ProviderError(f"provider response tool_calls[{idx}] is not an object")
            call_id = item.get("id")
            func = item.get("function")
            if not isinstance(call_id, str) or not call_id:
                raise ProviderError(f"provider response tool_calls[{idx}] missing string 'id'")
            if not isinstance(func, Mapping):
                raise ProviderError(f"provider response tool_calls[{idx}] missing 'function'")
            name = func.get("name")
            if not isinstance(name, str) or not name:
                raise ProviderError(f"provider response tool_calls[{idx}] missing function 'name'")
            raw_args = func.get("arguments", "")
            if isinstance(raw_args, str):
                arguments = raw_args
            elif isinstance(raw_args, Mapping):
                arguments = json.dumps(dict(raw_args))
            elif raw_args is None:
                arguments = ""
            else:
                raise ProviderError(
                    f"provider response tool_calls[{idx}] has invalid 'arguments' type"
                )
            parsed_calls.append(ToolCall(id=call_id, name=name, arguments=arguments))

    raw_finish = first.get("finish_reason")
    finish_reason = raw_finish if isinstance(raw_finish, str) else ""

    usage = data.get("usage")
    if isinstance(usage, Mapping):
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        if (
            isinstance(prompt_tokens, int)
            and not isinstance(prompt_tokens, bool)
            and isinstance(completion_tokens, int)
            and not isinstance(completion_tokens, bool)
        ):
            input_tokens = max(0, prompt_tokens)
            output_tokens = max(0, completion_tokens)
            usage_known = True
        else:
            input_tokens = 0
            output_tokens = 0
            usage_known = False
    else:
        input_tokens = 0
        output_tokens = 0
        usage_known = False

    return ChatResponse(
        text=text,
        tool_calls=tuple(parsed_calls),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        finish_reason=finish_reason,
        usage_known=usage_known,
    )


class OpenAICompatClient:
    """OpenAI-compatible HTTP chat-completions client using ``httpx``."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_base_s: float = DEFAULT_BACKOFF_BASE_S,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not base_url.strip():
            raise ValueError("base_url must be non-empty")
        if not model.strip():
            raise ValueError("model must be non-empty")
        if max_attempts < 1 or max_attempts > MAX_ATTEMPTS_CAP:
            raise ValueError(
                f"max_attempts must be between 1 and {MAX_ATTEMPTS_CAP}, got {max_attempts}"
            )
        if timeout_s <= 0:
            raise ValueError(f"timeout_s must be > 0, got {timeout_s}")
        if backoff_base_s < 0:
            raise ValueError(f"backoff_base_s must be >= 0, got {backoff_base_s}")

        self._base_url = base_url.strip().rstrip("/")
        self._api_key = api_key
        self._model = model.strip()
        self._timeout_s = timeout_s
        self._max_attempts = max_attempts
        self._backoff_base_s = backoff_base_s
        self._transport = transport
        self._sleep = sleep

    @classmethod
    def from_env(
        cls,
        *,
        environ: Mapping[str, str] | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_base_s: float = DEFAULT_BACKOFF_BASE_S,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> OpenAICompatClient:
        """Build a client from the environment variables documented in ``.env.example``."""
        env = os.environ if environ is None else environ
        base_url = env.get("HARNESS_BASE_URL", "").strip()
        api_key = env.get("HARNESS_API_KEY", "").strip()
        model = env.get("HARNESS_MODEL", "").strip()

        missing: list[str] = []
        if not base_url:
            missing.append("HARNESS_BASE_URL")
        if not api_key:
            missing.append("HARNESS_API_KEY")
        if not model:
            missing.append("HARNESS_MODEL")
        if missing:
            raise ValueError(
                f"Missing required environment variable(s) for native backend: {', '.join(missing)}"
            )

        return cls(
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout_s=timeout_s,
            max_attempts=max_attempts,
            backoff_base_s=backoff_base_s,
            transport=transport,
            sleep=sleep,
        )

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def model(self) -> str:
        return self._model

    @property
    def endpoint(self) -> str:
        return f"{self._base_url}/chat/completions"

    def __repr__(self) -> str:
        # Never expose the API key in repr output.
        return f"OpenAICompatClient(base_url={self._base_url!r}, model={self._model!r})"

    def sanitize_text(self, text: str) -> str:
        """Replace any exact occurrence of the configured API key with ``[REDACTED]``."""
        if self._api_key:
            return text.replace(self._api_key, "[REDACTED]")
        return text

    def _sanitize(self, text: str) -> str:
        return self.sanitize_text(text)

    def _sanitize_response(self, response: ChatResponse) -> ChatResponse:
        if not self._api_key:
            return response
        return ChatResponse(
            text=self._sanitize(response.text),
            tool_calls=tuple(
                ToolCall(
                    id=self._sanitize(tc.id),
                    name=self._sanitize(tc.name),
                    arguments=self._sanitize(tc.arguments),
                )
                for tc in response.tool_calls
            ),
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            finish_reason=self._sanitize(response.finish_reason),
            usage_known=response.usage_known,
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _client_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"timeout": self._timeout_s}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return kwargs

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> ChatResponse:
        """POST ``/chat/completions`` with retry on 429 and 5xx (at most ``max_attempts``)."""
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [dict(msg) for msg in messages],
        }
        if tools:
            payload["tools"] = [dict(tool) for tool in tools]

        last_error = "provider request failed"
        with httpx.Client(**self._client_kwargs()) as http:
            for attempt in range(self._max_attempts):
                try:
                    response = http.post(self.endpoint, headers=self._headers(), json=payload)
                except httpx.HTTPError as exc:
                    last_error = self._sanitize(
                        f"HTTP transport error ({type(exc).__name__}): {exc}"
                    )
                    raise ProviderError(last_error) from None

                if response.status_code == 200:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        raise ProviderError(
                            self._sanitize(f"provider returned invalid JSON: {exc}")
                        ) from None
                    try:
                        parsed = _parse_chat_response(data)
                    except ProviderError as exc:
                        raise ProviderError(self._sanitize(str(exc))) from None
                    return self._sanitize_response(parsed)

                snippet = self._sanitize(response.text.strip()[:500])
                detail = f": {snippet}" if snippet else ""
                last_error = f"provider returned HTTP {response.status_code}{detail}"

                if _is_retryable_status(response.status_code) and attempt + 1 < self._max_attempts:
                    retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                    delay = (
                        retry_after
                        if retry_after is not None
                        else self._backoff_base_s * (2**attempt)
                    )
                    self._sleep(delay)
                    continue

                raise ProviderError(last_error)

        raise ProviderError(last_error)


@dataclass(frozen=True, slots=True)
class RecordedCall:
    """Deep copy of arguments passed to ``ScriptedClient.complete``."""

    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]


class ScriptedClient:
    """Deterministic ``ChatClient`` returning a prepared sequence of responses for tests."""

    def __init__(
        self,
        responses: Sequence[ChatResponse | BaseException],
        *,
        model: str = "scripted",
    ) -> None:
        self._responses: list[ChatResponse | BaseException] = list(responses)
        self._index = 0
        self._model = model
        self.calls: list[RecordedCall] = []

    @property
    def model(self) -> str:
        return self._model

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> ChatResponse:
        self.calls.append(
            RecordedCall(
                messages=copy.deepcopy([dict(m) for m in messages]),
                tools=copy.deepcopy([dict(t) for t in tools]),
            )
        )
        if self._index >= len(self._responses):
            raise ProviderError("ScriptedClient has no remaining responses")
        item = self._responses[self._index]
        self._index += 1
        if isinstance(item, BaseException):
            raise item
        return item
