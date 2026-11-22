# Phase 2: Docker sandbox

## Goal

A Linux image with the verification tools, and a `Runner` that runs each command
in a fresh container with no network and with CPU, memory and time limits.

## Preceded by

Phase 0. Can be built at the same time as phase 1.

## Allowed paths

```
docker/Dockerfile
docker/requirements.txt
.dockerignore
src/harness/runners/docker.py
src/harness/image.py
src/harness/cli.py                 (add the `image` subcommand only)
tests/test_docker_runner.py  tests/test_image.py
docs/phases/STATUS.md
```

If phase 1 is not merged yet, also create `src/harness/runners/__init__.py`
(empty). If it is merged, leave that file alone.

## Spec

**Image** (`docker/Dockerfile`)

- Base `python:3.12-slim`, pinned by digest.
- Installs `docker/requirements.txt` with exact versions: `pytest`,
  `hypothesis`, `atheris==3.1.0`, `mypy`. Nothing else.
- Runs as a non-root user `agent` (uid 1000). Working directory `/workspace`.
- Sets `PYTHONDONTWRITEBYTECODE=1`, `PYTHONUNBUFFERED=1`, `PYTHONIOENCODING=utf-8`.
- No `ENTRYPOINT`; the runner passes the full command.
- The build must not need any file of the repository other than `docker/`.

**`harness.image`**

- `DEFAULT_IMAGE = "harness-gates:local"`; `image_name()` returns
  `HARNESS_IMAGE` or the default.
- `docker_available() -> bool` and `image_exists(name) -> bool`.
- `build_image(name, context: Path) -> CommandResult`.

**`harness.runners.docker.DockerRunner`**

```python
DockerRunner(
    workspace: Path,
    image: str | None = None,       # default image_name()
    cpus: float = 1.0,
    memory_mb: int = 1024,
    pids_limit: int = 256,
    network: bool = False,
)
```

- Implements `contracts.Runner`. Each `run` is one `docker run --rm` with:
  `--network none` (unless `network=True`), `--cpus`, `--memory` and
  `--memory-swap` equal (no swap), `--pids-limit`, `--cap-drop ALL`,
  `--security-opt no-new-privileges`, `--user 1000:1000`, a unique `--name`,
  the workspace mounted read-write at `/workspace`, `-w /workspace/<cwd>`, and
  `env` passed with `-e`. No other host variable is passed.
- `cwd` that leaves the workspace raises `ValueError`.
- On timeout: `docker kill <name>`, return `timed_out=True`, `exit_code=-1`.
- Output decoding and caps as in the phase 1 `LocalRunner` (UTF-8, replace,
  200 000 characters, head and tail).
- If Docker is not installed or the image is missing, raise
  `SandboxError` with a message that says how to fix it
  (`harness image build`). Gates turn this into `Status.ERROR`.
- Windows: the workspace path must be passed so Docker Desktop mounts it
  (absolute, resolved). Files created in the container must be readable and
  deletable from the host.

**CLI**

- `harness image build` builds the image and prints its name. Exit 0 or 2.
- `harness image check` prints the tool versions found in the image and exits
  0, or exits 2 with the reason.
- If phase 1 is merged, also accept `--runner docker` in `harness gate`. If it
  is not, write in STATUS.md that phase 3 must add it.

**Tests.** Everything that starts a container is marked `@pytest.mark.docker`.
Argument construction (`docker run` argv for given settings, on Windows-style
and POSIX paths) is tested without Docker.

## Out of scope

Gates, tasks, running an agent inside the container, publishing the image.

## Acceptance

- [CI] The five commands in AGENTS.md pass; `pytest -m "not docker"` passes on Windows.
- [CI] The `integration` job builds the image and the docker-marked tests run (not skipped).
- [CI] `python -c "import atheris, hypothesis, pytest, mypy"` succeeds in the container.
- [CI] A command that opens a TCP connection to a public address fails in the
  container with the default settings.
- [CI] A command that sleeps 60 s with `timeout_s=2` returns `timed_out=True`
  in under 15 s, and `docker ps -a` shows no container left with the runner's name prefix.
- [CI] A command that allocates more than `memory_mb` is killed and reports a non-zero exit.
- [CI] A file written in `/workspace` is visible on the host, and the test can delete it.
- [CI] `whoami` prints `agent`; writing to `/etc` fails.
- [CI] `env={"A": "1"}` is visible in the container; a variable set on the host is not.
- [manual] On the human's Windows machine with Docker Desktop:
  `uv run harness image build` then `uv run pytest -m docker` pass.

## Prompt

```text
You are implementing phase 2 (Docker sandbox) of the repository `harness`.

Read these files completely before writing code: AGENTS.md,
docs/ARCHITECTURE.md, docs/phases/README.md, docs/phases/STATUS.md,
docs/phases/02-docker-sandbox.md and src/harness/contracts.py.

Build exactly what docs/phases/02-docker-sandbox.md specifies, on a branch
named phase/02-docker-sandbox. Change only the paths under "Allowed paths". Do
not edit guarded files. CI already builds docker/Dockerfile and runs the
docker-marked tests once the Dockerfile exists; do not touch .github/.

Work in this order: 1. Dockerfile and requirements with exact versions; build it
and check the four imports. 2. image.py. 3. The argv builder of DockerRunner and
its tests without Docker. 4. DockerRunner.run and the docker-marked tests.
5. The `image` subcommand.

Things that are easy to get wrong:
- The container must have no network by default. Test it, do not assume it.
- A timed-out container must be killed and removed, not left running.
- Never pass the host environment into the container.
- Windows host paths in the mount argument. Test the argv builder with a
  Windows path even when you develop on Linux.
- Files created by uid 1000 in the mount must be removable by the host test.

When every [CI] acceptance item passes and the five commands in AGENTS.md pass,
update docs/phases/STATUS.md, open a pull request with the template, and finish
with the report format from AGENTS.md. List the [manual] item as pending.
```
