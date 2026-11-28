# Phase status

Update this file in the PR of your phase. Status is one of `not started`,
`in progress`, `in review`, `merged`. Set `merged` in the PR itself: it becomes
true when the PR merges.

| Phase | Status | Built by | Reviewed by | PR | Manual items pending |
|---|---|---|---|---|---|
| 0 Scaffold and contracts | merged | Claude Fable 5.2 (Claude Code) | — | initial commit | — |
| 1 Gate core | merged | Gemini 4 Neon (Antigravity) | GPT gpt-6.2-sol (Codex) | #2 | — |
| 2 Docker sandbox | merged | Gemini 4 Neon (Antigravity) | GPT gpt-6.2-sol (Codex) | #4 | — (Docker Desktop check done by the human on 2026-11-23: `harness image build` ok, `pytest -m docker` 10 passed) |
| 3 Property and fuzz gates | merged | Gemini 4 Neon (Antigravity) | GPT gpt-6.2-sol (Codex) | #6 | — |
| 4 Tasks and trial loop | merged | Gemini 4 Neon (Antigravity) | GPT gpt-6.2-sol (Codex) | #7 | — |
| 5 Native backend | merged | Gemini 4 Neon (Antigravity) | GPT gpt-6.2-sol (Codex) | #8 | pending (human): real-model run (`uv run harness run tasks/01-truncate-utf8 --backend native --runner docker`) |
| 6 opencode backend | merged | Gemini 4 Neon (Antigravity) | GPT gpt-6.2-sol (Codex) | #9 | — (done by the human on 2026-11-27: real opencode run `resolved` in 1 round, all 5 gates pass, needed `--option executable=...` on Windows, see #10; interactive edit of `tests/test_public.py` refused) |
| 7 Eval and report | not started | | | | |
| 8 Ten tasks, pilot, publication | not started | | | | |

## Handoff notes

Newest first. Ten lines or less per phase: what the next builder must know that
the code does not say.

### Phase 6

- Windows executable resolution: bare executable names resolve via `shutil.which` to `.exe` or sibling npm `node_modules/@opencode/cli/bin/<name>.exe` (never launching `.cmd`/`.bat`/`.ps1` shims; fails clearly if missing), and `HARNESS_OPENCODE_EXECUTABLE` provides an env fallback overridden by `--option executable=...`.
- `harness.backends.opencode.create(executable="opencode", model=None, agent="builder", **options)` drives `opencode run --standalone --auto --format json` (`HARNESS_OPENCODE_MODEL` fallback), streams NDJSON to `trajectory.jsonl`, saves `session-export.json` within remaining turn budget (export failures/skips write a warning to `warnings.jsonl` without failing the turn), and kills the process tree on timeout (`TIME_LIMIT`).
- `harness.opencode_events` parses v2.0.5 streams (`step_start`, `tool_use`, `step_finish`, `text`, `error`, plus `UnknownEvent`/`InvalidJsonEvent`); step limits exit `0` with `CRITICAL - MAXIMUM STEPS REACHED`. Because v2.0.5 omits `step_finish` on final text-only steps, stream-only `Usage` marks unmatched `step_start`s as `known=False`; the backend reads authoritative tokens/cost from `session-export.json` (`known=True`, using per-session deltas on `resume`) and falls back to stream sums only when export fails or lacks fields.
- `render_opencode_template` renders `opencode.jsonc` (v2 `permissions` list with allows before denies, `external_directory: *` deny, `.harness/**` + template + `task.protected` denies, `mcp.servers.gates.disabled=true`), `.opencode/agents/builder.md`, and `.opencode/plugins/protect.ts` (plain default export without `@opencode/plugin` import, which v2.0.5 silently skips); workspaces with `AGENTS.md`, `opencode.jsonc`, or `.opencode` fail `start` cleanly.
- **Template protection deviation:** `trial.py` passes the original `Task` to `ProtectedGate` (outside phase 6 Allowed paths), so `ProtectedGate` does not check `opencode.jsonc` or `.opencode/**`; instead `OpencodeBackend` re-renders template files before every turn (`start` and `resume`) and hashes them after every turn, recording any modification/deletion in `warnings.jsonl` (`type: "template_tampered"`) without setting `Turn.error` or changing `stop_reason`.
- **Confinement limit (spike item 9):** `external_directory` deny blocks opencode's file tools outside the workspace, but **no v2 permission rule stops `shell` from reading host files such as `tasks/<id>/hidden/`**. **opencode results must not be compared with native results until host/shell workspace confinement is solved.**
- `harness.mcp_server` exposes stdio MCP tool `run_gates` (interactive only, disabled in trials) via `mcp==2.3.0`; runs `protected` (when `HARNESS_TASK` is set), `types`, and visible `tests/`, and never reads `hidden/`.
- All CI tests run offline via `sys.executable tests/fixtures/opencode/fake_opencode.py` and in-process `mcp.Client(server)` without opencode, Docker, or bash; `mcp` was added to `pyproject.toml` and `uv.lock`.
- Docker-marked tests from phases 2 and 3 can fail under heavy concurrent load on Windows and pass when rerun alone (seen twice during phase 6 review); they depend on timing.
- Manual checks (2026-11-27, opencode v2.0.5 on Windows, `openrouter/deepseek/deepseek-v4.1-flash-1017`): `uv run harness run tasks/01-truncate-utf8 --backend opencode --runner docker` failed with `infra_error` (`[WinError 2]`) because npm installs opencode as `.cmd`/`.ps1` shims (fix: #10); with `--option executable=<npm>\node_modules\@opencode\cli\bin\opencode.exe` it ended `resolved` in 1 round (63.8 s, 23,649 input / 1,237 output tokens, $0.0057, `known=True`, no warnings). In an interactive session in a rendered workspace, an edit of `tests/test_public.py` was refused by `protect.ts` (`Protected file cannot be modified (tests/**)`) and the file stayed unchanged.
- On Windows the real run wrote `trajectory.jsonl` lines ending in CR CR LF (fix: #11).

### Phase 5

- `harness.backends.native.create(runner_factory=None, client=None, **options)` provides `--backend native` via `load_backend`; default client is `OpenAICompatClient.from_env()` and default `bash` runner is `DockerRunner(workspace, network=False)`.
- `OpenAICompatClient` reads only `HARNESS_BASE_URL`, `HARNESS_API_KEY`, and `HARNESS_MODEL` from env (never opens `.env`), retries 429/5xx with backoff up to 3 attempts, raises `ProviderError` on other errors (including transport errors), and redacts the key from `repr`, error text, replies, and `trajectory.jsonl`.
- `HARNESS_PRICE_IN` and `HARNESS_PRICE_OUT` (USD per 1M tokens) must both be set or both omitted; without prices, `cost_usd=0.0`, `Usage.known=True` (when tokens are reported), cost limit is inactive, and the `trajectory.jsonl` header records `cost_limit_applied: false`.
- `ToolExecutor` confines paths to workspace after resolving symlinks (including intermediate prefixes), hides and blocks `.harness/`, refuses writes matching `task.protected` naming the rule, caps `view` at 400 lines, caps `bash` at 120s, and truncates outputs over 8,000 chars; bad model input never raises, while runner infrastructure errors propagate.
- `NativeBackend` reads only `task.id`, `task.instruction`, and `task.protected`; `resume` continues the conversation from memory or reloads from `out_dir / "trajectory.jsonl"`, restoring elapsed time and enforcing cumulative session limits without double-counting under `run_trial`.
- `trajectory.jsonl` is atomically written (`flush` + `fsync` + `os.replace`) after every header, resume, trim, step, and error event in `out_dir` (`out_dir / "backend"` under `run_trial`), and reload tolerates an unterminated trailing line.
- `httpx` was added to `pyproject.toml` and `uv.lock`; all CI tests run offline via `ScriptedClient`, `httpx.MockTransport`, and fake `Runner`s without Docker or host `bash`.
- Known debt (accepted): key redaction matches the exact key string only; a key containing JSON-escaped characters such as `"` or appearing in the task instruction is not redacted (real keys are alphanumeric).
- Known debt (accepted): when the provider repeats a tool call id, trim replay identifies results by call id only.

### Phase 4

- `harness.records` provides lossless JSON serialization (`write_record`, `read_record`, `write_verdict`, `read_verdict`); `write_record(record)` defaults to `record.out_dir / "record.json"` and accepts optional `error=...` saved in JSON (ignored on `read_record` so `read_record(write_record(r)) == r` holds).
- `harness.backends.load_backend(name, **options)` dynamically imports `harness.backends.<name>` and calls `create(**options)`; phases 5 and 6 only add `native.py` and `opencode.py` exposing `create(**options)` returning a `Backend`.
- `harness.trial.run_trial` tracks cumulative `Usage` and remaining wall-clock time, steps, and cost across rounds, passing remaining `Budget` to each `start`/`resume` call and `Verdict.feedback()` verbatim to `resume`.
- On a backend exception or `StopReason.ERROR`, `run_trial` still runs gates once to capture workspace state, writes `record.json` with `"error"`, and returns `Outcome.INFRA_ERROR`.
- `harness tasks validate --all --runner docker` validates all three tasks (`01-truncate-utf8`, `02-rle-codec` caught at `properties`; `03-query-string` caught at `fuzz`) and is wired into CI's `integration` job.
- `harness run` creates `out/<run-id>/<task-id>/<backend>/trial-<n>/`, parses repeatable `--option k=v` strings, and exits `0` (`resolved`), `1` (`failed`/`budget`), or `2` (`infra_error`/usage).
- Host `.venv` does not install `hypothesis` or `atheris`; fast tests (`pytest -m "not docker"`) use `LocalRunner` with the phase 1 fixture and a local property runner wrapper, while `@pytest.mark.docker` tests cover full Docker validation and fuzz trials.
- `Backend.start` receives the full `Task`, so `task.root / "hidden"` is reachable. The scripted backend needs the root to find its overlays. Phases 5 and 6 must confine real backends to the workspace and the backend dir, and must test that confinement.

### Phase 3

- `PropertiesGate` (`properties`) and `FuzzGate` (`fuzz`) are registered in `REGISTRY` and re-exported from `harness.gates`; `harness gate --runner docker` now runs all five gates.
- Hypothesis 6.170.17 prints `E   Failing test case: ...` in pytest `--tb=short` (classic versions print `Falsifying example: ...`); `parse_hypothesis_output` handles both plus `ExceptionGroup` sub-exceptions, keeping hidden source in `detail` only.
- `PropertiesGate` writes `conftest.py` with `derandomize=True`, `database=None`, `deadline=None`, `print_blob=False`; `--hypothesis-seed` is added only when `derandomize=False`.
- Atheris 3.1.0 `-minimize_crash=1` fails when targets run as `python <target>` because libFuzzer re-execs `argv[0]` via `/bin/sh` without `python` (and Windows bind mounts reject `chmod +x`); `FuzzGate` attempts minimization once under a 10 s cap and falls back to the original artifact bytes.
- Repeatability holds for both `PropertiesGate` and `FuzzGate` on `02-truncate` (fixed `-seed` and `-runs`): two runs return identical status and counterexamples.
- Infinite-loop fuzz targets fail via libFuzzer `-timeout=5` (`timeout-*` artifact, `Status.FAIL`) under `fuzz_max_seconds + 40` s; runner timeout (`fuzz_max_seconds + 30` s) returns `Status.ERROR`.
- `FuzzGate` joins `PYTHONPATH` with `:` for non-`LocalRunner` runners so Windows hosts running `DockerRunner` pass POSIX paths into Linux containers, and applies a POSIX ACL for uid 1000 on `.harness/fuzz-artifacts` and `.harness/fuzz-min` when running under `DockerRunner` on Linux hosts with `euid != 1000` (raising `SandboxError` if `setfacl` is missing or fails).
- `02-truncate` (`fuzz_runs=20000`, `fuzz_seed=1`) passes all 5 gates on `oracle/` and catches `planted/` at `properties` (non-ASCII counterexample) and `fuzz` (6941 runs) while passing `tests` and `types`.
- Known debt (accepted): the properties parser can still be confused by text that the code under test prints to stdout; a printed pytest-style test heading can reopen the parser, and a printed `====` banner can end it early and drop a genuine exception note (this exposes only text that the code itself printed, never hidden test source).

### Phase 2

- Base image `python:3.12-slim` is pinned by multi-arch OCI digest (`python:3.12.16-slim-trixie`) with `pytest==9.2.0`, `hypothesis==6.170.17`, `atheris==3.1.0`, `mypy==2.4.1`; build context is `docker/`.
- `DockerRunner` exports `SandboxError`, `CONTAINER_NAME_PREFIX` (`"harness-run-"`), `build_docker_argv`, `format_host_path`, `resolve_container_cwd`, and `cap_output`.
- On Linux hosts with `euid != 1000` (such as `ubuntu-latest` uid 1001), `DockerRunner` needs the `acl` package: per run it saves each owned mount dir's ACL (`getfacl`), adds entries for uid 1000 and the host uid only (`setfacl`), and restores the saved ACL after. Without ACLs it raises `SandboxError`; there is no `o+rwx` fallback.
- Phase 1 was not merged on `main` when phase 2 was built: **phase 3 must add `--runner docker` to `harness gate`**.
- `harness image build` and `harness image check` default to `HARNESS_IMAGE` or `harness-gates:local` and use `docker/` as context.
- Known debt (accepted): Docker readiness checks (`docker info`, `docker image inspect`) run before the per-run timeout clock starts, so a slow daemon can push a `timeout_s=2` run past 15 s.
- Known debt (accepted): timeout cleanup caps each step at 1.5 s, so with a stalled `docker kill` a slow `docker rm -f` can be skipped and leave a `harness-run-*` container behind.
- Known debt (accepted): the saved ACL is kept per path in-process after a restore that ran out of time; if the workspace is replaced at the same path, a later run can restore the old ACL onto the new directory.

### Phase 1

- `contracts.py` fit phase 1 without changes; `task.toml` accepts optional `title` (validated as `str`).
- `tests/fixtures/tasks/conftest.py` sets `collect_ignore_glob = ["*"]` so root `pytest` does not collect fixture tests; phase 3's `02-truncate` fixture is automatically ignored too.
- `LocalRunner` resolves `argv[0]` via `shutil.which(..., path=proc_env["PATH"])` so Windows venv Python wins over base Python under `CreateProcess`.
- `ProtectedGate` expands `**` / `dir/**` to also glob `dir/**/*` because Python 3.12 `Path.glob("dir/**")` yields directories only; `__pycache__` and `.harness` are ignored only for new workspace files under glob expansion, never for baseline files or literal paths.
- `hidden_copy` removes `.harness/` when empty, so nested `hidden_copy` calls (phase 3 fuzz + properties) leave no `.harness/` behind.
- `--only` naming a known but unregistered gate (`properties`, `fuzz`) skips it with a note; an unknown name is exit 2, and so is a selection left with no registered gate. Moot once phase 3 registers both.
- `harness gate` currently accepts `--runner local` only; phase 2 or phase 3 should wire `--runner docker` into `_cmd_gate`.

### Phase 0

- `uv` picks the newest Python on the machine unless told; `.python-version` pins 3.12.
- Lint and type settings live in `ruff.toml` and `mypy.ini` (guarded), not in `pyproject.toml`.
- `tests/conftest.py` already handles the `docker` marker. With `HARNESS_REQUIRE_DOCKER=1`
  a missing image stops the run instead of skipping tests.
- CI already has the `integration` job. It builds `docker/Dockerfile` and runs
  `harness tasks validate --all` as soon as those exist, so no phase needs to edit `.github/`.
- Branch protection on `main` is active since 2026-11-22: required checks `ci-ok` and
  `guard`, linear history, rules apply to administrators. See docs/CI.md.
- The repository was reviewed by no second model yet. Phase 1's builder should
  report anything in `contracts.py` that does not fit, before building on it.
