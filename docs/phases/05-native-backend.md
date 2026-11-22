# Phase 5: Native backend

## Goal

A minimal agent loop written against an OpenAI-compatible chat-completions API,
with four tools, hard limits and a trajectory on disk, usable as
`--backend native`.

## Preceded by

Phase 4. Can be built at the same time as phase 6.

## Allowed paths

```
src/harness/loop/**
src/harness/backends/native.py
tests/loop/**  tests/test_native_backend.py
pyproject.toml  uv.lock             (add `httpx` only)
docs/NATIVE_LOOP.md
docs/phases/STATUS.md
```

## Spec

**Client** (`loop/client.py`)

- `ChatClient` protocol: `complete(messages, tools) -> ChatResponse`, where
  `ChatResponse` has `text`, `tool_calls` (id, name, raw argument string),
  `input_tokens`, `output_tokens`, `finish_reason`.
- `OpenAICompatClient`: `POST {HARNESS_BASE_URL}/chat/completions` with `httpx`,
  model `HARNESS_MODEL`, key `HARNESS_API_KEY` in the `Authorization` header.
  Retries on 429 and 5xx with backoff, at most 3 attempts; other errors raise
  `ProviderError`. The key is never logged or written to the trajectory.
- `ScriptedClient`: returns a prepared list of responses, for tests.

**Tools** (`loop/tools.py`). Each returns a string for the model. A tool never
raises for bad model input: the error is returned as text that says what to do next.

| Tool | Arguments | Behaviour |
|---|---|---|
| `view` | `path`, optional `start`, `end` | File with line numbers, at most 400 lines per call; a directory lists its entries |
| `str_replace` | `path`, `old`, `new` | `old` must occur exactly once; otherwise an error with the number of matches |
| `write_file` | `path`, `content` | Creates or overwrites, creating directories |
| `bash` | `command`, optional `timeout_s` (max 120) | Runs `["bash", "-lc", command]` through the `Runner`; returns exit code and output |

- Paths are relative to the workspace. Reject absolute paths, `..` that leaves
  the workspace, and symlinks that point outside, after resolving.
- Writes to a file matching `task.protected` are refused with a message naming
  the rule. `.harness/` is not readable or writable.
- Output over 8 000 characters is cut to the head and the tail with a line
  saying how much was removed.
- Arguments that are not valid JSON, or miss a required key, give an error result.

**Loop** (`loop/agent.py`)

- System prompt in `loop/prompts.py`: the task instruction, the workspace
  rules, the tools, and that hidden checks run when it stops.
- One step: call the client, run every tool call it asked for, append results.
  The turn ends when the response has no tool calls (`DONE`), or a limit is hit:
  `max_steps`, `max_seconds` (checked before each model call), or
  `max_cost_usd` when prices are configured (`HARNESS_PRICE_IN`,
  `HARNESS_PRICE_OUT`, USD per million tokens). Without prices, cost is 0 and
  `Usage.known` is True for tokens but the cost limit is not applied; say so in the trajectory header.
- A `ProviderError` ends the turn with `StopReason.ERROR`.
- Context: when the estimated prompt size passes a configured character budget,
  replace the oldest tool results with a one-line placeholder. Never drop the
  system prompt, the instruction, or the latest feedback.

**Trajectory** (`loop/trajectory.py`): `trajectory.jsonl` in `out_dir`. First
line is a header (task id, model, limits, time). Then one line per step with
the response, tool calls, tool results (as sent to the model), tokens and
timing. Written and flushed after every step, so a killed run leaves a valid file.

**Backend** (`backends/native.py`)

- `create(runner_factory=None, client=None, **options) -> NativeBackend`. By
  default the client is `OpenAICompatClient` from the environment and `bash`
  runs in `DockerRunner` with `network=False`.
- `start` begins a conversation. `resume` continues the same conversation (kept
  in memory and reloadable from the trajectory by session id) with the feedback
  as a user message. Steps and time already used count against the budget.

**`docs/NATIVE_LOOP.md`**: one page on how the loop works and its limits.

## Out of scope

Streaming, parallel tool calls beyond running them in order, sub-agents,
provider-specific APIs, prompt tuning.

## Acceptance

- [CI] The five commands in AGENTS.md pass. No test opens a network connection.
- [CI] With `ScriptedClient`, `run_trial` on the fixture task resolves it: the
  script views the file, writes the fix, and stops.
- [CI] A script that first writes a wrong fix, then fixes it after feedback:
  `RESOLVED` in 2 rounds, and the second turn's messages contain the feedback text.
- [CI] Each limit has a test: steps, time (with an injected clock) and cost each
  end the turn with the right `StopReason`.
- [CI] Path tests: `../x`, an absolute path, a symlink out of the workspace, a
  protected file and `.harness/x` are each refused, and nothing is written.
- [CI] `str_replace` with zero and with two matches returns an error and changes nothing.
- [CI] Malformed tool arguments return an error result and the loop continues.
- [CI] Long output is truncated to the cap and states how much was cut.
- [CI] A run stopped by an exception in the middle leaves a `trajectory.jsonl`
  whose every line parses.
- [CI] The API key value does not appear in the trajectory or in any log (test with a marker key).
- [CI] `OpenAICompatClient` is tested against `httpx.MockTransport`: request
  shape, retry on 429, `ProviderError` on 401.
- [manual] With the human's endpoint and key in the environment:
  `uv run harness run tasks/01-truncate-utf8 --backend native --runner docker`
  ends with an outcome and a trajectory. The human records the outcome, steps
  and cost in STATUS.md.

## Prompt

```text
You are implementing phase 5 (Native backend) of the repository `harness`.

Read these files completely before writing code: AGENTS.md,
docs/ARCHITECTURE.md, docs/phases/README.md, docs/phases/STATUS.md,
docs/phases/05-native-backend.md, src/harness/contracts.py,
src/harness/trial.py and src/harness/backends/scripted.py.

Build exactly what the spec says, on a branch named phase/05-native-backend.
Change only the paths under "Allowed paths". Do not edit guarded files. Another
agent may be building phase 6 at the same time: do not touch
src/harness/backends/__init__.py or src/harness/cli.py.

You have no API key and must not look for one. Every test uses ScriptedClient
or httpx.MockTransport. The real-model run is a [manual] item for the human.

Work in this order: 1. tools.py with its path-confinement tests. 2. client.py
with the scripted and the HTTP client. 3. trajectory.py. 4. agent.py with the
limits. 5. backends/native.py. 6. The end-to-end tests through run_trial.

Things that are easy to get wrong:
- Path confinement must hold after resolving symlinks, on Windows too.
- A tool error is a message to the model, never an exception that ends the run.
- The trajectory must be valid after every step, not only at the end.
- The API key must never be written anywhere.
- resume continues the conversation; it does not start a new one.

When every [CI] acceptance item passes and the five commands in AGENTS.md pass,
update docs/phases/STATUS.md, open a pull request with the template, and finish
with the report format from AGENTS.md. List the [manual] item as pending.
```
