"""Terminal rendering: one line per event.

Nothing here may raise outward - a broken glyph or a missing tool layer must not
take the conversation down with it.
"""

import io
import json
import sys
import time
from pathlib import Path
from typing import Any

from rich import box
from rich.console import Console
from rich.live import Live
from rich.markdown import CodeBlock, Heading, Markdown
from rich.panel import Panel
from rich.rule import Rule
from rich.syntax import Syntax
from rich.text import Text

# The tool layer owns the wording of its result text; ui.py only parses it.
try:
    from controller.shell import EXIT_CODE_PREFIX, TIMEOUT_PREFIX, UNRUNNABLE_PREFIX
    from controller.tools import ERROR_PREFIX, FAILURE_PREFIX
except Exception:  # UI stays importable even if the tool layer is broken
    ERROR_PREFIX, FAILURE_PREFIX = "Error: ", "Tool failed: "
    EXIT_CODE_PREFIX = "Exit code: "
    TIMEOUT_PREFIX, UNRUNNABLE_PREFIX = "Command timed out", "Command could not run"


# Single writer for the whole program. main.py shares this instance so the
# thinking spinner and the streaming answer never fight over the same line.
console = Console()


# Unicode first, ASCII fallback: Windows code pages routinely lack these.
_GLYPHS_SOURCE = {
    "think": ("✻", "*"),
    "tool": ("⚙", ">"),
    "ok": ("✓", "+"),
    "warn": ("⚠", "!"),
    "bad": ("✗", "x"),
    "arrow": ("▸", ">"),
    "prompt": ("❯", ">"),
    "more": ("⋮", "..."),
}

_GLYPHS: dict[str, str] | None = None


def _can_encode(text: str) -> bool:
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def _glyphs() -> dict[str, str]:
    """Resolved on first use: main.py widens stdout to UTF-8 after importing this."""
    global _GLYPHS
    if _GLYPHS is None:
        _GLYPHS = {
            key: char if _can_encode(char) else fallback
            for key, (char, fallback) in _GLYPHS_SOURCE.items()
        }
    return _GLYPHS


def glyph(name: str) -> str:
    """A display symbol that the current terminal can actually print."""
    return _glyphs().get(name, "")


# -- input ---------------------------------------------------------------


def _label() -> str:
    """The prompt, built per call: the glyph fallback is only known once
    main.py has widened stdout to UTF-8."""
    return f"You {glyph('prompt')} "


def _pad(width: int, line_number: int, soft_wrap: bool) -> str:
    """Continuation lines start under the text, not under the prompt."""
    return " " * width


def _history() -> Any:
    """Shared history file, so up-arrow still works after a restart."""
    try:
        from prompt_toolkit.history import FileHistory

        return FileHistory(str(Path.home() / ".controller_history"))
    except Exception:
        return None


def _build_session(stdin: Any = None, stdout: Any = None) -> Any:
    """The editor. Streams are injectable so tests can drive it from a pipe."""
    from prompt_toolkit import PromptSession
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.styles import Style

    keys = KeyBindings()

    @keys.add("enter")
    def submit(event: Any) -> None:
        # multiline mode maps Enter to a newline; a turn should be one keypress.
        event.current_buffer.validate_and_handle()

    @keys.add("escape", "enter")
    def newline(event: Any) -> None:
        # Alt+Enter: the newline Enter used to give, for pasting a paragraph.
        event.current_buffer.insert_text("\n")

    @keys.add("c-c")
    def interrupt(event: Any) -> None:
        # First Ctrl+C drops the draft; on an empty line it leaves the program.
        if event.current_buffer.text:
            event.current_buffer.reset()
        else:
            raise KeyboardInterrupt

    return PromptSession(
        input=stdin,
        output=stdout,
        key_bindings=keys,
        history=_history(),
        style=Style.from_dict({"prompt": "bold ansicyan"}),
        multiline=True,
        prompt_continuation=_pad,
        complete_while_typing=False,
    )


_session: Any = None
# Set when the line editor cannot run here: redirected streams, or a console
# prompt_toolkit cannot draw on. Every later turn goes straight to input().
_session_unusable = False


def _interactive() -> bool:
    """Both ends must be a terminal: the editor draws where input() never does."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except Exception:
        return False


def _plain_input(label: str) -> str:
    """The fallback: rich's input, which is all a redirected stream needs."""
    return console.input(f"[bold cyan]{label}[/]")


def ask() -> str:
    """One turn of user input, edited and wrapped the way a shell does it.

    rich's Console.input() prints the prompt itself and then calls input(""),
    so the terminal's line editor starts counting from column 0 and repaints
    over the prompt; and the built-in reader keeps its cursor position as if a
    line never wraps, which is what makes long input overlap itself. Both go
    away when the program owns the layout of the line, which prompt_toolkit
    does - together with history, cursor movement and double-width characters.
    """
    global _session, _session_unusable
    label = _label()

    if _session_unusable or not _interactive():
        return _plain_input(label)

    try:
        if _session is None:
            _session = _build_session()
        from prompt_toolkit.formatted_text import FormattedText

        return _session.prompt(FormattedText([("class:prompt", label)]))
    except EOFError:
        raise  # Ctrl+Z / Ctrl+D ends the conversation, it is not a failure
    except Exception:
        # No prompt_toolkit, or no console it can draw on. One broken turn must
        # not cost the user the rest of the session.
        _session_unusable = True
        return _plain_input(label)


# -- tool lines ----------------------------------------------------------


def _secs(elapsed: float) -> str:
    if elapsed < 1:
        return f"{elapsed:.2f}s"
    if elapsed < 60:
        return f"{elapsed:.1f}s"
    return f"{elapsed:.0f}s"


def _clip(text: str, limit: int = 96) -> str:
    """Collapse to one line and truncate."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _brief(name: str, arguments: str) -> str:
    """Turn the JSON argument string into the one field worth showing."""
    try:
        data = json.loads(arguments or "{}")
    except ValueError:
        return _clip(arguments)

    if not isinstance(data, dict):
        return _clip(arguments)

    if name == "read_file":
        return str(data.get("path", ""))
    if name == "write_file":
        content = data.get("content") or ""
        return f"{data.get('path', '')} ({len(content)} chars)"
    if name == "edit_file":
        before = len(data.get("old_string") or "")
        after = len(data.get("new_string") or "")
        return f"{data.get('path', '')}  ({before} -> {after} chars)"
    if name == "search_text":
        suffix = f"  in {data['glob']}" if data.get("glob") else ""
        return f"/{_clip(str(data.get('pattern', '')), 60)}/{suffix}"
    if name == "list_files":
        return f"{data.get('path', '.')}  {data.get('pattern', '*')}"
    if name == "run_command":
        return f"$ {_clip(str(data.get('command', '')), 80)}"
    if name == "web_search":
        return str(data.get("query", ""))
    if name == "fetch_url":
        return _clip(str(data.get("url", "")), 80)
    return _clip(arguments)


def tool_start(name: str, arguments: str) -> None:
    try:
        console.print(
            f"  {glyph('tool')} {name}  {_brief(name, arguments)}",
            style="yellow",
            markup=False,
            highlight=False,
            soft_wrap=True,  # never reflow: a second line would break the log format
        )
    except Exception:
        pass


OK, WARN, BAD = "ok", "warn", "bad"


def _verdict(name: str, result: str) -> tuple[str, str]:
    """Summarize a tool result and classify it: OK, WARN or BAD.

    run_tool already turned failures into text, so this only reads strings.
    WARN exists for results that succeeded but should not be trusted as complete -
    a truncated read is how a file gets silently overwritten with its own prefix.
    """
    result = (result or "").strip()
    if not result:
        return "(no output)", OK

    first = result.splitlines()[0]

    if result.startswith((TIMEOUT_PREFIX, UNRUNNABLE_PREFIX)):
        return _clip(first, 80), BAD

    if name == "run_command":
        for line in result.splitlines():
            if line.startswith(EXIT_CODE_PREFIX):
                code = line[len(EXIT_CODE_PREFIX) :].strip()
                return f"exit {code}", BAD if code != "0" else OK
        return _clip(first, 80), BAD

    if result.startswith(ERROR_PREFIX) or first.startswith(FAILURE_PREFIX):
        return _clip(first, 80), BAD

    if name == "read_file":
        if "TRUNCATED" in result:
            return f"read {len(result)} chars (truncated)", WARN
        return f"read {len(result)} chars", OK

    return _clip(first, 80), OK


_VERDICT_LOOK = {
    OK: ("ok", "dim"),
    WARN: ("warn", "yellow"),
    BAD: ("bad", "red"),
}


def tool_done(name: str, result: str, elapsed: float) -> None:
    try:
        summary, status = _verdict(name, result)
        symbol, style = _VERDICT_LOOK.get(status, _VERDICT_LOOK[OK])
        console.print(
            f"    {glyph(symbol)} {summary}  ·  {_secs(elapsed)}",
            style=style,
            markup=False,
            highlight=False,
            soft_wrap=True,
        )
    except Exception:
        pass


class _LeftHeading(Heading):
    """Headings start at the left margin, with a rule under a top-level title.

    rich centres h1, which reads badly in a transcript that is otherwise flush
    left.
    """

    def __rich_console__(self, console: Console, options):
        text = self.text.copy()
        text.justify = "left"
        if self.tag == "h1":
            yield Text("")
            yield text
            yield Rule(style="grey37")
        elif self.tag == "h2":
            yield Text("")
            yield text
        else:
            yield text


class _BoxedCode(CodeBlock):
    """Code gets a border and a language label instead of bare inset padding."""

    def __rich_console__(self, console: Console, options):
        code = str(self.text).rstrip()
        syntax = Syntax(
            code, self.lexer_name, theme=self.theme, word_wrap=True, padding=0
        )
        label = self.lexer_name if self.lexer_name not in ("", "text") else None
        yield Panel(
            syntax,
            box=box.ROUNDED,
            border_style="grey37",
            padding=(0, 1),
            title=label,
            title_align="left",
        )


class AssistantMarkdown(Markdown):
    """Markdown tuned for a reply: flush-left headings, boxed fenced code."""

    elements = {
        **Markdown.elements,
        "heading_open": _LeftHeading,
        "fence": _BoxedCode,
        "code_block": _BoxedCode,
    }


_FENCES = ("```", "~~~")


def _safe_cut(text: str) -> int:
    """Length of the longest prefix that is provably a whole number of blocks.

    A blank line closes the block above it, so rendering that prefix on its own
    gives exactly what it contributes to the full document. Everything past the
    last such blank line is still growing and must be repainted, not committed.
    A fence is never cut through: an unterminated code block has a different
    shape from a finished one.
    """
    inside = False
    cut = 0
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith(_FENCES):
            inside = not inside
        offset += len(line)
        if not inside and not stripped and line.endswith("\n"):
            cut = offset
    return cut


class MarkdownStream:
    """Renders a reply as Markdown while it arrives.

    Finished blocks are printed once into the real scrollback; only the block
    still being written is repainted in a Live region. Committing what has
    settled keeps the scrollback buffer usable - selection, search and terminal
    reflow all keep working on it - and keeps the cost of a frame proportional
    to the open block rather than to the length of the reply.

    The Live region is deliberately kept shorter than the screen: rich moves the
    cursor up by the height of its previous render, so a region taller than the
    terminal scrolls away from its own origin. When the open block outgrows the
    budget only its tail is shown, and the whole block is committed correctly
    once it closes.
    """

    MIN_DELAY = 1 / 20  # repaint at most this often...
    MAX_DELAY = 2.0  # ...and no more rarely than this, however slow a render gets

    def __init__(self, console: Console) -> None:
        self.console = console
        self.source = ""  # every chunk received
        self.committed = 0  # how much of source is already in the scrollback
        self.live: Live | None = None
        self.headed = False
        self.when = 0.0
        self.delay = self.MIN_DELAY

    def begin(self) -> None:
        if self.headed:
            return
        self.headed = True
        try:
            self.console.print(
                f"Assistant {glyph('arrow')}", style="bold green", markup=False
            )
        except Exception:
            pass

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        self.begin()
        self.source += chunk

        now = time.monotonic()
        if now - self.when < self.delay:
            return
        self.when = now

        started = time.monotonic()
        try:
            self._pump(final=False)
        except Exception:
            pass
        # A render that blew the frame budget will blow the next one too: back
        # off instead of queueing updates the user cannot see arriving.
        self.delay = min(
            max((time.monotonic() - started) * 10, self.MIN_DELAY), self.MAX_DELAY
        )

    def close(self) -> None:
        try:
            if self.source:
                self._pump(final=True)
        except Exception:
            pass
        finally:
            self._stop()

    # -- rendering ---------------------------------------------------------

    def _render(self, markdown: str) -> Text:
        """Markdown to styled text, laid out at this console's width."""
        if not markdown.strip():
            return Text("")
        buffer = io.StringIO()
        try:
            # A throwaway console owns the layout, so width and colour depth are
            # settled before the text reaches the real one.
            sub = Console(
                file=buffer,
                width=max(self.console.width, 20),
                force_terminal=True,
                color_system="truecolor",
                legacy_windows=False,
                highlight=False,
                emoji=False,
            )
            sub.print(AssistantMarkdown(markdown))
        except Exception:
            return Text(markdown)

        text = Text.from_ansi(buffer.getvalue())
        # Justified lines are padded out to the full width. That survives a
        # copy-paste as trailing blanks, and nothing here needs it.
        lines = text.split("\n", allow_blank=True)
        for line in lines:
            line.rstrip()  # in place
        return Text("\n").join(lines)

    def _budget(self) -> int:
        """Lines the Live region may occupy without risking cursor drift."""
        height = self.console.height or 24
        return max(4, height - 2)

    def _tail_view(self, text: Text) -> Text:
        """The last lines of an over-long open block, flagged as truncated."""
        budget = self._budget()
        lines = text.split("\n", allow_blank=True)
        if len(lines) <= budget:
            return text
        return Text("\n").join(
            [Text(glyph("more"), style="dim"), *lines[-(budget - 1) :]]
        )

    def _pump(self, final: bool) -> None:
        if not self.console.is_terminal:
            # Nothing to repaint against: render once, when the reply is done.
            if final and len(self.source) > self.committed:
                self.console.print(self._render(self.source[self.committed :]))
                self.committed = len(self.source)
            return

        if self.live is None:
            self.live = Live(
                Text(""),
                console=self.console,
                auto_refresh=False,
                vertical_overflow="crop",
            )
            self.live.start()

        edge = len(self.source) if final else _safe_cut(self.source)
        if edge > self.committed:
            settled = self.source[self.committed : edge]
            self.committed = edge
            # Straight to the scrollback, above the Live region.
            self.console.print(self._render(settled), soft_wrap=True)

        tail = self.source[edge:]
        self.live.update(
            self._tail_view(self._render(tail)) if tail.strip() else Text("")
        )
        self.live.refresh()

        if final:
            self._stop()

    def _stop(self) -> None:
        if self.live is None:
            return
        try:
            self.live.stop()
        except Exception:
            pass
        self.live = None


class Thinking:
    """Thinking indicator: a spinner that collapses to one line, or raw text when show=True.

    streamed records whether raw mode left a line open, so the caller knows
    whether a newline is owed before the answer starts.
    """

    def __init__(self, show: bool = False) -> None:
        self.show = show
        self.parts: list[str] = []
        self.streamed = False
        self._status = None
        self._started = False
        self._done = False
        self._t0 = time.monotonic()

    def feed(self, text: str) -> None:
        if not text:
            return
        self.parts.append(text)

        if self.show:
            if not self._started:
                console.print(f"thinking {glyph('arrow')} ", style="dim", end="", markup=False)
                self._started = True
                self.streamed = True
            console.print(text, style="dim", end="", markup=False, highlight=False)
            return

        if self._status is None:
            self._status = console.status(f"{glyph('think')} Thinking...", spinner="dots")
            self._status.start()

    def finish(self) -> None:
        """Idempotent: both the normal path and the error path call it."""
        if self._done:
            return
        self._done = True

        if self._status is not None:
            self._status.stop()
            self._status = None

        if self.streamed:
            console.print()
        elif self.parts:
            console.print(
                f"{glyph('think')} Thinking {_secs(time.monotonic() - self._t0)}",
                style="dim",
                markup=False,
            )


def round_end(elapsed: float, tool_calls: int) -> None:
    try:
        parts = [_secs(elapsed)]
        if tool_calls:
            parts.append(f"{tool_calls} tool call" + ("" if tool_calls == 1 else "s"))
        console.print(f"  -- {' · '.join(parts)}", style="dim", markup=False, soft_wrap=True)
    except Exception:
        pass
