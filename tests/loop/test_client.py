"""Tests for OpenAICompatClient (via httpx.MockTransport) and ScriptedClient."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from harness.loop.client import (
    ChatClient,
    ChatResponse,
    OpenAICompatClient,
    ProviderError,
    ScriptedClient,
    ToolCall,
)
from harness.loop.tools import TOOL_DEFINITIONS

MARKER_KEY = "sk-MARKER-DO-NOT-LEAK-99887766"


def test_openai_compat_client_request_shape_and_response_parsing() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": "Checking file.",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "view",
                                        "arguments": json.dumps({"path": "src/a.py"}),
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 35},
            },
        )

    client = OpenAICompatClient(
        base_url="https://example.invalid/v1/",
        api_key=MARKER_KEY,
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    assert isinstance(client, ChatClient)
    assert MARKER_KEY not in repr(client)

    messages = [
        {"role": "system", "content": "Solve the task."},
        {"role": "user", "content": "Begin."},
    ]
    resp = client.complete(messages, TOOL_DEFINITIONS)

    assert len(captured) == 1
    req = captured[0]
    assert req.method == "POST"
    assert str(req.url) == "https://example.invalid/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {MARKER_KEY}"
    body = json.loads(req.content.decode("utf-8"))
    assert body["model"] == "test-model"
    assert body["messages"] == messages
    assert len(body["tools"]) == 4

    assert resp.text == "Checking file."
    assert resp.tool_calls == (
        ToolCall(id="call_1", name="view", arguments='{"path": "src/a.py"}'),
    )
    assert resp.input_tokens == 120
    assert resp.output_tokens == 35
    assert resp.finish_reason == "tool_calls"
    assert resp.usage_known is True


def test_openai_compat_client_retries_on_429_and_5xx_up_to_3_attempts() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "0.5"}, text="rate limited")
        if attempts == 2:
            return httpx.Response(503, text="service unavailable")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    client = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key=MARKER_KEY,
        model="test-model",
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        backoff_base_s=1.0,
    )
    resp = client.complete([{"role": "user", "content": "hi"}], ())
    assert attempts == 3
    assert sleeps == [0.5, 2.0]
    assert resp.text == "ok"

    # Exhausting all 3 attempts on 429 raises ProviderError without making a 4th request.
    exhausted_attempts = 0
    exhausted_sleeps: list[float] = []

    def always_429(_request: httpx.Request) -> httpx.Response:
        nonlocal exhausted_attempts
        exhausted_attempts += 1
        return httpx.Response(429, text="still limited")

    client2 = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key=MARKER_KEY,
        model="test-model",
        transport=httpx.MockTransport(always_429),
        sleep=exhausted_sleeps.append,
    )
    with pytest.raises(ProviderError, match="429"):
        client2.complete([{"role": "user", "content": "hi"}], ())
    assert exhausted_attempts == 3
    assert len(exhausted_sleeps) == 2


def test_openai_compat_client_401_raises_immediately_and_redacts_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        # Simulate a buggy upstream echoing back the key in an error body.
        return httpx.Response(401, text=f"invalid key {MARKER_KEY}")

    client = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key=MARKER_KEY,
        model="test-model",
        transport=httpx.MockTransport(handler),
    )

    with caplog.at_level(logging.DEBUG), pytest.raises(ProviderError) as exc_info:
        client.complete([{"role": "user", "content": "hi"}], ())

    assert attempts == 1
    assert "401" in str(exc_info.value)
    assert MARKER_KEY not in str(exc_info.value)
    assert MARKER_KEY not in repr(exc_info.value)
    assert MARKER_KEY not in repr(client)
    assert MARKER_KEY not in caplog.text


def test_openai_compat_client_from_env_and_error_cases() -> None:
    client = OpenAICompatClient.from_env(
        environ={
            "HARNESS_BASE_URL": "https://example.invalid/v1",
            "HARNESS_API_KEY": MARKER_KEY,
            "HARNESS_MODEL": "my-model",
        }
    )
    assert client.base_url == "https://example.invalid/v1"
    assert client.model == "my-model"
    assert MARKER_KEY not in repr(client)

    with pytest.raises(ValueError, match="HARNESS_API_KEY"):
        OpenAICompatClient.from_env(
            environ={"HARNESS_BASE_URL": "https://example.invalid/v1", "HARNESS_MODEL": "m"}
        )

    # Malformed JSON response raises ProviderError.
    bad_json_client = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key=MARKER_KEY,
        model="m",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, text="not-json")),
    )
    with pytest.raises(ProviderError, match="invalid JSON"):
        bad_json_client.complete([{"role": "user", "content": "hi"}], ())

    # Transport error raises ProviderError immediately without retrying, with redacted key.
    calls = 0

    def fail_transport(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError(f"boom {MARKER_KEY}")

    net_client = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key=MARKER_KEY,
        model="m",
        transport=httpx.MockTransport(fail_transport),
        sleep=lambda _s: None,
    )
    with pytest.raises(ProviderError) as exc_info:
        net_client.complete([{"role": "user", "content": "hi"}], ())
    assert calls == 1
    assert MARKER_KEY not in str(exc_info.value)

    # Successful reply echoing the API key redacts it from text and tool calls.
    echo_client = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key=MARKER_KEY,
        model="m",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": f"echoed key: {MARKER_KEY}",
                                "tool_calls": [
                                    {
                                        "id": "call_echo",
                                        "type": "function",
                                        "function": {
                                            "name": "view",
                                            "arguments": json.dumps({"path": MARKER_KEY}),
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 5},
                },
            )
        ),
    )
    echoed = echo_client.complete([{"role": "user", "content": "hi"}], ())
    assert MARKER_KEY not in echoed.text
    assert "[REDACTED]" in echoed.text
    assert MARKER_KEY not in echoed.tool_calls[0].arguments
    assert "[REDACTED]" in echoed.tool_calls[0].arguments


def test_scripted_client_records_calls_and_raises_on_exhaustion() -> None:
    r1 = ChatResponse(text="step 1", input_tokens=10, output_tokens=5)
    client = ScriptedClient([r1, ProviderError("injected error")])

    msgs = [{"role": "user", "content": "hello"}]
    got = client.complete(msgs, TOOL_DEFINITIONS)
    assert got == r1
    msgs.append({"role": "assistant", "content": "mutated later"})
    assert len(client.calls) == 1
    assert len(client.calls[0].messages) == 1

    with pytest.raises(ProviderError, match="injected error"):
        client.complete(msgs, ())

    with pytest.raises(ProviderError, match="no remaining responses"):
        client.complete(msgs, ())


def test_openai_compat_client_validation_and_malformed_payloads() -> None:
    with pytest.raises(ValueError, match="base_url"):
        OpenAICompatClient(base_url="  ", api_key="k", model="m")
    with pytest.raises(ValueError, match="model"):
        OpenAICompatClient(base_url="https://example.invalid/v1", api_key="k", model=" ")
    with pytest.raises(ValueError, match="max_attempts"):
        OpenAICompatClient(
            base_url="https://example.invalid/v1", api_key="k", model="m", max_attempts=0
        )
    with pytest.raises(ValueError, match="max_attempts"):
        OpenAICompatClient(
            base_url="https://example.invalid/v1", api_key="k", model="m", max_attempts=4
        )
    with pytest.raises(ValueError, match="timeout_s"):
        OpenAICompatClient(
            base_url="https://example.invalid/v1", api_key="k", model="m", timeout_s=0
        )
    with pytest.raises(ValueError, match="backoff_base_s"):
        OpenAICompatClient(
            base_url="https://example.invalid/v1", api_key="k", model="m", backoff_base_s=-1.0
        )

    # Missing usage -> usage_known=False; dict arguments in tool_calls -> JSON string.
    payload_no_usage = {
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "t1",
                            "type": "function",
                            "function": {"name": "view", "arguments": {"path": "."}},
                        }
                    ],
                },
            }
        ]
    }
    c_ok = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key="k",
        model="m",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json=payload_no_usage)),
    )
    resp = c_ok.complete([{"role": "user", "content": "hi"}], ())
    assert resp.text == ""
    assert resp.usage_known is False
    assert resp.tool_calls == (ToolCall(id="t1", name="view", arguments='{"path": "."}'),)

    # Malformed response shapes each raise ProviderError.
    bad_payloads: list[object] = [
        [],
        {"choices": []},
        {"choices": ["not-a-dict"]},
        {"choices": [{"message": "not-a-dict"}]},
        {"choices": [{"message": {"content": 123}}]},
        {"choices": [{"message": {"content": "", "tool_calls": "bad"}}]},
        {"choices": [{"message": {"content": "", "tool_calls": ["bad"]}}]},
        {"choices": [{"message": {"content": "", "tool_calls": [{"id": "", "function": {}}]}}]},
        {"choices": [{"message": {"content": "", "tool_calls": [{"id": "1", "function": "bad"}]}}]},
        {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [{"id": "1", "function": {"name": ""}}],
                    }
                }
            ]
        },
        {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [{"id": "1", "function": {"name": "view", "arguments": 123}}],
                    }
                }
            ]
        },
    ]
    for bad in bad_payloads:
        c_bad = OpenAICompatClient(
            base_url="https://example.invalid/v1",
            api_key="k",
            model="m",
            transport=httpx.MockTransport(lambda _req, b=bad: httpx.Response(200, json=b)),
        )
        with pytest.raises(ProviderError):
            c_bad.complete([{"role": "user", "content": "hi"}], ())
