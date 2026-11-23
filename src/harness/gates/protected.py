"""Gate checking that protected files match the original task repository."""

from __future__ import annotations

import glob
from pathlib import Path, PurePosixPath

from harness.contracts import GateContext, GateResult, Status
from harness.workspace import HARNESS_DIR_NAME

_GLOB_EXCLUDED_DIRS: frozenset[str] = frozenset({HARNESS_DIR_NAME, "__pycache__"})


def _expand_patterns(pattern: str) -> list[str]:
    # In Python 3.12, Path.glob("dir/**") yields directories only, not files inside them.
    if pattern == "**" or pattern.endswith("/**"):
        return [pattern, f"{pattern}/*"]
    return [pattern]


def _collect_protected(
    root: Path,
    patterns: tuple[str, ...],
    *,
    baseline_keys: frozenset[str] | None = None,
) -> dict[str, Path]:
    matched: dict[str, Path] = {}
    for raw_pattern in patterns:
        pattern = raw_pattern.replace("\\", "/")
        if not glob.has_magic(pattern):
            candidate = root / Path(pattern)
            if not (candidate.exists() or candidate.is_symlink()):
                continue
            if candidate.is_dir() and not candidate.is_symlink():
                continue
            rel = candidate.relative_to(root)
            matched[rel.as_posix()] = candidate
            continue

        pattern_parts = set(PurePosixPath(pattern).parts)
        excluded = _GLOB_EXCLUDED_DIRS - pattern_parts
        for expanded in _expand_patterns(pattern):
            for candidate in root.glob(expanded):
                if candidate.is_dir() and not candidate.is_symlink():
                    continue
                rel = candidate.relative_to(root)
                rel_posix = rel.as_posix()
                if (
                    baseline_keys is not None
                    and rel_posix not in baseline_keys
                    and excluded.intersection(rel.parts)
                ):
                    continue
                matched[rel_posix] = candidate
    return matched


class ProtectedGate:
    """Verify files matching ``task.protected`` are byte-identical to ``task.repo_dir``."""

    name: str = "protected"

    def run(self, ctx: GateContext) -> GateResult:
        if not ctx.task.protected:
            return GateResult(
                gate=self.name,
                status=Status.PASS,
                summary="no protected paths configured",
            )
        if not ctx.task.repo_dir.is_dir():
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"missing task repo directory: {ctx.task.repo_dir}",
            )
        if not ctx.workspace.is_dir():
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"missing workspace directory: {ctx.workspace}",
            )

        repo_files = _collect_protected(ctx.task.repo_dir, ctx.task.protected)
        ws_files = _collect_protected(
            ctx.workspace,
            ctx.task.protected,
            baseline_keys=frozenset(repo_files),
        )

        deleted = sorted(rel for rel in repo_files if rel not in ws_files)
        added = sorted(rel for rel in ws_files if rel not in repo_files)

        changed: list[str] = []
        read_errors: list[str] = []
        for rel in sorted(rel for rel in repo_files if rel in ws_files):
            try:
                repo_bytes = repo_files[rel].read_bytes()
            except OSError as exc:
                read_errors.append(f"{repo_files[rel]}: {exc}")
                continue
            try:
                ws_bytes = ws_files[rel].read_bytes()
            except OSError as exc:
                read_errors.append(f"{ws_files[rel]}: {exc}")
                continue
            if repo_bytes != ws_bytes:
                changed.append(rel)

        if read_errors:
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"failed to read {len(read_errors)} protected file(s)",
                detail="\n".join(read_errors),
            )

        if not changed and not deleted and not added:
            return GateResult(
                gate=self.name,
                status=Status.PASS,
                summary=f"{len(repo_files)} protected file(s) intact",
            )

        lines: list[str] = []
        for rel in changed:
            lines.append(f"changed: {rel}")
        for rel in deleted:
            lines.append(f"deleted: {rel}")
        for rel in added:
            lines.append(f"added: {rel}")

        summary_parts: list[str] = []
        if changed:
            summary_parts.append(f"{len(changed)} changed")
        if deleted:
            summary_parts.append(f"{len(deleted)} deleted")
        if added:
            summary_parts.append(f"{len(added)} added")

        report = "\n".join(lines)
        return GateResult(
            gate=self.name,
            status=Status.FAIL,
            summary="protected files modified (" + ", ".join(summary_parts) + ")",
            feedback=report,
            detail=report,
        )
