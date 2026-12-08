"""edit_file: the tool that replaces read-then-rewrite, so its refusals matter.

Every refusal here stands in for a bug that used to be silent: an edit landing in
the wrong place, or a write dropping the part of the file the model never saw.
"""

from conftest import write
from controller import tools

FILE = "src/thing.py"

BODY = """def alpha():
    return 1


def beta():
    return 2
"""


def setup(workspace):
    return write(workspace, FILE, BODY)


def test_edit_replaces_the_one_match(workspace):
    setup(workspace)

    result = tools.edit_file(FILE, "return 1", "return 10")

    assert (workspace / FILE).read_text(encoding="utf-8") == BODY.replace(
        "return 1", "return 10"
    )
    assert "line 2" in result


def test_edit_refuses_an_ambiguous_match_and_says_how_many(workspace):
    setup(workspace)

    result = tools.edit_file(FILE, "return", "yield")

    assert result.startswith(tools.ERROR_PREFIX)
    assert "2 times" in result
    assert (workspace / FILE).read_text(encoding="utf-8") == BODY


def test_edit_refuses_a_match_that_is_not_there(workspace):
    setup(workspace)

    result = tools.edit_file(FILE, "return 3", "return 4")

    assert result.startswith(tools.ERROR_PREFIX)
    assert "not found" in result
    assert (workspace / FILE).read_text(encoding="utf-8") == BODY


def test_replace_all_changes_every_occurrence(workspace):
    setup(workspace)

    result = tools.edit_file(FILE, "return", "yield", replace_all=True)

    assert "2 occurrences" in result
    assert (workspace / FILE).read_text(encoding="utf-8").count("yield") == 2


def test_edit_needs_more_context_than_a_bare_identifier(workspace):
    """The disambiguation hint has to actually work."""
    setup(workspace)

    ambiguous = tools.edit_file(FILE, "def ", "def  ")
    assert ambiguous.startswith(tools.ERROR_PREFIX)

    specific = tools.edit_file(FILE, "def beta():", "def gamma():")
    assert not specific.startswith(tools.ERROR_PREFIX)
    assert "def gamma():" in (workspace / FILE).read_text(encoding="utf-8")


def test_edit_refuses_a_no_op(workspace):
    setup(workspace)
    assert tools.edit_file(FILE, "return 1", "return 1").startswith(tools.ERROR_PREFIX)


def test_edit_reports_a_missing_file(workspace):
    assert tools.edit_file("ghost.py", "a", "b").startswith(tools.ERROR_PREFIX)


def test_edit_preserves_line_endings_and_leaves_no_temp_file(workspace):
    setup(workspace)

    tools.edit_file(FILE, "return 1", "return 10")

    raw = (workspace / FILE).read_bytes()
    assert b"\r\n" not in raw  # the model sent \n, the file keeps \n
    assert [p.name for p in (workspace / "src").iterdir() if p.suffix == ".tmp"] == []


def test_edit_can_change_a_file_too_large_to_have_been_read(workspace):
    """The whole point: a targeted change works without the full text in context."""
    huge = "x = 1\n" * 20_000
    write(workspace, "huge.py", huge)

    result = tools.edit_file("huge.py", "x = 1\n", "x = 2\n", replace_all=True)

    assert not result.startswith(tools.ERROR_PREFIX)
    assert (workspace / "huge.py").read_text(encoding="utf-8").count("x = 2") == 20_000


# -- line endings ----------------------------------------------------------


def test_editing_a_crlf_file_keeps_its_line_endings(workspace):
    """Otherwise a one-line change shows up as a whole-file diff."""
    (workspace / "w.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")

    tools.edit_file("w.txt", "two", "TWO")

    assert (workspace / "w.txt").read_bytes() == b"one\r\nTWO\r\nthree\r\n"


def test_new_files_are_written_with_lf(workspace):
    tools.write_file("new.txt", "a\nb\n")
    assert (workspace / "new.txt").read_bytes() == b"a\nb\n"


def test_replacing_a_crlf_file_keeps_its_line_endings(workspace):
    (workspace / "w.txt").write_bytes(b"one\r\ntwo\r\n")

    tools.write_file("w.txt", "three\nfour\n")

    assert (workspace / "w.txt").read_bytes() == b"three\r\nfour\r\n"


def test_a_model_that_sends_crlf_does_not_double_the_carriage_returns(workspace):
    (workspace / "w.txt").write_bytes(b"one\n")

    tools.edit_file("w.txt", "one", "two\r\nthree")

    assert (workspace / "w.txt").read_bytes() == b"two\nthree\n"
