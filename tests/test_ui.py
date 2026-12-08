"""The renderer's pure parts: where to cut a growing markdown stream, and how a
tool result is summarized on the one line the user reads."""

import json

from controller import ui

# -- _safe_cut -------------------------------------------------------------


def test_cut_lands_on_a_block_boundary():
    assert ui._safe_cut("abc\n\ndef\n") == 5


def test_cut_is_zero_before_any_blank_line():
    assert ui._safe_cut("abc\ndef") == 0
    assert ui._safe_cut("abc\ndef\n") == 0


def test_cut_never_lands_inside_a_fence():
    """An unterminated code block looks different from a finished one; committing
    half of it would paint the wrong shape into the scrollback."""
    source = "```\ncode\n\nafter empty line\n```\n\ntail\n"

    cut = ui._safe_cut(source)

    assert cut == source.index("\n\n") + 2 + len("after empty line\n```\n") + 1
    assert cut >= source.index("```\n\ntail")


def test_cut_ignores_blank_lines_inside_a_fence():
    assert ui._safe_cut("```\n\n\n") == 0


def test_cut_is_monotonic_as_text_arrives():
    source = "one\n\ntwo\n\n```\ncode\n\nmore\n```\n\nlast"
    previous = 0
    for end in range(len(source) + 1):
        cut = ui._safe_cut(source[:end])
        assert cut >= previous
        assert cut <= end
        previous = cut


# -- _verdict --------------------------------------------------------------


def test_verdict_reads_the_exit_code():
    assert ui._verdict("run_command", "$ ls\nExit code: 0\n") == ("exit 0", ui.OK)
    assert ui._verdict("run_command", "$ ls\nExit code: 1\n") == ("exit 1", ui.BAD)


def test_verdict_flags_a_timeout_and_a_failure_to_start():
    assert ui._verdict("run_command", "Command timed out (60s): sleep")[1] == ui.BAD
    assert ui._verdict("run_command", "Command could not run: nope")[1] == ui.BAD


def test_verdict_flags_tool_errors():
    assert ui._verdict("edit_file", "Error: old_string not found.")[1] == ui.BAD
    assert ui._verdict("read_file", "Tool failed: denied")[1] == ui.BAD


def test_verdict_warns_on_a_truncated_read_without_calling_it_a_failure():
    """Truncation is not an error, but it must not look like a routine success."""
    summary, status = ui._verdict("read_file", "abc\n[TRUNCATED - more follows]")
    assert "truncated" in summary
    assert status == ui.WARN


def test_verdict_keeps_a_normal_read_quiet():
    assert ui._verdict("read_file", "contents") == ("read 8 chars", ui.OK)


def test_verdict_summarizes_search_and_edit():
    assert "3 matches" in ui._verdict("search_text", "3 matches for /x/:\na")[0]
    assert "Edited" in ui._verdict("edit_file", "Edited a.py at line 2: 1 occurrence")[0]


def test_verdict_handles_empty_output():
    assert ui._verdict("run_command", "   ") == ("(no output)", ui.OK)


# -- _brief ----------------------------------------------------------------


def test_brief_shows_the_one_field_worth_showing():
    arguments = json.dumps({"path": "a.py", "old_string": "x", "new_string": "yy"})
    assert ui._brief("edit_file", arguments) == "a.py  (1 -> 2 chars)"


def test_brief_for_search_and_listing():
    assert ui._brief("search_text", json.dumps({"pattern": "def x"})) == "/def x/"
    assert (
        ui._brief("search_text", json.dumps({"pattern": "x", "glob": "*.py"}))
        == "/x/  in *.py"
    )
    assert ui._brief("list_files", json.dumps({"path": "src"})) == "src  *"


def test_brief_survives_garbage_arguments():
    assert ui._brief("read_file", "{not json") == "{not json"


def test_brief_never_returns_more_than_one_line():
    arguments = json.dumps({"path": "a.py", "content": "line\nline\nline"})
    assert "\n" not in ui._brief("write_file", arguments)
