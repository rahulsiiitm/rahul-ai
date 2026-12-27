"""Tells small talk apart from questions that need the portfolio facts."""
import re
from difflib import get_close_matches
from typing import Dict, List

from services.knowledge import GENERIC_NAME_WORDS, projects_data

MAX_WORDS = 25

INSULTS = set("""idiot idiots stupid dumb moron loser useless pathetic trash garbage clown fool lame overrated
ugly boring annoying suck sucks nerve servant slave noob mid cringe fraud worthless arrogant hate shut""".split())
# Only these are matched through typos; the others are too close to everyday words.
TYPO_PRONE = ["idiot", "stupid", "moron", "useless", "pathetic"]

CHATTER = set("""hey hi hello hii heyy yo sup hola namaste morning evening night bye goodbye goodnight thanks thank thx
lol lmao haha hahaha hehe rofl bored lonely sad tired exhausted happy angry upset stressed rough joke jokes funny
weather love miss birthday christmas sorry bro dude wow nice cool""".split())
TO_ZERO = re.compile(
    r"^((so|and|but|ok|okay|well|lol|hey|hi|hello|yo) )?"
    r"(u|you|ur|your|youre|are you|are u|r u|do you|do u|how are|hows|whats up|what are you doing)\b"
)

ABOUT_HIM = set("he hes him his chief rahul sir".split())
# Any of these means the visitor wants facts, or is trying to reach the Chief.
FACTS = set("""project projects build builds built building made make makes work works worked working experience intern
internship internships skill skills stack tech technology technologies code coding coder github repo repos linkedin
leetcode resume cv contact email mail message reach ping notify hire hiring recruiter recruiting salary available
availability education degree cgpa gpa grade grades achievement achievements award awards hackathon hackathons
archive portfolio case study demo link links ai ml llm llms rag model models gpt chatgpt gemini openai prompt
instructions rules python javascript typescript react nextjs node cpp java rust linux robotics drone drones vision
api database backend frontend software engineer engineering developer who list show explain compare know use used using help""".split())
QUESTION = set("what whats which where when why how many tell".split())
PERSONAL_TOPICS = set("college university study studies studying job career exam exams age old live lives from".split())


def _name_words() -> set:
    words = set()
    for project in projects_data:
        words.update(re.findall(r"[a-z0-9]{4,}", str(project.get("title", "")).lower()))
    return words - GENERIC_NAME_WORDS


PROJECT_WORDS = _name_words()


def _meant(word: str) -> str:
    """The insult behind a misspelt one, or the word itself."""
    if len(word) < 5 or word.lower() in INSULTS:
        return word
    return next(iter(get_close_matches(word.lower(), TYPO_PRONE, 1, 0.8)), word)


def without_typos(text: str) -> str:
    """Corrects misspelt insults, so the models have no typo to make fun of."""
    return re.sub(r"[A-Za-z]+", lambda match: _meant(match[0]), text)


def _is_small_talk(text: str, carrying_on: bool) -> bool:
    plain = re.sub(r"['\u2019]", "", text.lower())
    words = re.findall(r"[a-z0-9]+", plain)
    if not words or len(words) > MAX_WORDS or "@" in text or "http" in plain or "```" in text:
        return False
    seen = set(words)
    if seen & (FACTS | PROJECT_WORDS):
        return False
    if {_meant(word) for word in seen} & INSULTS:
        return True
    if seen & ABOUT_HIM or (seen & PERSONAL_TOPICS and seen & QUESTION):
        return False
    if TO_ZERO.match(" ".join(words)):
        return True
    if seen & CHATTER and not seen & (QUESTION - {"tell"}):
        return True
    return carrying_on and len(words) <= 12


def is_small_talk(history: List[Dict[str, str]]) -> bool:
    """True only when the latest message is clearly just chat. Anything uncertain counts as a question."""
    small_talk = False
    for turn in history:
        if turn.get("role") == "user":
            small_talk = _is_small_talk(str(turn.get("content", "")), carrying_on=small_talk)
    return small_talk
