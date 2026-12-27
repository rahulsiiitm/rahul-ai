import re
from datetime import datetime

from models.schemas import Message
from services.knowledge import (
    IST,
    education,
    experience_data,
    experience_is_finished,
    find_projects,
    project_page,
    projects_data,
    skills_kb,
)
from services.tools import CONTACT_EMAIL, RESUME_URL


def _latest_user_text(messages: list[Message]) -> str:
    for message in reversed(messages):
        if message.role != "user":
            continue
        if message.content:
            return message.content.strip().lower()
        if message.parts:
            return "".join(
                str(part.get("text", ""))
                for part in message.parts
                if isinstance(part, dict)
            ).strip().lower()
    return ""


def build_local_fallback(messages: list[Message]) -> str:
    """Return a useful, factual response when every hosted model is unavailable."""
    text = _latest_user_text(messages)
    normalized = re.sub(r"[^a-z0-9]+", " ", text).strip()
    tokens = set(normalized.split())

    identity_phrases = ("who are you", "who are u", "what are you", "what are u", "your name")
    if any(phrase in normalized for phrase in identity_phrases):
        return (
            "I'm Zero — the Chief's AI co-pilot, resident smart-mouth, and occasional "
            "voice of reason. I know the builds, the battle scars, and the technical stack. "
            "The bigger brain is rate-limited; apparently even machines need a coffee break."
        )

    if any(word in text for word in ("who is rahul", "who is the chief", "about rahul", "about the chief")):
        return (
            "The Chief is a B.Tech CSE student at IIIT Manipur, graduating in 2027, "
            "and a full-stack and AI engineer who likes putting serious ML behind interfaces "
            "that don't look like research software. SUTRA, VidChain, and Vyoma are a fair "
            "sample of the damage."
        )

    if tokens & {"resume", "cv"}:
        return f"The Chief's resume is right here: [open the resume]({RESUME_URL})."

    if tokens & {"contact", "email", "mail", "reach", "hire", "hiring", "linkedin", "message", "ping"}:
        return (
            f"You can reach the Chief at {CONTACT_EMAIL}, or on "
            "[LinkedIn](https://www.linkedin.com/in/rahulsharma2k4/) and [GitHub](https://github.com/rahulsiiitm)."
        )

    if tokens & {"cgpa", "gpa", "grade", "grades", "college", "degree", "education", "study", "studies", "studying", "university"}:
        return (
            f"The Chief is doing a {education.get('degree')} at {education.get('college')}, "
            f"batch of {education.get('batch')}. Current CGPA: {education.get('cgpa')}."
        )

    named = find_projects(text)
    if len(named) == 1:
        project = named[0]
        return (
            f"{project.get('title')} ({project.get('year')}): {project.get('tagline')}\n\n"
            f"Built with {', '.join(project.get('stack', []))}. "
            f"The full story is in the [case study]({project_page(project)})."
        )

    if tokens & {"experience", "intern", "internship", "internships", "job", "jobs", "work", "worked", "working", "career"}:
        if experience_data:
            now = datetime.now(IST)
            entries = [
                f"▸ {item.get('role')} @ {item.get('company')} ({item.get('period')}"
                f"{', finished' if experience_is_finished(str(item.get('period', '')), now) else ''})"
                for item in experience_data[:3]
            ]
            return "The Chief's recent experience:\n" + "\n".join(entries)

    if any(word in text for word in ("skill", "stack", "tech", "language", "framework", "tools")):
        return f"What the Chief works with:\n\n{skills_kb}"

    if any(word in text for word in ("project", "built", "build", "archive", "portfolio")):
        featured = projects_data[:3]
        if featured:
            lines = [
                f"▸ {project.get('title')} — {project.get('tagline')}"
                for project in featured
            ]
            return "A few of the Chief's builds:\n" + "\n".join(lines) + "\nSee the full set in the [archive](/archive)."

    if tokens.intersection({"hi", "hello", "hey"}):
        return "Hey. Zero here — the Chief's digital co-pilot. The upstream brain is sulking, but I still have the receipts."

    return (
        "My upstream brain is temporarily rate-limited. Tragic, I know. I can still pull the "
        "Chief's projects, experience, skills, resume, and contact details from local memory."
    )
