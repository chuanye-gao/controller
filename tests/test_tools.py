"""The file tools: path sandbox, atomic writes, and honest truncation."""

import pytest

from conftest import write
from controller import tools


# -- path sandbox ----------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["../outside.txt", "../../etc/passwd", ".env", ".git/config", ".venv/pyvenv.cfg"],
)
def test_safe_path_refuses_escapes_and_secrets(workspace, path):
    with pytest.raises(ValueError):
        tools._safe_path(path)


def test_safe_path_allows_normal_files(workspace):
    assert tools._safe_path("src/main.py") == workspace / "src" / "main.py"


def test_read_file_cannot_reach_an_absolute_secret(workspace, tmp_path):
    (tmp_path / "secret.txt").write_text("hidden", encoding="utf-8")
    with pytest.raises(ValueError):
        tools._safe_path(str(tmp_path / "secret.txt"))


# -- write_file ------------------------------------------------------------


def test_write_file_creates_parents_and_keeps_content_verbatim(workspace):
    result = tools.write_file("a/b/c.txt", "one\ntwo\n")

    assert (workspace / "a/b/c.txt").read_bytes() == b"one\ntwo\n"
    assert "Created" in result


def test_write_file_reports_replacement(workspace):
    write(workspace, "f.txt", "old")
    assert "Replaced" in tools.write_file("f.txt", "new")


def test_write_file_leaves_no_temp_files_behind(workspace):
    tools.write_file("f.txt", "content")

    leftovers = [p.name for p in workspace.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_write_file_overwrites_atomically(workspace):
    """The original is intact until the rename: nothing observes a partial file."""
    write(workspace, "f.txt", "original")

    replaced = []
    real_replace = tools.os.replace

    def spy(source, destination):
        # At the moment of the swap the target still holds the old content and
        # the temp file holds all of the new content.
        replaced.append((workspace / "f.txt").read_text(encoding="utf-8"))
        return real_replace(source, destination)

    tools.os.replace = spy
    try:
        tools.write_file("f.txt", "new")
    finally:
        tools.os.replace = real_replace

    assert replaced == ["original"]
    assert (workspace / "f.txt").read_text(encoding="utf-8") == "new"


# -- read_file -------------------------------------------------------------


def test_read_file_returns_small_files_whole(workspace):
    write(workspace, "f.txt", "hello")
    assert tools.read_file("f.txt") == "hello"


def test_read_file_marks_truncation_loudly(workspace):
    write(workspace, "big.txt", "x" * (tools.MAX_READ_CHARS + 10))

    result = tools.read_file("big.txt")

    assert "TRUNCATED" in result
    assert "edit_file" in result
    # The truncation notice must be the last thing, so it is not skimmed past.
    assert result.rstrip().endswith("]")


def test_read_file_reports_binary_instead_of_dumping_it(workspace):
    (workspace / "blob.bin").write_bytes(b"\x00\x01\x02")

    result = tools.read_file("blob.bin")

    assert result.startswith(tools.ERROR_PREFIX)
    assert "binary" in result


def test_read_file_reports_a_missing_file(workspace):
    result = tools.read_file("ghost.txt")
    assert result.startswith(tools.ERROR_PREFIX)
    assert "no such file" in result


# -- run_tool: failures are text, never exceptions -------------------------


class _FakeCall:
    def __init__(self, name, arguments):
        self.function = type("F", (), {"name": name, "arguments": arguments})()


def test_run_tool_reports_unknown_tool():
    assert "no such tool" in tools.run_tool(_FakeCall("nope", "{}"))


def test_run_tool_reports_bad_json():
    result = tools.run_tool(_FakeCall("read_file", "{not json"))
    assert result.startswith(tools.FAILURE_PREFIX)


def test_run_tool_reports_escaped_path_as_text(workspace):
    result = tools.run_tool(_FakeCall("read_file", '{"path": "../x"}'))
    assert result.startswith(tools.ERROR_PREFIX)
    assert "workspace" in result


def test_no_file_tool_can_touch_a_secret(workspace):
    """read, write and edit must refuse identically - one gap is all it takes."""
    write(workspace, ".env", "KEY=1")
    write(workspace, ".git/config", "x")

    for path in (".env", ".git/config"):
        for result in (
            tools.read_file(path),
            tools.write_file(path, "owned"),
            tools.edit_file(path, "K", "J"),
            tools.search_text("KEY", path=path),
            tools.list_files(path=path),
        ):
            assert result.startswith(tools.ERROR_PREFIX), result

    assert (workspace / ".env").read_text(encoding="utf-8") == "KEY=1"


def test_run_tool_dispatches(workspace):
    write(workspace, "f.txt", "hi")
    assert tools.run_tool(_FakeCall("read_file", '{"path": "f.txt"}')) == "hi"
