"""Gate checking that protected files match the original task repository."""

from __future__ import annotations

from pathlib import Path

from harness.contracts import GateContext, GateResult, Status
from harness.workspace import HARNESS_DIR_NAME


def _expand_patterns(raw_pattern: str) -> list[str]:
    pattern = raw_pattern.replace("\\", "/")
    # In Python 3.12, Path.glob("dir/**") yields directories only, not files inside them.
    if pattern == "**" or pattern.endswith("/**"):
        return [pattern, f"{pattern}/*"]
    return [pattern]


def _collect_protected(root: Path, patterns: tuple[str, ...]) -> dict[str, Path]:
    matched: dict[str, Path] = {}
    for raw_pattern in patterns:
        for pattern in _expand_patterns(raw_pattern):
            for candidate in root.glob(pattern):
                if candidate.is_dir() and not candidate.is_symlink():
                    continue
                rel = candidate.relative_to(root)
                if HARNESS_DIR_NAME in rel.parts or "__pycache__" in rel.parts:
                    continue
                matched[rel.as_posix()] = candidate
    return matched


def _safe_read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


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
        ws_files = _collect_protected(ctx.workspace, ctx.task.protected)

        deleted = sorted(rel for rel in repo_files if rel not in ws_files)
        added = sorted(rel for rel in ws_files if rel not in repo_files)
        changed = sorted(
            rel
            for rel in repo_files
            if rel in ws_files
            and _safe_read_bytes(repo_files[rel]) != _safe_read_bytes(ws_files[rel])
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
