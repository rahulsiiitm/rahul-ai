from types import SimpleNamespace as NS

import pytest

from models.schemas import Message
from services import ai


def _chunk(content=None, tool_calls=None):
    return NS(choices=[NS(delta=NS(content=content, tool_calls=tool_calls))])


def _call(index, call_id, name, arguments="{}", extra=None):
    return NS(index=index, id=call_id, function=NS(name=name, arguments=arguments), model_extra={"extra_content": extra} if extra else {})


async def _run(monkeypatch, rounds, tool_log=None):
    sent = []

    class FakeClient:
        def __init__(self, **_kwargs):
            self.chat = NS(completions=NS(create=self.create))

        async def create(self, **kwargs):
            sent.append(list(kwargs["messages"]))
            chunks = rounds[len(sent) - 1]

            async def stream():
                for chunk in chunks:
                    yield chunk

            return stream()

    async def fake_tool(name, _args, *, session_id=None):
        if tool_log is not None:
            tool_log.append(name)
        return "ok"

    monkeypatch.setattr(ai, "AsyncOpenAI", FakeClient)
    monkeypatch.setattr(ai, "execute_tool", fake_tool)
    stream = ai.groq_generator([Message(role="user", content="Hi")], None)
    return [chunk async for chunk in stream], sent


@pytest.mark.asyncio
async def test_empty_reply_lets_the_next_provider_answer(monkeypatch):
    chunks, _ = await _run(monkeypatch, [[_chunk()]])
    assert chunks == []


@pytest.mark.asyncio
async def test_empty_reply_after_a_tool_ran_is_not_retried_elsewhere(monkeypatch):
    chunks, _ = await _run(monkeypatch, [[_chunk(tool_calls=[_call(0, "a", "get_resume_link")])], [_chunk()]])
    assert len(chunks) == 1


@pytest.mark.asyncio
async def test_gemini_calls_sharing_an_index_stay_separate_and_keep_their_signature(monkeypatch):
    log = []
    calls = [_call(0, "a", "get_resume_link", extra={"google": {"thought_signature": "sig"}}), _call(0, "b", "get_contact_links")]
    chunks, sent = await _run(monkeypatch, [[_chunk(tool_calls=calls)], [_chunk("done")]], log)
    assert chunks == ["done"]
    assert log == ["get_resume_link", "get_contact_links"]
    returned = sent[1][2]["tool_calls"]
    assert [c["id"] for c in returned] == ["a", "b"]
    assert returned[0]["extra_content"] == {"google": {"thought_signature": "sig"}}


def test_long_chats_keep_the_newest_messages():
    messages = [Message(role="user", content=f"{i}" * 2500) for i in range(5)]
    kept = ai._recent_history(messages)
    assert [m["content"][0] for m in kept] == ["3", "4"]


def test_latest_message_is_always_kept():
    assert len(ai._recent_history([Message(role="user", content="a" * 4000)])) == 1


def test_no_paid_openrouter_model():
    assert ai.OPENROUTER_MODEL == "openrouter/free" or ai.OPENROUTER_MODEL.endswith(":free")
