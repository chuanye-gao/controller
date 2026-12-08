"""The tool loop itself: message ordering, and what an interrupt leaves behind.

_compact is tested separately; this file covers the code that builds the messages
in the first place. The API rejects a whole conversation over one misplaced
message, so this is the cheapest place to catch that.
"""

import pytest

import controller.main as main


def _reply(content="", calls=()):
    """A model turn, as stream_reply would have assembled it."""
    return main._Reply(
        content=content,
        reasoning="",
        tool_calls=[
            main._ToolCall(name, main._Function(tool, arguments))
            for name, tool, arguments in calls
        ],
        showed_thinking=False,
        showed_answer=bool(content),
    )


@pytest.fixture
def quiet(monkeypatch):
    """Silence the renderer: these tests are about the message list."""
    for name in ("tool_start", "tool_done", "round_end"):
        monkeypatch.setattr(main.ui, name, lambda *a, **k: None)
    monkeypatch.setattr(main.console, "print", lambda *a, **k: None)


def _script(monkeypatch, replies, results=None):
    """Install a fixed sequence of model turns; return the list of tool names run."""
    queue = list(replies)
    executed = []

    def fake_stream(client, messages):
        return queue.pop(0)

    def fake_run_tool(call):
        executed.append(call.function.name)
        return (results or {}).get(call.function.name, "ok")

    monkeypatch.setattr(main, "stream_reply", fake_stream)
    monkeypatch.setattr(main, "run_tool", fake_run_tool)
    return executed


def _call_pairs(messages):
    """Every assistant tool_calls id, and every tool result id, in order."""
    asked, answered = [], []
    for message in messages:
        if message["role"] == "assistant":
            for call in message.get("tool_calls") or []:
                asked.append(call["id"])
        elif message["role"] == "tool":
            answered.append(message["tool_call_id"])
    return asked, answered


def test_a_turn_appends_assistant_then_tool_in_order(monkeypatch, quiet):
    _script(monkeypatch, [
        _reply(calls=[("call_1", "read_file", '{"path": "a.py"}')]),
        _reply("done"),
    ])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]

    executed = main._run_tool_rounds(client=None, messages=messages)

    assert executed == 1
    assert [m["role"] for m in messages] == [
        "system", "user", "assistant", "tool", "assistant",
    ]
    asked, answered = _call_pairs(messages)
    assert asked == answered == ["call_1"]
    assert messages[-1]["content"] == "done"


def test_several_calls_in_one_round_all_get_a_result(monkeypatch, quiet):
    """The model can ask for tools in parallel; dropping one breaks the rest."""
    _script(monkeypatch, [
        _reply(calls=[
            ("call_a", "read_file", '{"path": "a.py"}'),
            ("call_b", "search_text", '{"pattern": "x"}'),
            ("call_c", "list_files", "{}"),
        ]),
        _reply("done"),
    ])
    messages = [{"role": "user", "content": "u"}]

    assert main._run_tool_rounds(client=None, messages=messages) == 3

    asked, answered = _call_pairs(messages)
    assert asked == answered == ["call_a", "call_b", "call_c"]
    # All three results sit between the two assistant messages.
    assert [m["role"] for m in messages] == [
        "user", "assistant", "tool", "tool", "tool", "assistant",
    ]


def test_a_tool_result_keeps_its_own_id(monkeypatch, quiet):
    _script(
        monkeypatch,
        [
            _reply(calls=[("call_1", "read_file", '{"path": "a.py"}')]),
            _reply("done"),
        ],
        results={"read_file": "file contents"},
    )
    messages = [{"role": "user", "content": "u"}]

    main._run_tool_rounds(client=None, messages=messages)

    results = [m for m in messages if m["role"] == "tool"]
    assert results == [
        {"role": "tool", "tool_call_id": "call_1", "content": "file contents"}
    ]


def test_a_failing_request_leaves_the_conversation_usable(monkeypatch, quiet):
    """An exception mid-turn must not leave a tool_calls message unanswered."""
    def broken(client, messages):
        raise RuntimeError("network down")

    monkeypatch.setattr(main, "stream_reply", broken)
    messages = [{"role": "user", "content": "u"}]

    assert main._run_tool_rounds(client=None, messages=messages) == 0
    # Nothing was appended, so the next request is still valid.
    assert [m["role"] for m in messages] == ["user"]


def test_the_tool_round_limit_stops_a_runaway_loop(monkeypatch, quiet):
    monkeypatch.setattr(main, "MAX_TOOL_ROUNDS", 3)
    # Always asks for another tool: without the limit this never ends.
    monkeypatch.setattr(
        main,
        "stream_reply",
        lambda client, messages: _reply(
            calls=[(f"call_{len(messages)}", "list_files", "{}")]
        ),
    )
    monkeypatch.setattr(main, "run_tool", lambda call: "ok")
    messages = [{"role": "user", "content": "u"}]

    assert main._run_tool_rounds(client=None, messages=messages) == 3
    asked, answered = _call_pairs(messages)
    assert asked == answered  # still paired when it gives up


def test_compaction_runs_inside_the_loop(monkeypatch, quiet):
    """The budget has to be applied to a live conversation, not just in theory."""
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 1)
    _script(monkeypatch, [
        _reply(calls=[("call_1", "read_file", '{"path": "a.py"}')]),
        _reply(calls=[("call_2", "read_file", '{"path": "b.py"}')]),
        _reply("done"),
    ], results={"read_file": "X" * 5000})
    messages = [{"role": "user", "content": "u"}]

    main._run_tool_rounds(client=None, messages=messages)

    assert any("[elided" in (m.get("content") or "") for m in messages)
    asked, answered = _call_pairs(messages)
    assert asked == answered
