from types import SimpleNamespace

import pytest

from services import tools
from services.tools import (
    LEAD_NOT_DELIVERED,
    get_current_time,
    get_github_profile,
    get_latest_github_commits,
    get_project_deep_dive,
    notify_chief_of_lead,
)


class FakeResponse:
    status_code = 200

    @staticmethod
    def json():
        return {
            "login": "rahulsiiitm",
            "name": "Rahul",
            "public_repos": 10,
            "followers": 20,
            "bio": "Builder",
        }


def test_get_current_time():
    time_str = get_current_time()
    assert isinstance(time_str, str)
    assert len(time_str) > 0
    # Expected format: YYYY-MM-DD HH:MM:SS
    assert "-" in time_str
    assert ":" in time_str

def test_get_github_profile(monkeypatch):
    monkeypatch.setattr("services.tools.httpx.get", lambda *args, **kwargs: FakeResponse())
    res = get_github_profile("rahulsiiitm")
    assert "User: rahulsiiitm" in res


def test_get_github_profile_rejects_invalid_username():
    assert get_github_profile("../../admin") == "Invalid GitHub username."


def test_deep_dive_gives_the_real_page_and_code_link():
    result = get_project_deep_dive("Vyoma")
    assert "Page on this site: /projects/autonomous-drone" in result
    assert "Code: https://github.com/rahulsiiitm/vyoma" in result


def test_deep_dive_lists_real_projects_when_nothing_matches():
    result = get_project_deep_dive("time machine")
    assert "No project matches" in result
    assert "SUTRA" in result


def test_undelivered_lead_is_never_reported_as_sent(monkeypatch):
    monkeypatch.delenv("LEAD_WEBHOOK_URL", raising=False)
    assert notify_chief_of_lead("a@example.com", "Hi") == LEAD_NOT_DELIVERED


def test_lead_failure_does_not_expose_the_webhook(monkeypatch):
    def fail(url, **_kwargs):
        raise RuntimeError(f"cannot reach {url}")

    monkeypatch.setenv("LEAD_WEBHOOK_URL", "https://example.com/secret-hook")
    monkeypatch.setattr("services.tools.httpx.post", fail)
    assert "secret-hook" not in notify_chief_of_lead("a@example.com", "Hi")


@pytest.mark.asyncio
async def test_same_lead_is_sent_once(monkeypatch):
    sent = []

    async def no_log(*_args):
        return None

    monkeypatch.setitem(tools.TOOL_FUNCTIONS, "notify_chief_of_lead", lambda email, message: sent.append(email) or "sent")
    monkeypatch.setattr(tools, "log_lead", no_log)
    monkeypatch.setattr(tools, "_recent_leads", {})
    lead = {"email": "a@example.com", "message": "Hi"}
    await tools.execute_tool("notify_chief_of_lead", lead, session_id="s1")
    second = await tools.execute_tool("notify_chief_of_lead", {**lead, "message": "Hi again"}, session_id="s1")
    await tools.execute_tool("notify_chief_of_lead", lead, session_id="s2")
    assert "already forwarded" in second
    assert len(sent) == 2


def test_commit_titles_come_from_each_repository(monkeypatch):
    def fake_get(url, **_kwargs):
        if url.endswith("/events/public"):
            body = [{"type": "PushEvent", "repo": {"name": "me/app"}, "created_at": "2026-12-20T07:00:00Z"}] * 2
            body.append({"type": "PushEvent", "repo": {"name": "employer/app"}, "created_at": "2026-12-21T07:00:00Z"})
        else:
            body = [{"commit": {"message": m}} for m in ("Merge pull request #1", "Fix login\n\nlong text", "Add tests")]
        return SimpleNamespace(status_code=200, json=lambda: body)

    monkeypatch.setattr("services.tools.httpx.get", fake_get)
    assert get_latest_github_commits("me") == "- me/app (last push 2026-12-20): Fix login; Add tests"
