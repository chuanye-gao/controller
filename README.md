# controller

A terminal conversational agent that works on the project you launch it from. The
model (DeepSeek) calls tools to read and write files, search the web, fetch pages,
and run shell commands, streaming its reasoning and its answer as they arrive.

## Requirements

- A DeepSeek API key
- Python 3.14+ with [uv](https://docs.astral.sh/uv/), or the packaged `controller.exe`

## Run from source

```bash
uv sync
```

Put the key in `.env` at the repository root:

```
DEEPSEEK_API_KEY=sk-...
```

Then:

```bash
uv run controller
```

## Run the packaged binary

Build it:

```bash
uv run pyinstaller controller.spec
```

`dist/controller.exe` can be dropped anywhere. Put a `.env` next to it, then run it
**from the directory you want the agent to work on**:

```
C:\A\controller.exe
```

## Two roots

| | Follows | Contents |
|---|---|---|
| Config | the program (next to the exe, or the repo root in development) | `.env` with the API key |
| Workspace | the shell you launched from | every file the agent can read or write |

Paths the model supplies are resolved against the workspace and rejected if they
escape it. `.env`, `.git`, and `.venv` are always off limits to the file tools.

## Input

The prompt is a real line editor (`prompt_toolkit`), not `input()`; long lines
wrap and scroll instead of overlapping themselves, and double-width characters
stay aligned.

| Key | Does |
|---|---|
| Enter | send the turn |
| Alt+Enter | newline inside one turn |
| Up, Ctrl+R | history (kept in `~/.controller_history`) |
| Ctrl+C | clear the line; on an empty line, leave |
| Ctrl+Z / Ctrl+D | leave |

Redirected input skips the editor and falls back to `input()`.

## Tools

| Tool | Does |
|---|---|
| `read_file` | Read a text file (first 100,000 characters) |
| `write_file` | Create or overwrite a file |
| `web_search` | Search the web, up to 5 results |
| `fetch_url` | Fetch a page as Markdown (first 20,000 characters) |
| `run_command` | Run a shell command in the workspace |

`run_command` merges stdout and stderr and reports the exit code, which the UI
turns into a green or red result line.

> **Warning**: `run_command` does not filter command content yet. Commands run
> through the platform shell with your environment, so `.env` is readable from
> there and a destructive command would succeed.

## Configuration

At the top of `src/controller/main.py`:

- `SYSTEM_PROMPT` - the agent's rules, including "reply in the user's language"
- `MODEL` - defaults to `deepseek-flash`
- `MAX_TOOL_ROUNDS` - tool-call rounds per user turn, defaults to 50
- `SHOW_THINKING` - `False` shows a collapsing spinner, `True` streams the reasoning

## Layout

```
src/controller/
  main.py    conversation loop, streaming, tool rounds
  tools.py   file and web tools, path sandbox
  shell.py   run_command
  ui.py      terminal rendering
```

## License

Not chosen yet.
