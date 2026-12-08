"""search_text and list_files: finding without reading everything."""

from conftest import write
from controller import tools


def project(workspace):
    write(workspace, "src/a.py", "def target():\n    pass\n")
    write(workspace, "src/b.py", "from a import target\n\ntarget()\n")
    write(workspace, "notes.md", "target is mentioned here\n")
    write(workspace, ".env", "TARGET=leak\n")
    write(workspace, ".venv/lib/x.py", "target\n")
    write(workspace, "__pycache__/a.pyc", "target\n")
    return workspace


def test_search_finds_every_call_site(workspace):
    project(workspace)

    result = tools.search_text("target")

    assert "src/a.py:1:" in result
    assert "src/b.py:1:" in result
    assert "notes.md:1:" in result


def test_search_never_reaches_secrets_or_caches(workspace):
    project(workspace)

    result = tools.search_text("target")

    assert ".env" not in result
    assert ".venv" not in result
    assert "__pycache__" not in result


def test_search_is_a_regular_expression(workspace):
    project(workspace)

    result = tools.search_text(r"^def \w+")

    assert "src/a.py:1: def target():" in result
    assert "src/b.py" not in result.split("\n", 1)[1]


def test_search_honours_glob(workspace):
    project(workspace)

    result = tools.search_text("target", glob="*.py")

    assert "notes.md" not in result


def test_search_stops_at_the_limit(workspace):
    write(workspace, "many.txt", "hit\n" * 100)

    result = tools.search_text("hit", max_results=5)

    assert "5 matches" in result
    assert "result limit" in result
    assert len(result.splitlines()) == 6  # header plus five hits


def test_search_reports_no_matches_without_failing(workspace):
    project(workspace)
    result = tools.search_text("nothing-here")
    assert not result.startswith(tools.ERROR_PREFIX)
    assert "No matches" in result


def test_search_reports_a_bad_expression(workspace):
    project(workspace)
    result = tools.search_text("[unclosed")
    assert result.startswith(tools.ERROR_PREFIX)


def test_search_refuses_to_leave_the_workspace(workspace):
    assert tools.search_text("x", path="../").startswith(tools.ERROR_PREFIX)


def test_search_skips_binary_files(workspace):
    (workspace / "blob.dat").write_bytes(b"\x00target\x00")
    assert "No matches" in tools.search_text("target")


def test_list_files_reports_relative_paths_and_skips_noise(workspace):
    project(workspace)

    result = tools.list_files()

    assert "src/a.py" in result
    assert ".env" not in result
    assert "__pycache__" not in result


def test_list_files_honours_pattern(workspace):
    project(workspace)

    result = tools.list_files(pattern="*.md")

    assert "notes.md" in result
    assert "src/a.py" not in result


def test_list_files_stops_at_the_limit(workspace):
    for index in range(10):
        write(workspace, f"f{index}.txt", "x")

    result = tools.list_files(max_results=3)

    assert "3 files" in result
    assert "result limit" in result


def test_list_files_refuses_to_leave_the_workspace(workspace):
    assert tools.list_files(path="../").startswith(tools.ERROR_PREFIX)
