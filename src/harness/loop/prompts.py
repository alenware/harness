"""System and initial user prompts for the native agent loop."""

from __future__ import annotations

from collections.abc import Sequence

INITIAL_USER_PROMPT = (
    "Solve the task described in the system instructions. "
    "Inspect the workspace, implement your changes, verify them, and stop when done."
)


def build_system_prompt(instruction: str, protected: Sequence[str] = ()) -> str:
    """Build the system prompt from task instruction and protected path rules only."""
    protected_block = (
        "\n".join(f"- `{rule}`" for rule in protected) if protected else "- (none configured)"
    )
    return (
        "You are a coding agent working inside an isolated workspace to solve a software "
        "engineering task.\n\n"
        "## Task\n\n"
        f"{instruction.strip()}\n\n"
        "## Workspace rules\n\n"
        "- All file paths must be relative to the workspace root.\n"
        "- Do not attempt to read or write outside the workspace or inside `.harness/`.\n"
        "- Do not modify, create, or delete files matching these protected rules:\n"
        f"{protected_block}\n\n"
        "## Available tools\n\n"
        "- `view(path, start?, end?)`: view a UTF-8 file with line numbers (max 400 lines per "
        "call) or list a directory.\n"
        "- `str_replace(path, old, new)`: replace an exact substring occurring once in a file.\n"
        "- `write_file(path, content)`: create or overwrite a file, creating parent directories.\n"
        "- `bash(command, timeout_s?)`: run a shell command in the workspace (max 120s).\n\n"
        "## Verification\n\n"
        "When you finish editing and reply without calling any tools, automated hidden checks "
        "(such as tests, strict type checking, property-based tests, and fuzzing) will run "
        "against your workspace. If a check fails, you will receive feedback and another turn "
        "to fix the issue."
    )
