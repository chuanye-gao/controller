"""The context budget and stream reassembly - the two things that fail silently.

If _compact ever breaks message pairing, every later request fails; if the
fragment merge is wrong, the model's tool arguments arrive truncated and it looks
like the model's fault. Neither shows up in normal use until it does.
"""

from types import SimpleNamespace

import controller.main as main

# -- helpers ---------------------------------------------------------------


def _turn(number: int, size: int = 2000) -> list[dict]:
    """One complete user turn: question, tool call, tool result."""
    return [
        {"role": "user", "content": f"question {number}"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": f"call_{number}",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": '{"path": "f.txt"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": f"call_{number}", "content": "R" * size},
    ]


def _conversation(turns: int, size: int = 2000) -> list[dict]:
    messages = [{"role": "system", "content": "system prompt"}]
    for number in range(turns):
        messages.extend(_turn(number, size))
    return messages


# -- _compact --------------------------------------------------------------


def test_compaction_does_nothing_under_budget(monkeypatch):
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 10_000_000)
    messages = _conversation(3)
    before = [dict(message) for message in messages]

    assert main._compact(messages) == 0
    assert messages == before


def test_compaction_shortens_old_tool_results(monkeypatch):
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 5000)
    messages = _conversation(10)

    elided = main._compact(messages)

    assert elided > 0
    assert "[elided" in messages[3]["content"]
    # The tail that the model is working on stays exactly as it was.
    assert messages[-1]["content"] == "R" * 2000


def test_compaction_never_removes_or_reorders_messages(monkeypatch):
    """Pairing is structural: an assistant(tool_calls) without its tool results
    makes every request after it fail."""
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 5000)
    messages = _conversation(10)
    roles_before = [message["role"] for message in messages]
    ids_before = [
        message.get("tool_call_id") for message in messages if message["role"] == "tool"
    ]

    main._compact(messages)

    assert [message["role"] for message in messages] == roles_before
    assert [
        message.get("tool_call_id") for message in messages if message["role"] == "tool"
    ] == ids_before


def test_compaction_never_touches_the_system_prompt_or_the_question(monkeypatch):
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 5000)
    messages = _conversation(10)

    main._compact(messages)

    assert messages[0]["content"] == "system prompt"
    assert messages[1]["content"] == "question 0"


def test_compaction_stops_once_the_cheap_results_are_gone(monkeypatch):
    """Second pass is a no-op instead of churning the same messages."""
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 5000)
    messages = _conversation(10)

    main._compact(messages)
    assert main._compact(messages) == 0


def test_compaction_leaves_a_conversation_under_budget_alone(monkeypatch):
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 10_000_000)
    messages = _conversation(2)
    before = [dict(message) for message in messages]

    assert main._compact(messages) == 0
    assert messages == before


def test_compaction_never_elides_the_result_it_just_received(monkeypatch):
    """Eliding the newest result makes the model re-run the same tool forever."""
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 1)
    messages = _conversation(1)

    assert main._compact(messages) == 0
    assert messages[-1]["content"] == "R" * 2000


def test_one_huge_turn_is_compacted_within_the_turn(monkeypatch):
    """The recent window is a preference, not a wall.

    A single turn that reads forty files overflows on its own; if the window were
    untouchable, compaction would never fire exactly when it is needed.
    """
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 3000)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "read them all"}]
    for number in range(8):
        messages.extend(_turn(number, size=2000)[1:])  # assistant + tool, one turn

    elided = main._compact(messages)

    assert elided > 0
    assert "[elided" in messages[3]["content"]
    assert messages[-1]["content"] == "R" * 2000


def test_compaction_stops_as_soon_as_it_is_back_under_budget(monkeypatch):
    """Eliding everything would throw away evidence the model is still using."""
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 10_000)
    messages = _conversation(20)  # 40,000 characters of results
    tool_indices = [i for i, m in enumerate(messages) if m["role"] == "tool"]

    main._compact(messages)

    untouched = [i for i in tool_indices if messages[i]["content"] == "R" * 2000]
    assert 1 < len(untouched) < len(tool_indices)  # stopped partway, not at the end
    assert main._message_chars(messages) <= 10_000


def test_the_oldest_results_go_first(monkeypatch):
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 10_000)
    messages = _conversation(20)
    tool_indices = [i for i, m in enumerate(messages) if m["role"] == "tool"]

    main._compact(messages)

    assert "[elided" in messages[tool_indices[0]]["content"]
    assert messages[tool_indices[-1]]["content"] == "R" * 2000


def test_compaction_never_breaks_a_tool_result_out_of_its_pair(monkeypatch):
    """Every surviving tool message must still follow its assistant tool_calls."""
    monkeypatch.setattr(main, "MAX_CONTEXT_CHARS", 5000)
    messages = _conversation(10)

    main._compact(messages)

    pending = set()
    for message in messages:
        if message["role"] == "assistant":
            for call in message.get("tool_calls") or []:
                pending.add(call["id"])
        elif message["role"] == "tool":
            pending.discard(message["tool_call_id"])
    assert pending == set()


def test_message_chars_counts_tool_call_arguments():
    messages = [
        {"role": "user", "content": "ab"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"function": {"name": "x", "arguments": "12345"}}],
        },
    ]
    assert main._message_chars(messages) == 7


# -- tool call fragments ---------------------------------------------------


def _fragment(index, identity=None, name=None, arguments=None):
    return SimpleNamespace(
        index=index,
        id=identity,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def test_fragments_reassemble_into_one_call():
    buckets: dict[int, dict[str, str]] = {}

    main._merge_tool_fragment(buckets, _fragment(0, identity="call_1", name="edit_"))
    main._merge_tool_fragment(buckets, _fragment(0, arguments='{"pa'))
    main._merge_tool_fragment(buckets, _fragment(0, name="file", arguments='th": "a"}'))

    assert buckets[0]["id"] == "call_1"
    assert buckets[0]["name"] == "edit_file"
    assert buckets[0]["arguments"] == '{"path": "a"}'


def test_fragments_are_keyed_by_index_not_arrival_order():
    buckets: dict[int, dict[str, str]] = {}

    main._merge_tool_fragment(buckets, _fragment(1, identity="call_b", name="b"))
    main._merge_tool_fragment(buckets, _fragment(0, identity="call_a", name="a"))
    main._merge_tool_fragment(buckets, _fragment(1, arguments="{}"))

    assert sorted(buckets) == [0, 1]
    assert buckets[0]["name"] == "a"
    assert buckets[1]["arguments"] == "{}"


def test_a_fragment_without_an_index_lands_in_slot_zero():
    buckets: dict[int, dict[str, str]] = {}
    main._merge_tool_fragment(buckets, _fragment(None, identity="call_1", name="x"))
    assert buckets[0]["name"] == "x"


def test_tool_call_model_dump_round_trips():
    call = main._ToolCall("call_1", main._Function("read_file", '{"path": "a"}'))

    assert call.model_dump() == {
        "id": "call_1",
        "type": "function",
        "function": {"name": "read_file", "arguments": '{"path": "a"}'},
    }
