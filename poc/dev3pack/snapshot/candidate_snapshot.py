"""Content-addressed snapshots of a trial workspace, bound to each gate round's verdict.

The digest spec is fixed (a Rust crate recomputes it byte for byte):

- regular files only, symlinks are not followed;
- a path is excluded if any component is in ``EXCLUDED_NAMES`` or it ends in ``.pyc``;
- path = relative POSIX path, UTF-8; file hash = hex SHA-256 of the raw bytes;
- entries sorted by the UTF-8 bytes of the path;
- digest = hex SHA-256 of ``path + "\\0" + sha256_hex + "\\n"`` for every entry, in order.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from harness.contracts import Backend, Budget, Runner, Task, Turn
from harness.image import image_name
from harness.records import verdict_from_dict

MANIFEST_VERSION = 1
BINDING_VERSION = 1
EXCLUDED_NAMES: frozenset[str] = frozenset(
    {
        ".harness",
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".hypothesis",
        ".venv",
    }
)
EXCLUDED_SUFFIX = ".pyc"
_CHUNK = 1 << 16


@dataclass(frozen=True, slots=True)
class FileEntry:
    path: str  # relative, POSIX separators
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class Manifest:
    digest: str
    files: tuple[FileEntry, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "version": MANIFEST_VERSION,
            "digest": self.digest,
            "files": [{"path": f.path, "sha256": f.sha256, "size": f.size} for f in self.files],
        }


def _excluded(name: str) -> bool:
    return name in EXCLUDED_NAMES


def _walk(root: Path, prefix: str) -> Iterator[tuple[str, Path]]:
    with os.scandir(root) as it:
        entries = list(it)
    for entry in entries:
        if _excluded(entry.name):
            continue
        rel = f"{prefix}{entry.name}"
        if entry.is_dir(follow_symlinks=False):
            yield from _walk(Path(entry.path), rel + "/")
        elif entry.is_file(follow_symlinks=False) and not entry.name.endswith(EXCLUDED_SUFFIX):
            yield rel, Path(entry.path)


def _file_sha256(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def included_files(root: Path) -> list[tuple[str, Path]]:
    """Return ``(posix_rel_path, abs_path)`` for every included file, in digest order."""
    if not root.is_dir():
        raise NotADirectoryError(f"not a directory: {root}")
    return sorted(_walk(root, ""), key=lambda item: item[0].encode("utf-8"))


def digest_entries(entries: list[FileEntry]) -> str:
    """Digest of already sorted entries."""
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(f"{entry.path}\0{entry.sha256}\n".encode())
    return digest.hexdigest()


def build_manifest(root: Path) -> Manifest:
    """Hash every included file under ``root`` and return the manifest."""
    entries: list[FileEntry] = []
    for rel, path in included_files(root):
        sha, size = _file_sha256(path)
        entries.append(FileEntry(path=rel, sha256=sha, size=size))
    return Manifest(digest=digest_entries(entries), files=tuple(entries))


def tree_digest(root: Path) -> str:
    """Digest of ``root`` under the fixed spec."""
    return build_manifest(root).digest


def write_json(data: dict[str, object], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def take_snapshot(source: Path, dest: Path) -> Manifest:
    """Copy the included files of ``source`` to ``dest/tree`` and write ``dest/manifest.json``.

    The manifest is computed from the copy, so it describes exactly what was stored.
    """
    if dest.exists():
        raise FileExistsError(f"snapshot destination already exists: {dest}")
    tree = dest / "tree"
    for rel, path in included_files(source):
        target = tree.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    tree.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest(tree)
    source_digest = tree_digest(source)
    if manifest.digest != source_digest:
        raise RuntimeError(f"snapshot of {source} changed while copying")
    write_json(manifest.to_dict(), dest / "manifest.json")
    return manifest


def runner_image() -> dict[str, str]:
    """Image name, plus its docker image id when docker answers."""
    name = image_name()
    info = {"name": name}
    if shutil.which("docker") is None:
        return info
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", name],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return info
    if proc.returncode == 0 and proc.stdout.strip():
        info["id"] = proc.stdout.strip()
    return info


class SnapshotRecorder:
    """Takes the base snapshot before the backend runs and one per gate round.

    ``wrap_backend`` gives a backend whose ``start`` snapshots the freshly created
    workspace first; ``wrap_runner_factory`` gives a factory that snapshots the
    workspace each time ``run_trial`` starts a gate round.
    """

    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir
        self.snapshots_dir = out_dir / "snapshots"
        self.base: Manifest | None = None
        self.rounds: list[Manifest] = []

    def snapshot_base(self, workspace: Path) -> Manifest:
        self.base = take_snapshot(workspace, self.snapshots_dir / "base")
        return self.base

    def snapshot_round(self, workspace: Path) -> Manifest:
        round_num = len(self.rounds) + 1
        manifest = take_snapshot(workspace, self.snapshots_dir / f"round-{round_num}")
        self.rounds.append(manifest)
        return manifest

    def wrap_runner_factory(self, inner: Callable[[Path], Runner]) -> Callable[[Path], Runner]:
        def factory(workspace: Path) -> Runner:
            self.snapshot_round(workspace)
            return inner(workspace)

        return factory

    def wrap_backend(self, inner: Backend) -> Backend:
        return _SnapshotBackend(inner, self)


class _SnapshotBackend:
    def __init__(self, inner: Backend, recorder: SnapshotRecorder) -> None:
        self._inner = inner
        self._recorder = recorder
        self.name = inner.name

    def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
        self._recorder.snapshot_base(workspace)
        return self._inner.start(task, workspace, budget, out_dir)

    def resume(
        self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
    ) -> Turn:
        return self._inner.resume(session, feedback, workspace, budget, out_dir)


def write_bindings(
    recorder: SnapshotRecorder, task: Task, runner: dict[str, str]
) -> list[dict[str, object]]:
    """Write ``bindings/round-N.json`` for every round that has both a snapshot and a verdict."""
    if recorder.base is None:
        raise RuntimeError("no base snapshot was taken")
    hidden_digest = tree_digest(task.hidden_dir)
    bindings: list[dict[str, object]] = []
    for index, manifest in enumerate(recorder.rounds, start=1):
        verdict_path = recorder.out_dir / "gates" / f"round-{index}.json"
        verdict_bytes = verdict_path.read_bytes()
        verdict = verdict_from_dict(json.loads(verdict_bytes))
        binding: dict[str, object] = {
            "version": BINDING_VERSION,
            "task_id": task.id,
            "round": index,
            "base_digest": recorder.base.digest,
            "candidate_digest": manifest.digest,
            "verdict_sha256": hashlib.sha256(verdict_bytes).hexdigest(),
            "hidden_tests_digest": hidden_digest,
            "runner_image": runner,
            "gates": [{"gate": r.gate, "status": r.status.value} for r in verdict.results],
        }
        write_json(binding, recorder.out_dir / "bindings" / f"round-{index}.json")
        bindings.append(binding)
    return bindings
