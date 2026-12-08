"""run_command: run one shell command inside the workspace.

Kept out of tools.py on purpose - a command tool is where filtering would have to
go, so it should be one file. There is no filtering yet: `.env` is reachable from
here even though the file tools refuse it.
"""

import os
import subprocess

COMMAND_MAX_OUTPUT = 20_000  # chars returned to the model
COMMAND_DEFAULT_TIMEOUT = 60
COMMAND_MAX_TIMEOUT = 300

# Parsed by ui.py; keep the producers and consumers in sync.
EXIT_CODE_PREFIX = "Exit code: "
TIMEOUT_PREFIX = "Command timed out"
UNRUNNABLE_PREFIX = "Command could not run"


def _workspace_path(path: str):
    """Reuse tools.py path checks. Imported lazily: tools.py imports this module."""
    from controller.tools import _safe_path

    return _safe_path(path)


def _decode(data: bytes) -> str:
    """cmd.exe speaks the ANSI code page while git and python speak UTF-8."""
    if not data:
        return ""
    for encoding in ("utf-8", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def run_command(command: str, cwd: str = ".", timeout: int = 60) -> str:
    """Run a command in the workspace and return exit code plus merged output."""
    command = (command or "").strip()
    if not command:
        return "Error: empty command."

    try:
        limit = int(timeout)
    except (TypeError, ValueError):
        limit = COMMAND_DEFAULT_TIMEOUT
    limit = max(1, min(limit, COMMAND_MAX_TIMEOUT))

    try:
        workdir = _workspace_path(cwd or ".")
    except ValueError as error:
        return f"Error: {error}"

    if not workdir.is_dir():
        return f"Error: no such directory: {cwd}"

    # No command filtering here yet.

    env = os.environ.copy()
    env.update({
        "GIT_PAGER": "cat",          # a pager would block waiting for a keypress
        "PAGER": "cat",
        "GIT_TERMINAL_PROMPT": "0",  # fail fast instead of waiting for a password
    })

    try:
        completed = subprocess.run(
            command,
            shell=True,
            cwd=str(workdir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=limit,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return f"{TIMEOUT_PREFIX} ({limit}s): {command}"
    except OSError as error:
        return f"{UNRUNNABLE_PREFIX}: {error}"

    output = (_decode(completed.stdout) + _decode(completed.stderr)).rstrip()

    truncated = ""
    if len(output) > COMMAND_MAX_OUTPUT:
        output = output[:COMMAND_MAX_OUTPUT]
        truncated = f"\n[Output truncated to the first {COMMAND_MAX_OUTPUT} characters]"

    lines = [f"$ {command}", f"{EXIT_CODE_PREFIX}{completed.returncode}"]
    if output:
        lines.append("")
        lines.append(output + truncated)
    else:
        lines.append("(no output)")

    return "\n".join(lines)


RUN_COMMAND_TOOL = {
    "type": "function",
    "function": {
        "name": "run_command",
        "description": (
            "Run a shell command in the workspace and return its exit code and output. "
            "Use it for git, tests, directory listings, builds; prefer read_file and "
            "write_file for files. Commands run through the platform shell and are not "
            "filtered yet, so avoid anything destructive."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "The command to run, e.g. git status or uv run pytest",
                },
                "cwd": {
                    "type": "string",
                    "description": (
                        "Directory to run in, relative to the workspace root "
                        "(default: . - the workspace root)"
                    ),
                },
                "timeout": {
                    "type": "integer",
                    "description": "Seconds to wait, default 60, maximum 300",
                    "minimum": 1,
                    "maximum": 300,
                },
            },
            "required": ["command"],
        },
    },
}
