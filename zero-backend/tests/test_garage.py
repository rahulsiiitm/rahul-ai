import os
import re

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("CHAT_SESSION_SECRET", "test-session-secret-value-32-characters")

from core.config import ALLOWED_ORIGINS
from main import app
from models.schemas import Message
from services import ai
from services.garage import garage_data, get_garage_prompt, get_garage_small_talk_prompt
from services.tools import GARAGE_TOOLS, OPENAI_TOOLS, tools_for

client = TestClient(app)


def _ask(site=None):
    session = client.post("/api/chat/session").json()
    body = {"session_id": session["session_id"], "messages": [{"role": "user", "content": "what is Sutra?"}]}
    return client.post(
        "/api/chat",
        headers={"X-Session-Token": session["session_token"]},
        json={**body, "site": site} if site else body,
    )


def test_garage_prompt_has_the_garages_projects_and_only_real_links():
    prompt = get_garage_prompt()
    for project in garage_data["projects"]:
        assert project["details"] in prompt
    assert "not reliable yet" in prompt
    assert garage_data["contact"]["email"] in prompt
    assert set(re.findall(r"\]\((/[^)]*)\)", prompt)) == {"/resume.pdf"}
    for other_site in ("rahul.aishtrex.com", "Page: /projects/", "Jetson", "MAILSTROM", "get_project_deep_dive"):
        assert other_site not in prompt


def test_garage_small_talk_knows_no_facts():
    prompt = get_garage_small_talk_prompt("hey")
    assert not any(project["name"] in prompt for project in garage_data["projects"])


@pytest.mark.parametrize(("latest", "hinglish"), [
    ("bhai ye rahul kaun hai", True), ("sabse accha project?", True),
    ("why number 21", False), ("has he finished elden ring", False), ("y qué proyectos tiene?", False),
])
def test_the_last_message_decides_the_language(latest, hinglish):
    assert ("is in Hinglish" in get_garage_prompt(latest)) is hinglish


def test_garage_uses_only_the_tools_that_fit_it():
    assert {tool["function"]["name"] for tool in tools_for("garage")} == GARAGE_TOOLS
    assert tools_for("portfolio") is OPENAI_TOOLS


def test_an_email_the_visitor_never_typed_is_not_used():
    history = [{"role": "user", "content": "I'm Test@Example.com, say hi"}, {"role": "assistant", "content": "made@up.com"}]
    assert ai._typed_by_visitor("test@example.com", history)
    assert not ai._typed_by_visitor("made@up.com", history)
    assert not ai._typed_by_visitor("", history)


def test_garage_asks_gemini_first():
    question = [Message(role="user", content="what is Sutra?")]
    assert [p.name for p in ai.providers_for(question, "garage")] == ["Gemini", "Groq", "Groq backup", "OpenRouter"]
    assert ai.providers_for(question)[0].name == "Groq"


@pytest.mark.parametrize(("site", "seen"), [(None, "portfolio"), ("portfolio", "portfolio"), ("garage", "garage")])
def test_each_site_gets_its_own_facts(monkeypatch, site, seen):
    async def reply(_messages, _session_id=None, site="portfolio"):
        yield f"facts of {site}"

    monkeypatch.setenv("GROQ_API_KEY", "test")
    monkeypatch.setattr("api.chat.providers_for", lambda _m, _s: (ai.ProviderSpec("Groq", "m", "GROQ_API_KEY", reply, 5.0),))
    assert _ask(site).text == f"facts of {seen}"


def test_without_a_model_the_garage_answers_itself(monkeypatch):
    monkeypatch.setattr("api.chat.providers_for", lambda _m, _s: ())
    assert _ask("garage").status_code == 503
    assert _ask().status_code == 200


def test_unknown_sites_are_refused():
    assert _ask("elsewhere").status_code == 422
    assert "https://garage-portfolio-weld.vercel.app" in ALLOWED_ORIGINS
