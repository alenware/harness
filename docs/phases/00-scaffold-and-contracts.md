# Phase 0: Scaffold and contracts

Status: done in the initial commit. Kept here as the record of what the other
phases start from.

## Goal

A repository where any agent can run lint, types and tests with one command
each, and a fixed set of types that every later phase builds against.

## Preceded by

Nothing.

## What exists

- `pyproject.toml`, `uv.lock`, `.python-version` (3.12), `ruff.toml`, `mypy.ini`.
- `src/harness/contracts.py`: `CommandResult`, `Runner`, `Budget`, `Task`,
  `Status`, `GateResult`, `GateContext`, `Gate`, `Verdict`, `StopReason`,
  `Usage`, `Turn`, `Backend`, `Outcome`, `RunRecord`.
- `src/harness/cli.py`: `harness --version` and the exit-code constants.
- `tests/conftest.py`: the `docker` marker.
- `.github/workflows/ci.yml` and the rules in [docs/CI.md](../CI.md).
- `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `docs/`.

## Acceptance

- [CI] `uv run ruff check .` and `uv run ruff format --check .` pass.
- [CI] `uv run mypy` passes.
- [CI] `uv run pytest --cov --cov-fail-under=85` passes.
- [CI] The `ci-ok` check is green on `main`.
