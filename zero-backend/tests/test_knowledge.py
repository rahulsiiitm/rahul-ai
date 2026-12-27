import re
from datetime import datetime

import pytest

from services import knowledge
from services.knowledge import (
    IST,
    experience_is_finished,
    find_projects,
    get_system_prompt,
    projects_data,
)


def test_prompt_links_only_to_real_project_pages():
    real = {f"/projects/{p['slug']}" for p in projects_data}
    linked = set(re.findall(r"/projects/[a-z0-9-]+", get_system_prompt()))
    assert linked == real


def test_prompt_has_the_facts_visitors_ask_for():
    prompt = get_system_prompt()
    assert str(knowledge.education["cgpa"]) in prompt
    for skill in ("Flutter", "Figma", "Docker", "Qdrant"):
        assert skill in knowledge.skills_kb
    assert knowledge.skills_kb in prompt
    assert "It has no filter and no search" in prompt


def test_prompt_sends_the_resume_through_its_tool():
    assert "There is no resume page: call `get_resume_link`" in get_system_prompt()


def test_prompt_never_shows_raw_python_lists():
    assert "['" not in get_system_prompt()


def test_clock_is_last_so_the_rest_can_be_cached():
    prompt = get_system_prompt()
    assert prompt.index("LIVE CONTEXT:") > prompt.index("SECURITY RULES:")


@pytest.mark.parametrize(
    ("period", "finished"),
    [
        ("JUN - JUL 2026", True),
        ("SEPT 2026 - PRESENT", False),
        ("2023 - PRESENT", False),
        ("NOV - DEC 2026", False),
        ("JAN 2027", False),
        ("sometime", False),
    ],
)
def test_experience_status_follows_the_calendar(period, finished):
    assert experience_is_finished(period, datetime(2026, 12, 27, tzinfo=IST)) is finished


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("How does SUTRA work?", "sutra"),
        ("vyoma", "autonomous-drone"),
        ("What is Drone Follower?", "drone-follower"),
        ("the walmart thing", "walmart-bot"),
        ("e-parchi", "eparchi"),
        ("eparchi", "eparchi"),
        ("Scout", "scout-engine"),
        ("AEGIS", "aegis"),
    ],
)
def test_projects_are_found_by_everyday_names(text, slug):
    assert [p["slug"] for p in find_projects(text)] == [slug]


@pytest.mark.parametrize("text", ["his projects", "what bot is this", "hello", "", "engine"])
def test_vague_text_matches_no_project(text):
    assert find_projects(text) == []
