import os

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("CHAT_SESSION_SECRET", "test-session-secret-value-32-characters")

from core.config import PROVIDER_SELECTION_TIMEOUT_SECONDS
from main import app
from models.schemas import Message
from services import ai

client = TestClient(app)
USUAL = ["Groq", "Groq backup", "Gemini", "OpenRouter"]


def _order(*texts):
    return [p.name for p in ai.providers_for([Message(role="user", content=text) for text in texts])]


def test_gemini_goes_first_in_small_talk_and_everyone_else_still_follows():
    assert _order("is he an idiot") == ["Gemini", "Groq", "Groq backup", "OpenRouter"]


@pytest.mark.parametrize("texts", [("what has he built?",), ("hey", "can i get his resume"), ()])
def test_questions_keep_the_usual_order(texts):
    assert _order(*texts) == USUAL


def test_a_slow_gemini_leaves_time_for_the_next_model():
    first, second = ai.providers_for([Message(role="user", content="hey")])[:2]
    assert first.first_token_timeout + second.first_token_timeout <= PROVIDER_SELECTION_TIMEOUT_SECONDS


@pytest.mark.parametrize(("text", "gemini_works", "tried"), [
    ("hey", True, ["Gemini"]),
    ("hey", False, ["Gemini", "Groq"]),
    ("what has he built?", True, ["Groq"]),
])
def test_chat_endpoint_follows_that_order(monkeypatch, text, gemini_works, tried):
    asked = []

    def factory(name):
        async def reply(_messages, _session_id=None):
            asked.append(name)
            if name == "Gemini" and not gemini_works:
                raise RuntimeError("out of quota")
            yield f"from {name}"

        return reply

    async def not_limited(_ip):
        return False

    monkeypatch.setattr("api.chat.is_rate_limited", not_limited)
    monkeypatch.setattr(ai, "PROVIDER_SPECS", tuple(ai.ProviderSpec(n, "test", "TEST_PROVIDER_KEY", factory(n), 5.0) for n in USUAL))
    monkeypatch.setenv("TEST_PROVIDER_KEY", "x")
    session = client.post("/api/chat/session").json()
    response = client.post(
        "/api/chat",
        headers={"X-Session-Token": session["session_token"]},
        json={"session_id": session["session_id"], "messages": [{"role": "user", "content": text}]},
    )
    assert response.text == f"from {tried[-1]}"
    assert asked == tried
