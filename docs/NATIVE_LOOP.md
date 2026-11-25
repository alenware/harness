# Native Agent Loop

The native backend (`--backend native`) implements a minimal, deterministic coding-agent loop over an OpenAI-compatible chat-completions API (`POST {HARNESS_BASE_URL}/chat/completions`). It exposes the same `Backend` interface as every other backend so `harness.trial.run_trial` judges all backends under identical hidden gates.

## Modules

- `harness.loop.client`: `ChatClient` protocol, `OpenAICompatClient` (`httpx`), `ScriptedClient`, and `ProviderError`.
- `harness.loop.tools`: workspace-confined `view`, `str_replace`, `write_file`, and `bash` tools plus output truncation and OpenAI tool schemas.
- `harness.loop.prompts`: system prompt builder (task instruction, workspace rules, tool summary, verification notice).
- `harness.loop.trajectory`: line-by-line JSONL writer and session reloader (`trajectory.jsonl`).
- `harness.loop.agent`: single-turn execution loop, pricing calculator, context trimming, and limit checks.
- `harness.backends.native`: `NativeBackend` and `create(runner_factory=None, client=None, **options)`.

## Configuration

Configuration comes exclusively from the environment variables documented in `.env.example` (never by opening a `.env` file):

| Variable | Required | Meaning |
|---|---|---|
| `HARNESS_BASE_URL` | yes | Base URL of the OpenAI-compatible endpoint (e.g. `https://.../v1`) |
| `HARNESS_API_KEY` | yes | Bearer token sent in `Authorization` (never logged, printed, or written to disk) |
| `HARNESS_MODEL` | yes | Model identifier sent in the request payload |
| `HARNESS_PRICE_IN` | no | Input token price, USD per million tokens |
| `HARNESS_PRICE_OUT` | no | Output token price, USD per million tokens |

`HARNESS_PRICE_IN` and `HARNESS_PRICE_OUT` must either both be set or both be omitted.

## Turn execution and resume

1. **`start(task, workspace, budget, out_dir)`** reads only `task.id`, `task.instruction`, and `task.protected` (never `task.root` or `task.hidden_dir`), creates a session ID, initializes `[system, user]` messages, writes and flushes the `trajectory.jsonl` header in `out_dir`, and enters the turn loop.
2. **Each step** checks limits before calling the model, trims context if needed, sends messages and tool definitions to `ChatClient.complete`, executes any returned tool calls in order, appends tool results, and immediately writes and flushes one JSONL step line to `trajectory.jsonl`.
3. **Stopping a turn**:
   - No tool calls in the model response -> `StopReason.DONE`.
   - `ProviderError` (including HTTP 4xx, transport errors, or HTTP 429/5xx after at most 3 attempts with backoff) -> `StopReason.ERROR`.
   - Exhausted time, cost, or step limit -> `StopReason.TIME_LIMIT`, `StopReason.COST_LIMIT`, or `StopReason.STEP_LIMIT`.
4. **`resume(session, feedback, workspace, budget, out_dir)`** continues the existing conversation from memory, or reloads it from `out_dir / "trajectory.jsonl"` if the session is not in memory. The gate feedback is appended as a `user` message and logged as a `resume` line.

## Tools and confinement

Every tool returns a plain string for the model and never raises on bad model input (malformed JSON, missing keys, invalid types, missing files, bad paths, or failed shell commands are returned as actionable error messages so the loop continues).

- `view(path, start?, end?)`: reads UTF-8 files with 1-based line numbers (capped at 400 lines per call) or lists directory entries (omitting `.harness/` and escaping links).
- `str_replace(path, old, new)`: replaces `old` only when it occurs exactly once; otherwise reports the match count and modifies nothing.
- `write_file(path, content)`: creates or overwrites a file, creating parent directories.
- `bash(command, timeout_s?)`: runs `["bash", "-lc", command]` via the configured `Runner` (by default `DockerRunner(workspace, network=False)`), clamping `timeout_s` to at most `120` seconds.

Confinement and safety rules:

- Paths must be relative to the workspace. Absolute paths, drive-qualified paths, `..` escapes, and symlinks resolving outside the workspace are rejected before reading or writing.
- `.harness/` is neither readable nor writable.
- Writes (`write_file`, `str_replace`) matching any `task.protected` rule are refused with a message naming the matched rule.
- The `bash` tool is not subject to the file-tool protected-path checks and can run arbitrary commands inside the workspace container; this is by design because the `protected` gate catches protected-file modifications and `.harness/` only exists while gates run.
- Any tool output longer than 8,000 characters is cut to head and tail with a line reporting the exact number of characters removed.

## Limits and context management

- **Steps (`max_steps`)**: checked before each model call; prior steps in the session count against the budget across `resume`.
- **Wall-clock time (`max_seconds`)**: checked before each model call using an injectable monotonic clock; elapsed session time is recorded in the trajectory header and restored on reload so it counts across `resume`.
- **Cost (`max_cost_usd`)**: applied only when both `HARNESS_PRICE_IN` and `HARNESS_PRICE_OUT` are configured and `max_cost_usd > 0`. Without prices, cost is reported as `0.0`, `Usage.known` remains `True` when the provider reports tokens, the cost limit is not applied, and the trajectory header records `cost_limit_applied: false`.
- **Context trimming**: when estimated prompt characters exceed `max_context_chars` (default `100,000`), the oldest `tool` outputs are replaced with a one-line placeholder until under budget, and a `trim` record is written to `trajectory.jsonl` naming the replaced tool results. System prompts, initial instructions, and user feedback are never dropped.
- **Crash resilience**: each `trajectory.jsonl` update is written to a temp file in the same directory, flushed, fsynced, and atomically swapped with `os.replace`, so a killed run leaves a valid file; session reload also ignores any final line without a terminating newline.
- **Secret redaction**: the configured `HARNESS_API_KEY` value is replaced with `[REDACTED]` in provider replies, error messages, retained conversation messages, and everything written to `trajectory.jsonl`.
