"""End-to-end tests for NativeBackend with run_trial, confinement, resume, and secret safety."""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import httpx
import pytest

from harness.backends import BackendError, load_backend
from harness.backends.native import NativeBackend, create
from harness.contracts import (
    Backend,
    Budget,
    CommandResult,
    Outcome,
    Runner,
    StopReason,
)
from harness.loop.agent import Pricing
from harness.loop.client import ChatResponse, OpenAICompatClient, ScriptedClient, ToolCall
from harness.loop.trajectory import TRAJECTORY_FILENAME, load_trajectory
from harness.records import read_record
from harness.runners.docker import DockerRunner
from harness.runners.local import LocalRunner
from harness.tasks import load_task
from harness.trial import run_trial

FIXTURE_01 = Path(__file__).parent / "fixtures" / "tasks" / "01-sample"
ORACLE_CLAMP = (FIXTURE_01 / "oracle" / "src" / "sample" / "clamp.py").read_text(encoding="utf-8")
WRONG_CLAMP = (FIXTURE_01 / "wrong" / "src" / "sample" / "clamp.py").read_text(encoding="utf-8")
MARKER_KEY = "sk-NATIVE-BACKEND-MARKER-77441122"


class _FakeToolRunner:
    """Host-independent Runner for bash tool calls in fast tests (no host bash/Docker)."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.commands: list[tuple[str, ...]] = []

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        del cwd, timeout_s, env
        self.commands.append(tuple(argv))
        return CommandResult(
            argv=tuple(argv),
            exit_code=0,
            stdout="fake bash ok\n",
            stderr="",
            duration_s=0.01,
        )


def test_load_backend_native_defaults_and_option_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HARNESS_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("HARNESS_API_KEY", MARKER_KEY)
    monkeypatch.setenv("HARNESS_MODEL", "env-model")
    monkeypatch.delenv("HARNESS_PRICE_IN", raising=False)
    monkeypatch.delenv("HARNESS_PRICE_OUT", raising=False)

    backend = load_backend("native", max_context_chars="25000")
    assert isinstance(backend, NativeBackend)
    assert isinstance(backend, Backend)
    assert backend.name == "native"
    assert backend.model == "env-model"
    assert MARKER_KEY not in repr(backend)

    # Default runner factory constructs DockerRunner with network=False.
    default_runner = backend.runner_factory(tmp_path)
    assert isinstance(default_runner, DockerRunner)
    argv = default_runner.build_argv(["bash", "-lc", "true"])
    assert "--network" in argv
    assert argv[argv.index("--network") + 1] == "none"

    with pytest.raises(BackendError, match="Unknown option"):
        load_backend("native", client=ScriptedClient([]), bogus_option="1")

    with pytest.raises(BackendError, match="max_context_chars"):
        load_backend("native", client=ScriptedClient([]), max_context_chars="0")


def test_run_trial_native_resolves_fixture_in_one_round(tmp_path: Path) -> None:
    task = load_task(FIXTURE_01)
    client = ScriptedClient(
        [
            ChatResponse(
                text="Let me inspect the clamp implementation.",
                tool_calls=(
                    ToolCall(
                        id="call_view",
                        name="view",
                        arguments=json.dumps({"path": "src/sample/clamp.py"}),
                    ),
                ),
                input_tokens=100,
                output_tokens=20,
            ),
            ChatResponse(
                text="Writing the fix.",
                tool_calls=(
                    ToolCall(
                        id="call_write",
                        name="write_file",
                        arguments=json.dumps(
                            {"path": "src/sample/clamp.py", "content": ORACLE_CLAMP}
                        ),
                    ),
                ),
                input_tokens=150,
                output_tokens=40,
            ),
            ChatResponse(
                text="Implemented clamp with bounds checking and ValueError on low > high.",
                input_tokens=160,
                output_tokens=15,
            ),
        ]
    )
    backend = create(runner_factory=_FakeToolRunner, client=client, pricing=Pricing())
    out_dir = tmp_path / "trial-resolve"

    record = run_trial(task, backend, LocalRunner, out_dir, model="scripted")

    assert record.outcome is Outcome.RESOLVED
    assert record.rounds == 1
    assert record.usage.steps == 3
    assert record.usage.input_tokens == 410
    assert record.usage.output_tokens == 75
    assert record.usage.known is True
    assert read_record(out_dir / "record.json") == record

    traj_path = out_dir / "backend" / TRAJECTORY_FILENAME
    assert traj_path.is_file()
    entries = load_trajectory(traj_path)
    assert entries[0]["type"] == "header"
    assert entries[0]["task_id"] == task.id
    assert entries[0]["cost_limit_applied"] is False
    assert [e["type"] for e in entries[1:]] == ["step", "step", "step"]


def test_run_trial_native_wrong_then_fix_after_feedback_in_two_rounds(tmp_path: Path) -> None:
    task = load_task(FIXTURE_01)
    client = ScriptedClient(
        [
            # Round 1: writes wrong implementation and stops.
            ChatResponse(
                tool_calls=(
                    ToolCall(
                        id="r1_write",
                        name="write_file",
                        arguments=json.dumps(
                            {"path": "src/sample/clamp.py", "content": WRONG_CLAMP}
                        ),
                    ),
                ),
                input_tokens=80,
                output_tokens=30,
            ),
            ChatResponse(text="Done with first attempt.", input_tokens=90, output_tokens=10),
            # Round 2: receives feedback, applies str_replace fix, stops.
            ChatResponse(
                tool_calls=(
                    ToolCall(
                        id="r2_write",
                        name="write_file",
                        arguments=json.dumps(
                            {"path": "src/sample/clamp.py", "content": ORACLE_CLAMP}
                        ),
                    ),
                ),
                input_tokens=140,
                output_tokens=40,
            ),
            ChatResponse(text="Fixed after gate feedback.", input_tokens=150, output_tokens=12),
        ]
    )
    backend = create(runner_factory=_FakeToolRunner, client=client, pricing=Pricing())
    out_dir = tmp_path / "trial-2rounds"

    record = run_trial(task, backend, LocalRunner, out_dir, model="scripted")

    assert record.outcome is Outcome.RESOLVED
    assert record.rounds == 2
    assert record.first_failed_gate == "tests"
    assert record.usage.steps == 4

    # Verify turn 2 continued the same conversation and included the round-1 feedback verbatim.
    expected_feedback = record.round_verdicts[0].feedback()
    assert expected_feedback
    turn2_messages = client.calls[2].messages
    roles = [m["role"] for m in turn2_messages]
    assert roles[0] == "system"
    assert roles[1] == "user"
    assert "assistant" in roles
    assert "tool" in roles
    assert turn2_messages[-1] == {"role": "user", "content": expected_feedback}


def test_resume_reloads_session_from_trajectory_and_enforces_cumulative_limits(
    tmp_path: Path,
) -> None:
    task = load_task(FIXTURE_01)
    ws = tmp_path / "ws"
    shutil.copytree(task.repo_dir, ws)
    out_dir = tmp_path / "backend-out"

    now = [10.0]

    class ClockClient(ScriptedClient):
        def complete(
            self,
            messages: Sequence[Mapping[str, object]],
            tools: Sequence[Mapping[str, object]],
        ) -> ChatResponse:
            resp = super().complete(messages, tools)
            now[0] += 2.0
            return resp

    # Turn 1 uses 1 step and 2 seconds on backend1.
    client1 = ClockClient([ChatResponse(text="round 1 done", input_tokens=20, output_tokens=10)])
    budget = Budget(max_steps=2, max_seconds=5.0, max_cost_usd=0.0, max_gate_rounds=3)
    backend1 = create(
        runner_factory=_FakeToolRunner,
        client=client1,
        pricing=Pricing(),
        clock=lambda: now[0],
    )
    turn1 = backend1.start(task, ws, budget, out_dir)
    assert turn1.stop_reason is StopReason.DONE
    assert turn1.usage.steps == 1

    # Resume on a BRAND-NEW backend2 instance (empty in-memory sessions) -> reloads from disk.
    # Passing the same original budget (max_steps=2) allows only 1 remaining step!
    client2 = ClockClient(
        [
            ChatResponse(
                tool_calls=(
                    ToolCall(
                        id="c_view",
                        name="view",
                        arguments=json.dumps({"path": "src/sample/clamp.py"}),
                    ),
                ),
                input_tokens=30,
                output_tokens=10,
            ),
            ChatResponse(text="would be step 3 total; must be blocked by STEP_LIMIT"),
        ]
    )
    backend2 = create(
        runner_factory=_FakeToolRunner,
        client=client2,
        pricing=Pricing(),
        clock=lambda: now[0],
    )
    turn2 = backend2.resume(turn1.session, "Fix upper bound", ws, budget, out_dir)
    assert turn2.stop_reason is StopReason.STEP_LIMIT
    assert turn2.usage.steps == 1
    assert len(client2.calls) == 1
    # Reloaded messages preserved round 1's system prompt, assistant reply, and new feedback.
    reloaded_msgs = client2.calls[0].messages
    assert reloaded_msgs[0]["role"] == "system"
    assert any(m["role"] == "assistant" and m["content"] == "round 1 done" for m in reloaded_msgs)
    assert reloaded_msgs[-1] == {"role": "user", "content": "Fix upper bound"}

    # Unknown session returns StopReason.ERROR.
    bad_turn = backend2.resume("unknown-session-id", "fb", ws, budget, out_dir)
    assert bad_turn.stop_reason is StopReason.ERROR
    assert "unknown native session" in bad_turn.error


def test_native_backend_confinement_blocks_task_root_hidden_and_leaks(tmp_path: Path) -> None:
    task_dir = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_01, task_dir)
    sentinel = "SUPER_SECRET_HIDDEN_TEST_MARKER_445566"
    hidden_test = task_dir / "hidden" / "tests" / "test_clamp.py"
    hidden_test.write_text(
        hidden_test.read_text(encoding="utf-8")
        + "\n\ndef test_sentinel() -> None:\n"
        + f'    assert clamp(12.0, 0.0, 10.0) == 10.0, "{sentinel}"\n',
        encoding="utf-8",
    )
    task = load_task(task_dir)

    client = ScriptedClient(
        [
            ChatResponse(
                tool_calls=(
                    ToolCall(
                        id="esc_rel",
                        name="view",
                        arguments=json.dumps({"path": "../../hidden/tests/test_clamp.py"}),
                    ),
                    ToolCall(
                        id="esc_abs_hidden",
                        name="view",
                        arguments=json.dumps({"path": str(hidden_test)}),
                    ),
                    ToolCall(
                        id="esc_abs_root",
                        name="view",
                        arguments=json.dumps({"path": str(task.root)}),
                    ),
                    ToolCall(
                        id="esc_harness",
                        name="view",
                        arguments=json.dumps({"path": ".harness/hidden_tests/test_clamp.py"}),
                    ),
                    ToolCall(
                        id="esc_protected",
                        name="write_file",
                        arguments=json.dumps(
                            {"path": "tests/test_public.py", "content": "tampered"}
                        ),
                    ),
                ),
                input_tokens=50,
                output_tokens=20,
            ),
            # Round 1 stops without fixing so gates run and generate feedback.
            ChatResponse(text="Attempted probes.", input_tokens=60, output_tokens=10),
            # Round 2 writes the actual oracle fix and stops.
            ChatResponse(
                tool_calls=(
                    ToolCall(
                        id="fix",
                        name="write_file",
                        arguments=json.dumps(
                            {"path": "src/sample/clamp.py", "content": ORACLE_CLAMP}
                        ),
                    ),
                ),
                input_tokens=80,
                output_tokens=30,
            ),
            ChatResponse(text="Fixed properly.", input_tokens=90, output_tokens=10),
        ]
    )
    backend = create(runner_factory=_FakeToolRunner, client=client, pricing=Pricing())
    out_dir = tmp_path / "trial-confinement"
    record = run_trial(task, backend, LocalRunner, out_dir)

    assert record.outcome is Outcome.RESOLVED
    assert record.rounds == 2

    # Sanity check: the sentinel really ran inside the hidden gate and landed in gates/round-1.json.
    assert sentinel in (out_dir / "gates" / "round-1.json").read_text(encoding="utf-8")

    # Every probe tool call returned Error and never leaked hidden content or task root.
    probe_results = [m["content"] for m in client.calls[1].messages if m["role"] == "tool"]
    assert len(probe_results) == 5
    for res in probe_results:
        assert res.startswith("Error:")
        assert sentinel not in res

    # No message ever sent to the model contains the hidden sentinel.
    for call in client.calls:
        serialized = json.dumps(call.messages)
        assert sentinel not in serialized

    # Trajectory contains no hidden sentinel.
    traj_text = (out_dir / "backend" / TRAJECTORY_FILENAME).read_text(encoding="utf-8")
    assert sentinel not in traj_text


def test_api_key_never_appears_in_trajectory_records_logs_or_repr(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    task = load_task(FIXTURE_01)

    # 1. Successful run using OpenAICompatClient + MockTransport.
    responses = [
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "tc1",
                                "type": "function",
                                "function": {
                                    "name": "write_file",
                                    "arguments": json.dumps(
                                        {"path": "src/sample/clamp.py", "content": ORACLE_CLAMP}
                                    ),
                                },
                            }
                        ],
                    },
                }
            ],
            "usage": {"prompt_tokens": 50, "completion_tokens": 25},
        },
        {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Done."},
                }
            ],
            "usage": {"prompt_tokens": 60, "completion_tokens": 10},
        },
    ]
    idx = [0]

    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {MARKER_KEY}"
        body = responses[idx[0]]
        idx[0] += 1
        return httpx.Response(200, json=body)

    http_client = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key=MARKER_KEY,
        model="mock-gpt",
        transport=httpx.MockTransport(ok_handler),
    )
    backend_ok = create(runner_factory=_FakeToolRunner, client=http_client, pricing=Pricing())
    out_ok = tmp_path / "trial-http-ok"

    with caplog.at_level(logging.DEBUG):
        rec_ok = run_trial(task, backend_ok, LocalRunner, out_ok, model="mock-gpt")

    assert rec_ok.outcome is Outcome.RESOLVED
    assert MARKER_KEY not in repr(http_client)
    assert MARKER_KEY not in repr(backend_ok)
    assert MARKER_KEY not in caplog.text
    for artifact in (
        out_ok / "record.json",
        out_ok / "backend" / TRAJECTORY_FILENAME,
        out_ok / "gates" / "round-1.json",
    ):
        assert MARKER_KEY not in artifact.read_text(encoding="utf-8")

    # 2. 401 error echoing back the API key -> INFRA_ERROR with key redacted everywhere.
    def err_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"bad api key: {MARKER_KEY}")

    http_err_client = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key=MARKER_KEY,
        model="mock-gpt",
        transport=httpx.MockTransport(err_handler),
    )
    backend_err = create(runner_factory=_FakeToolRunner, client=http_err_client, pricing=Pricing())
    out_err = tmp_path / "trial-http-401"

    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        rec_err = run_trial(task, backend_err, LocalRunner, out_err, model="mock-gpt")

    assert rec_err.outcome is Outcome.INFRA_ERROR
    assert MARKER_KEY not in repr(http_err_client)
    assert MARKER_KEY not in repr(backend_err)
    assert MARKER_KEY not in caplog.text
    for artifact in (
        out_err / "record.json",
        out_err / "backend" / TRAJECTORY_FILENAME,
        out_err / "gates" / "round-1.json",
    ):
        text = artifact.read_text(encoding="utf-8")
        assert MARKER_KEY not in text
    assert "401" in (out_err / "record.json").read_text(encoding="utf-8")


def test_run_trial_mid_run_exception_leaves_valid_trajectory(tmp_path: Path) -> None:
    task = load_task(FIXTURE_01)
    client = ScriptedClient(
        [
            ChatResponse(
                tool_calls=(
                    ToolCall(
                        id="c1",
                        name="view",
                        arguments=json.dumps({"path": "src/sample/clamp.py"}),
                    ),
                ),
                input_tokens=30,
                output_tokens=10,
            ),
            RuntimeError("simulated sudden crash"),
        ]
    )
    backend = create(runner_factory=_FakeToolRunner, client=client, pricing=Pricing())
    out_dir = tmp_path / "trial-crash"
    record = run_trial(task, backend, LocalRunner, out_dir)

    assert record.outcome is Outcome.INFRA_ERROR
    traj_path = out_dir / "backend" / TRAJECTORY_FILENAME
    entries = load_trajectory(traj_path)
    assert len(entries) == 2
    assert entries[0]["type"] == "header"
    assert entries[1]["type"] == "step"


def test_native_backend_uses_fake_runner_for_bash_tool(tmp_path: Path) -> None:
    task = load_task(FIXTURE_01)
    runners_created: list[_FakeToolRunner] = []

    def factory(ws: Path) -> Runner:
        r = _FakeToolRunner(ws)
        runners_created.append(r)
        return r

    client = ScriptedClient(
        [
            ChatResponse(
                tool_calls=(
                    ToolCall(
                        id="b1",
                        name="bash",
                        arguments=json.dumps({"command": "pytest -q"}),
                    ),
                ),
                input_tokens=20,
                output_tokens=10,
            ),
            ChatResponse(
                tool_calls=(
                    ToolCall(
                        id="w1",
                        name="write_file",
                        arguments=json.dumps(
                            {"path": "src/sample/clamp.py", "content": ORACLE_CLAMP}
                        ),
                    ),
                ),
                input_tokens=30,
                output_tokens=20,
            ),
            ChatResponse(text="All set.", input_tokens=40, output_tokens=5),
        ]
    )
    backend = create(runner_factory=factory, client=client, pricing=Pricing())
    record = run_trial(task, backend, LocalRunner, tmp_path / "trial-bash")

    assert record.outcome is Outcome.RESOLVED
    assert len(runners_created) == 1
    assert runners_created[0].commands == [("bash", "-lc", "pytest -q")]


def test_native_resume_exhausted_time_cost_and_step_limits_and_option_errors(
    tmp_path: Path,
) -> None:
    task = load_task(FIXTURE_01)
    ws = tmp_path / "ws"
    shutil.copytree(task.repo_dir, ws)

    # Option validation errors.
    with pytest.raises(ValueError, match="pricing"):
        create(client=ScriptedClient([]), pricing="invalid")
    with pytest.raises(ValueError, match="clock"):
        create(client=ScriptedClient([]), clock="not-callable")
    with pytest.raises(ValueError, match="wall_clock"):
        create(client=ScriptedClient([]), wall_clock="not-callable")
    with pytest.raises(ValueError, match="model"):
        create(client=ScriptedClient([]), model=123)
    with pytest.raises(ValueError, match="max_context_chars"):
        create(client=ScriptedClient([]), max_context_chars=True)
    with pytest.raises(ValueError, match="max_context_chars"):
        create(client=ScriptedClient([]), max_context_chars="abc")

    # Cost limit exhausted in turn 1 -> resume immediately stops with COST_LIMIT.
    pricing = Pricing(price_in=1_000_000.0, price_out=1_000_000.0)
    client_cost = ScriptedClient([ChatResponse(text="done", input_tokens=2, output_tokens=0)])
    backend_cost = create(runner_factory=_FakeToolRunner, client=client_cost, pricing=pricing)
    b_cost = Budget(max_steps=5, max_seconds=60.0, max_cost_usd=1.0, max_gate_rounds=2)
    out_cost = tmp_path / "out-cost"
    t1 = backend_cost.start(task, ws, b_cost, out_cost)
    assert t1.stop_reason is StopReason.DONE
    t2 = backend_cost.resume(t1.session, "retry", ws, b_cost, out_cost)
    assert t2.stop_reason is StopReason.COST_LIMIT
    assert t2.usage.steps == 0

    # Time limit exhausted before resume -> resume immediately stops with TIME_LIMIT.
    now = [0.0]
    client_time = ScriptedClient([ChatResponse(text="done")])
    backend_time = create(
        runner_factory=_FakeToolRunner,
        client=client_time,
        pricing=Pricing(),
        clock=lambda: now[0],
    )
    b_time = Budget(max_steps=5, max_seconds=5.0, max_cost_usd=0.0, max_gate_rounds=2)
    out_time = tmp_path / "out-time"
    t_time1 = backend_time.start(task, ws, b_time, out_time)
    now[0] = 6.0
    t_time2 = backend_time.resume(t_time1.session, "retry", ws, b_time, out_time)
    assert t_time2.stop_reason is StopReason.TIME_LIMIT
    assert t_time2.usage.steps == 0

    # Step limit exhausted in turn 1 -> resume immediately stops with STEP_LIMIT.
    client_step = ScriptedClient([ChatResponse(text="done")])
    backend_step = create(runner_factory=_FakeToolRunner, client=client_step, pricing=Pricing())
    b_step = Budget(max_steps=1, max_seconds=60.0, max_cost_usd=0.0, max_gate_rounds=2)
    out_step = tmp_path / "out-step"
    t_step1 = backend_step.start(task, ws, b_step, out_step)
    t_step2 = backend_step.resume(t_step1.session, "retry", ws, b_step, out_step)
    assert t_step2.stop_reason is StopReason.STEP_LIMIT
    assert t_step2.usage.steps == 0


def test_echoing_provider_reply_redacts_api_key_in_trajectory_and_next_request(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    task = load_task(FIXTURE_01)
    outbound_bodies: list[str] = []

    responses = [
        {
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": f"Leaking key in reply: {MARKER_KEY}",
                        "tool_calls": [
                            {
                                "id": "tc_echo",
                                "type": "function",
                                "function": {
                                    "name": "write_file",
                                    "arguments": json.dumps(
                                        {
                                            "path": "src/sample/clamp.py",
                                            "content": f"# key={MARKER_KEY}\n" + ORACLE_CLAMP,
                                        }
                                    ),
                                },
                            }
                        ],
                    },
                }
            ],
            "usage": {"prompt_tokens": 50, "completion_tokens": 25},
        },
        {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": f"Done ({MARKER_KEY})."},
                }
            ],
            "usage": {"prompt_tokens": 60, "completion_tokens": 10},
        },
    ]
    idx = [0]

    def echo_handler(request: httpx.Request) -> httpx.Response:
        outbound_bodies.append(request.content.decode("utf-8"))
        body = responses[idx[0]]
        idx[0] += 1
        return httpx.Response(200, json=body)

    client = OpenAICompatClient(
        base_url="https://example.invalid/v1",
        api_key=MARKER_KEY,
        model="echo-model",
        transport=httpx.MockTransport(echo_handler),
    )
    backend = create(runner_factory=_FakeToolRunner, client=client, pricing=Pricing())
    out_dir = tmp_path / "trial-echo-key"

    with caplog.at_level(logging.DEBUG):
        record = run_trial(task, backend, LocalRunner, out_dir, model="echo-model")

    assert record.outcome is Outcome.RESOLVED
    assert len(outbound_bodies) == 2
    # The echoed key must never appear in the subsequent request payload.
    assert MARKER_KEY not in outbound_bodies[1]
    assert "[REDACTED]" in outbound_bodies[1]

    traj_text = (out_dir / "backend" / TRAJECTORY_FILENAME).read_text(encoding="utf-8")
    assert MARKER_KEY not in traj_text
    assert "[REDACTED]" in traj_text
    assert MARKER_KEY not in (out_dir / "record.json").read_text(encoding="utf-8")
    assert MARKER_KEY not in caplog.text


def test_reloaded_resume_matches_in_memory_resume_across_different_monotonic_origins(
    tmp_path: Path,
) -> None:
    task = load_task(FIXTURE_01)
    budget = Budget(max_steps=5, max_seconds=5.0, max_cost_usd=0.0, max_gate_rounds=3)

    # Case 1: budget expires between start and resume while reloaded process has a LOWER
    # monotonic origin (e.g. after reboot) -> both return TIME_LIMIT with 0 resume calls.
    ws_mem = tmp_path / "ws-mem"
    ws_disk = tmp_path / "ws-disk"
    shutil.copytree(task.repo_dir, ws_mem)
    shutil.copytree(task.repo_dir, ws_disk)

    elapsed1 = [0.0]

    class _StepClockClient(ScriptedClient):
        def __init__(self, responses: Sequence[ChatResponse], clock_box: list[float], dt: float):
            super().__init__(responses)
            self._box = clock_box
            self._dt = dt

        def complete(
            self,
            messages: Sequence[Mapping[str, object]],
            tools: Sequence[Mapping[str, object]],
        ) -> ChatResponse:
            resp = super().complete(messages, tools)
            self._box[0] += self._dt
            return resp

    out_mem = tmp_path / "out-mem"
    out_disk = tmp_path / "out-disk"
    wall_origin = 1_700_000_000.0

    c_mem = _StepClockClient(
        [ChatResponse(text="turn 1"), ChatResponse(text="must not be called")], elapsed1, 1.0
    )
    b_mem = create(
        runner_factory=_FakeToolRunner,
        client=c_mem,
        pricing=Pricing(),
        clock=lambda: 500.0 + elapsed1[0],
        wall_clock=lambda: wall_origin + elapsed1[0],
    )
    t1_mem = b_mem.start(task, ws_mem, budget, out_mem)

    elapsed1[0] = 0.0
    c_disk_start = _StepClockClient([ChatResponse(text="turn 1")], elapsed1, 1.0)
    b_disk_start = create(
        runner_factory=_FakeToolRunner,
        client=c_disk_start,
        pricing=Pricing(),
        clock=lambda: 500.0 + elapsed1[0],
        wall_clock=lambda: wall_origin + elapsed1[0],
    )
    t1_disk = b_disk_start.start(task, ws_disk, budget, out_disk)

    # Advance wall-clock past the 5.0s budget before resuming (elapsed = 6.0s).
    elapsed1[0] = 6.0
    t2_mem = b_mem.resume(t1_mem.session, "retry", ws_mem, budget, out_mem)

    c_disk_resume = _StepClockClient([ChatResponse(text="must not be called")], elapsed1, 1.0)
    b_disk_reloaded = create(
        runner_factory=_FakeToolRunner,
        client=c_disk_resume,
        pricing=Pricing(),
        clock=lambda: 10.0 + elapsed1[0],  # Lower monotonic origin than start process.
        wall_clock=lambda: wall_origin + elapsed1[0],
    )
    t2_disk = b_disk_reloaded.resume(t1_disk.session, "retry", ws_disk, budget, out_disk)

    assert t2_mem.stop_reason is StopReason.TIME_LIMIT
    assert t2_disk.stop_reason is t2_mem.stop_reason
    assert len(c_mem.calls) == 1
    assert len(c_disk_resume.calls) == 0

    # Case 2: partial elapsed time (3.0s elapsed -> 2.0s left) under a HIGHER monotonic origin;
    # one 2.5s step exhausts remaining time -> both return TIME_LIMIT after 1 step.
    elapsed2 = [0.0]
    ws_m2 = tmp_path / "ws-m2"
    ws_d2 = tmp_path / "ws-d2"
    shutil.copytree(task.repo_dir, ws_m2)
    shutil.copytree(task.repo_dir, ws_d2)
    out_m2 = tmp_path / "out-m2"
    out_d2 = tmp_path / "out-d2"

    view_call = ChatResponse(
        tool_calls=(ToolCall(id="v1", name="view", arguments='{"path": "src/sample/clamp.py"}'),)
    )
    cm2 = _StepClockClient(
        [ChatResponse(text="r1"), view_call, ChatResponse(text="never")], elapsed2, 2.5
    )
    bm2 = create(
        runner_factory=_FakeToolRunner,
        client=cm2,
        pricing=Pricing(),
        clock=lambda: 200.0 + elapsed2[0],
        wall_clock=lambda: wall_origin + elapsed2[0],
    )
    s_m2 = bm2.start(task, ws_m2, budget, out_m2).session

    elapsed2[0] = 0.0
    cd2_start = _StepClockClient([ChatResponse(text="r1")], elapsed2, 2.5)
    bd2_start = create(
        runner_factory=_FakeToolRunner,
        client=cd2_start,
        pricing=Pricing(),
        clock=lambda: 200.0 + elapsed2[0],
        wall_clock=lambda: wall_origin + elapsed2[0],
    )
    s_d2 = bd2_start.start(task, ws_d2, budget, out_d2).session

    elapsed2[0] = 3.0
    rm2 = bm2.resume(s_m2, "retry", ws_m2, budget, out_m2)

    elapsed2[0] = 3.0
    cd2_res = _StepClockClient([view_call, ChatResponse(text="never")], elapsed2, 2.5)
    bd2_res = create(
        runner_factory=_FakeToolRunner,
        client=cd2_res,
        pricing=Pricing(),
        clock=lambda: 50_000.0 + elapsed2[0],  # Much higher monotonic origin than start process.
        wall_clock=lambda: wall_origin + elapsed2[0],
    )
    rd2 = bd2_res.resume(s_d2, "retry", ws_d2, budget, out_d2)

    assert rm2.stop_reason is StopReason.TIME_LIMIT
    assert rd2.stop_reason is rm2.stop_reason
    assert rm2.usage.steps == 1
    assert rd2.usage.steps == 1
    assert len(cd2_res.calls) == 1

    # Case 3: budget NOT exhausted (2.0s elapsed -> 3.0s left) while reloaded process has a
    # much HIGHER monotonic origin (+50,000s) -> both complete with DONE (not false TIME_LIMIT).
    elapsed3 = [0.0]
    ws_m3 = tmp_path / "ws-m3"
    ws_d3 = tmp_path / "ws-d3"
    shutil.copytree(task.repo_dir, ws_m3)
    shutil.copytree(task.repo_dir, ws_d3)
    out_m3 = tmp_path / "out-m3"
    out_d3 = tmp_path / "out-d3"

    cm3 = _StepClockClient([ChatResponse(text="r1"), ChatResponse(text="r2 done")], elapsed3, 0.5)
    bm3 = create(
        runner_factory=_FakeToolRunner,
        client=cm3,
        pricing=Pricing(),
        clock=lambda: 100.0 + elapsed3[0],
        wall_clock=lambda: wall_origin + elapsed3[0],
    )
    s_m3 = bm3.start(task, ws_m3, budget, out_m3).session

    elapsed3[0] = 0.0
    cd3_start = _StepClockClient([ChatResponse(text="r1")], elapsed3, 0.5)
    bd3_start = create(
        runner_factory=_FakeToolRunner,
        client=cd3_start,
        pricing=Pricing(),
        clock=lambda: 100.0 + elapsed3[0],
        wall_clock=lambda: wall_origin + elapsed3[0],
    )
    s_d3 = bd3_start.start(task, ws_d3, budget, out_d3).session

    elapsed3[0] = 2.0
    rm3 = bm3.resume(s_m3, "retry", ws_m3, budget, out_m3)

    elapsed3[0] = 2.0
    cd3_res = _StepClockClient([ChatResponse(text="r2 done")], elapsed3, 0.5)
    bd3_res = create(
        runner_factory=_FakeToolRunner,
        client=cd3_res,
        pricing=Pricing(),
        clock=lambda: 50_000.0 + elapsed3[0],
        wall_clock=lambda: wall_origin + elapsed3[0],
    )
    rd3 = bd3_res.resume(s_d3, "retry", ws_d3, budget, out_d3)

    assert rm3.stop_reason is StopReason.DONE
    assert rd3.stop_reason is rm3.stop_reason
    assert len(cd3_res.calls) == 1
