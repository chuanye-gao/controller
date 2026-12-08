# controller

A terminal conversational agent that works on the project you launch it from. The
model (DeepSeek) calls tools to read, edit and write files, search the project, search
the web, fetch pages, and run shell commands, streaming its reasoning and its answer
as they arrive.

For the reasoning behind the design, the invariants worth protecting, and what is
deliberately not built, see **[PROJECT.md](PROJECT.md)**.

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
escape it. `.env`, `.git`, and `.venv` are always off limits to every file tool.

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
| `read_file` | Read a text file; truncation is announced in the result |
| `write_file` | Create a file, or replace one wholesale (atomic) |
| `edit_file` | Replace one exact string; ambiguous matches are refused |
| `search_text` | Regex search, returns `path:line:text` |
| `list_files` | Glob the workspace and return relative paths |
| `web_search` | Search the web, up to 5 results |
| `fetch_url` | Fetch a page as Markdown (first 20,000 characters) |
| `run_command` | Run a shell command in the workspace |

Prefer `edit_file` for changes: it sends only the lines that change, and it cannot
lose the part of a large file the model never saw.

`run_command` merges stdout and stderr and reports the exit code, which the UI
turns into a green or red result line.

> **Warning**: `run_command` does not filter command content yet. Commands run
> through the platform shell with your environment, so `.env` is readable from
> there and a destructive command would succeed. The file tools refuse `.env`;
> the shell does not.

## Context

The conversation is append-only, so the program keeps a character budget
(`MAX_CONTEXT_CHARS`). When it is exceeded, tool results are shortened to their
first line plus a line saying how much was elided - oldest first, stopping as soon
as the conversation is back under budget, and never touching the most recent
result. Nothing is removed, so the message pairing the API requires is never
broken. You see `-- compacted N older tool results` when it happens.

## Tests

```bash
uv run pytest
```

Fast, offline, no API key needed. They cover the things that fail silently: the
path sandbox, atomic writes, ambiguous edits, the context compactor, the tool-call
fragment reassembly, and the markdown stream's cut points. See `PROJECT.md`.

## Configuration

At the top of `src/controller/main.py`:

- `SYSTEM_PROMPT` - the agent's rules, including "reply in the user's language"
- `MODEL` - defaults to `deepseek-flash`
- `MAX_TOOL_ROUNDS` - tool-call rounds per user turn, defaults to 50
- `SHOW_THINKING` - `False` shows a collapsing spinner, `True` streams the reasoning
- `MAX_CONTEXT_CHARS` / `KEEP_RECENT_TURNS` / `KEEP_NEWEST_RESULT` - the context
  budget (see `PROJECT.md` section 6 for what each one actually protects)

## Layout

```
src/controller/
  main.py    conversation loop, streaming, tool rounds, context budget
  tools.py   file tools, path sandbox, web tools
  shell.py   run_command
  ui.py      terminal rendering
tests/
  conftest.py    throwaway workspace fixture
  test_tools.py  sandbox, atomic writes, truncation, error-as-text
  test_edit.py   edit_file's refusals
  test_search.py search_text and list_files
  test_context.py compaction and stream reassembly
  test_ui.py     cut points and result classification
  test_loop.py   message pairing, round limit, compaction inside the loop
```

## License

Not chosen yet.
