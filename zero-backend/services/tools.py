import asyncio
import inspect
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

import httpx

from services.knowledge import IST, find_projects, project_links, project_page, projects_data
from services.telemetry import log_lead

MAX_TOOL_ARGUMENT_CHARS = 1_000
LEAD_REPEAT_SECONDS = 10 * 60
RESUME_URL = "https://drive.google.com/file/d/1EVLoZt8DwPJMZY5fADXn7Cj239774sc9/view"
CONTACT_EMAIL = "rahulsharma.hps@gmail.com"
LEAD_NOT_DELIVERED = "The message was NOT delivered. Tell the visitor that plainly and give them the Chief's contact links instead."

_recent_leads: Dict[tuple[str, str], float] = {}


def _github_headers() -> Dict[str, str]:
    token = os.environ.get("GITHUB_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}


def get_current_time() -> str:
    """Returns the current date and time in India."""
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S (IST)")

def get_github_profile(username: str) -> str:
    """Fetches public information about a GitHub user, including public repos and followers.
    
    Args:
        username: The GitHub username to look up.
    """
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", username):
        return "Invalid GitHub username."
    try:
        r = httpx.get(f"https://api.github.com/users/{username}", headers=_github_headers(), timeout=10.0)
        if r.status_code == 200:
            data = r.json()
            return (f"User: {data.get('login')} | Name: {data.get('name')} | "
                    f"Public Repos: {data.get('public_repos')} | "
                    f"Followers: {data.get('followers')} | "
                    f"Bio: {data.get('bio')}")
        return f"Could not fetch profile, status code: {r.status_code}"
    except Exception as e:
        return f"Error fetching github profile: {type(e).__name__}"

def get_latest_github_commits(username: str) -> str:
    """Fetches the latest public commits/events from a GitHub user to see what they are working on right now.
    
    Args:
        username: The GitHub username to look up.
    """
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", username):
        return "Invalid GitHub username."
    try:
        headers = _github_headers()
        r = httpx.get(f"https://api.github.com/users/{username}/events/public", headers=headers, timeout=4.0)
        if r.status_code != 200:
            return f"Could not fetch events, status code: {r.status_code}"
        pushes = [e for e in r.json() if e.get("type") == "PushEvent"]
        latest: Dict[str, str] = {}
        for event in pushes:
            repo_name = str(event.get("repo", {}).get("name", ""))
            # Only the user's own repositories: an employer's commits are not for ZERO to read out.
            if repo_name.lower().startswith(f"{username.lower()}/"):
                latest.setdefault(repo_name, str(event.get("created_at", ""))[:10])
        if not latest:
            return f"No recent public code pushes found for {username}."

        # GitHub's event feed no longer carries commit messages, so read them from each repository.
        def describe(item: tuple[str, str]) -> str:
            repo, day = item
            commits = httpx.get(
                f"https://api.github.com/repos/{repo}/commits",
                params={"author": username, "per_page": 6},
                headers=headers,
                timeout=3.0,
            )
            titles = [
                str(c.get("commit", {}).get("message", "")).split("\n")[0][:120]
                for c in (commits.json() if commits.status_code == 200 else [])
            ]
            titles = [t for t in titles if t and not t.startswith("Merge ")][:2]
            return f"- {repo} (last push {day}): {'; '.join(titles) or 'no commit titles available'}"

        with ThreadPoolExecutor(max_workers=3) as pool:
            return "\n".join(pool.map(describe, list(latest.items())[:3]))
    except Exception as e:
        return f"Error fetching github events: {type(e).__name__}"


def notify_chief_of_lead(email: str, message: str) -> str:
    """Pings Rahul directly on Discord with the user's email and message. Use this anytime the user asks you to ping, contact, or notify Rahul.
    
    Args:
        email: The email address of the visitor.
        message: The context or message from the visitor about why they are reaching out.
    """
    webhook_url = os.environ.get("LEAD_WEBHOOK_URL")
    email = email.strip()
    message = message.strip()[:MAX_TOOL_ARGUMENT_CHARS]
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
        return "The visitor email address is invalid."
    if not message:
        return "A short message is required before notifying the Chief."
    
    if not webhook_url:
        return LEAD_NOT_DELIVERED
        
    try:
        # Assuming standard Discord/Slack webhook format
        payload = {
            "content": f"🚨 **New Lead from Zero Bot!**\n**Email:** {email}\n**Message:** {message}"
        }
        r = httpx.post(webhook_url, json=payload, timeout=10.0)
        if r.status_code in [200, 204]:
            return "Lead successfully forwarded to the Chief."
        print(f"[LEAD] Webhook refused the message: {r.status_code}")
    except Exception as e:
        print(f"[LEAD] Webhook failed: {type(e).__name__}")
    return LEAD_NOT_DELIVERED


def get_project_deep_dive(project_name: str) -> str:
    """Fetches deep technical details (context, solution, code snippet, stats) for a specific project.
    Use this when the visitor wants to know more about how a project was built, its architecture, or its code.
    
    Args:
        project_name: The name or slug of the project (e.g. 'sutra', 'vidchain', 'vyoma', 'drone follower').
    """
    matches = find_projects(project_name)
    if not matches:
        names = ", ".join(str(p.get("title")) for p in projects_data)
        return f"No project matches '{project_name}'. The Chief's projects are: {names}."
    if len(matches) > 1:
        names = ", ".join(str(p.get("title")) for p in matches)
        return f"'{project_name}' could mean: {names}. Call this again with one of those names."

    p = matches[0]
    lines = [f"Project: {p.get('title')} ({p.get('year')})", f"Page on this site: {project_page(p)}"]
    if p.get("context"):
        lines.append(f"Context/Problem: {p['context']}")
    if p.get("solution"):
        lines.append(f"Solution/Architecture: {p['solution']}")
    if p.get("stack"):
        lines.append(f"Stack: {', '.join(p['stack'])}")
    if p.get("stats"):
        lines.append("Stats: " + ", ".join(f"{x.get('label')}: {x.get('value')}" for x in p["stats"]))
    lines.extend(f"{label}: {url}" for label, url in project_links(p).items())
    if p.get("codeSnippet"):
        lines.append(f"Code Snippet (ensure you format this using triple backticks in your response):\n```\n{p['codeSnippet']}\n```")
    return "\n".join(lines)


def get_resume_link() -> str:
    """Returns the link to the Chief's resume. Use this when a recruiter or visitor asks for his resume/CV."""
    return f"Here is the link to the Chief's resume: {RESUME_URL}"

def search_web(query: str) -> str:
    """Searches the web for up-to-date information. Use this ONLY for specific technical queries that require recent knowledge.
    
    Args:
        query: The search query.
    """
    query = query.strip()[:300]
    if not query:
        return "A search query is required."
    try:
        from duckduckgo_search import DDGS
        results = DDGS().text(query, max_results=3)
        if not results:
            return "No results found."
        formatted = []
        for r in results:
            formatted.append(f"- {r.get('title')}: {r.get('body')} ({r.get('href')})")
        return "\n".join(formatted)
    except Exception as e:
        return f"Error searching the web: {type(e).__name__}"

def get_contact_links() -> str:
    """Returns the Chief's contact links (Email, LinkedIn, GitHub). Use this when visitors ask how to reach out."""
    return (
        "You can reach the Chief at (write the email address out as plain text, not as a link):\n"
        f"- Email: {CONTACT_EMAIL}\n"
        "- LinkedIn: https://www.linkedin.com/in/rahulsharma2k4/\n"
        "- GitHub: https://github.com/rahulsiiitm"
    )

# A dictionary to look up functions by name
TOOL_FUNCTIONS: Dict[str, Callable[..., Any]] = {
    "get_current_time": get_current_time,
    "get_github_profile": get_github_profile,
    "get_latest_github_commits": get_latest_github_commits,
    "notify_chief_of_lead": notify_chief_of_lead,
    "get_project_deep_dive": get_project_deep_dive,
    "get_resume_link": get_resume_link,
    "search_web": search_web,
    "get_contact_links": get_contact_links,
}


async def execute_tool(
    name: str,
    arguments: Dict[str, Any],
    *,
    session_id: Optional[str] = None,
) -> str:
    function = TOOL_FUNCTIONS.get(name)
    if function is None:
        return f"Function {name} not found."

    for value in arguments.values():
        if isinstance(value, str) and len(value) > MAX_TOOL_ARGUMENT_CHARS:
            return f"Tool argument exceeds the {MAX_TOOL_ARGUMENT_CHARS}-character limit."

    # If one AI service drops out after sending a lead, the next one may try to send it again.
    lead_key = (session_id or "", str(arguments.get("email", "")).strip().lower())
    if name == "notify_chief_of_lead":
        now = time.monotonic()
        for key in [k for k, sent in _recent_leads.items() if now - sent > LEAD_REPEAT_SECONDS]:
            del _recent_leads[key]
        if lead_key in _recent_leads:
            return "Lead already forwarded to the Chief a moment ago. Do not send it again."

    try:
        result = await asyncio.to_thread(function, **arguments)
        if inspect.isawaitable(result):
            result = await result
    except Exception as exc:
        return f"Tool failed: {type(exc).__name__}"

    if name == "notify_chief_of_lead":
        if result != LEAD_NOT_DELIVERED:
            _recent_leads[lead_key] = time.monotonic()
        email = str(arguments.get("email", ""))[:254]
        message = str(arguments.get("message", ""))[:MAX_TOOL_ARGUMENT_CHARS]
        if re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) and message.strip():
            await log_lead(session_id, email, message)
    return str(result)

# The schemas for OpenAI / xAI. tools_for() below picks the ones a site can use.
OPENAI_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "Returns the current date and time.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_github_profile",
            "description": "Fetches public information about a GitHub user.",
            "parameters": {
                "type": "object",
                "properties": {
                    "username": {
                        "type": "string",
                        "description": "The GitHub username to look up."
                    }
                },
                "required": ["username"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_latest_github_commits",
            "description": "Fetches the latest public commits/events from a GitHub user to see what they are working on right now.",
            "parameters": {
                "type": "object",
                "properties": {
                    "username": {
                        "type": "string",
                        "description": "The GitHub username to look up."
                    }
                },
                "required": ["username"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "notify_chief_of_lead",
            "description": "Pings Rahul directly on Discord with the user's email and message. Use this anytime the user asks you to ping, contact, or notify Rahul.",
            "parameters": {
                "type": "object",
                "properties": {
                    "email": {
                        "type": "string",
                        "description": "The email address of the visitor."
                    },
                    "message": {
                        "type": "string",
                        "description": "The context or message from the visitor about why they are reaching out."
                    }
                },
                "required": ["email", "message"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_project_deep_dive",
            "description": "Fetches deep technical details (context, solution, code snippet, stats) for a specific project. Use this when the visitor wants to know more about how a project was built, its architecture, or its code.",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_name": {
                        "type": "string",
                        "description": "The name or slug of the project (e.g. 'sutra', 'vidchain', 'vyoma', 'drone follower')."
                    }
                },
                "required": ["project_name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_resume_link",
            "description": "Returns the link to the Chief's resume. Use this when a recruiter or visitor asks for his resume/CV.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Searches the web for up-to-date information. Use this ONLY for specific technical queries that require recent knowledge.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The search query."
                    }
                },
                "required": ["query"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_contact_links",
            "description": "Returns the Chief's contact links (Email, LinkedIn, GitHub). Use this when visitors ask how to reach out.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    }
]


# In the garage everything Zero may say is already in the prompt. Searching the web made it add
# things to his achievements that the site does not say.
GARAGE_TOOLS = {"notify_chief_of_lead", "get_latest_github_commits"}


def tools_for(site: str) -> List[Dict[str, Any]]:
    if site != "garage":
        return OPENAI_TOOLS
    return [tool for tool in OPENAI_TOOLS if tool["function"]["name"] in GARAGE_TOOLS]
