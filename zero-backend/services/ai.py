import asyncio
import json
import os
import re
from dataclasses import dataclass, replace
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional, Tuple, cast

from openai import AsyncOpenAI

from models.schemas import Message
from services.garage import get_garage_prompt, get_garage_small_talk_prompt
from services.knowledge import get_small_talk_prompt, get_system_prompt
from services.small_talk import is_small_talk, without_typos
from services.tools import execute_tool, tools_for

MAX_TOOL_ROUNDS = 4
MAX_REPLY_TOKENS = 1200
MAX_HISTORY_CHARS = 6_000
GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_BACKUP_MODEL = "openai/gpt-oss-120b"
GEMINI_MODEL = "gemini-flash-lite-latest"
OPENROUTER_MODEL = "openrouter/free"


def _message_text(message: Message) -> str:
    text = message.content or "".join(
        str(part.get("text", "")) for part in message.parts or [] if isinstance(part, dict)
    )
    return text[:4000] + "..." if len(text) > 4000 else text


def _recent_history(messages: List[Message]) -> List[Dict[str, Any]]:
    """Keep the newest messages that fit, so a long chat cannot outgrow a provider's token limit."""
    kept: List[Dict[str, Any]] = []
    used = 0
    for message in reversed(messages):
        text = _message_text(message)
        used += len(text)
        if kept and used > MAX_HISTORY_CHARS:
            break
        kept.append({"role": message.role, "content": text})
    return kept[::-1]


def _typed_by_visitor(email: str, history: List[Dict[str, Any]]) -> bool:
    """Models sometimes make up an address instead of asking for one."""
    email = email.strip().lower()
    return bool(email) and any(turn["role"] == "user" and email in turn["content"].lower() for turn in history)


class CutOffReplyError(Exception):
    """A model stopped partway through a reply."""


def _is_cut_off(reply: str, finish_reason: Optional[str]) -> bool:
    # Whole replies end with punctuation or an emoji. Ending on a word or a comma means more was coming.
    return finish_reason != "stop" or bool(re.search(r"[\w,;:(\-\u2013\u2014]$", reply.strip()))


async def _openai_compatible_generator(
    messages_data: List[Message],
    *,
    base_url: str,
    api_key_env: str,
    model: str,
    session_id: Optional[str],
    site: str = "portfolio",
) -> AsyncGenerator[str, None]:
    client = AsyncOpenAI(base_url=base_url, api_key=os.environ.get(api_key_env, ""), max_retries=0)
    history = _recent_history(messages_data)
    just_chatting = is_small_talk(history)
    if just_chatting:
        history = [{**turn, "content": without_typos(turn["content"])} if turn["role"] == "user" else turn for turn in history]
    if site == "garage":
        latest = str(history[-1]["content"]) if history else ""
        system_prompt = get_garage_small_talk_prompt(latest) if just_chatting else get_garage_prompt(latest)
    else:
        system_prompt = get_small_talk_prompt() if just_chatting else get_system_prompt()
    formatted_messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}, *history]
    # Small talk needs no lookups, and leaving the tools out keeps the request small.
    options: Dict[str, Any] = {} if just_chatting else {"tools": tools_for(site)}
    if site == "garage" and not just_chatting:
        options["temperature"] = 0.6  # facts first: at the usual 1 it adds details of its own

    yielded_any = False
    used_tools = False
    for _ in range(MAX_TOOL_ROUNDS):
        response = cast(
            Any,
            await client.chat.completions.create(
                model=model,
                messages=formatted_messages,
                stream=True,
                max_tokens=MAX_REPLY_TOKENS,
                **options,
            ),
        )
        tool_calls_accumulator: Dict[int, Dict[str, Any]] = {}
        held_reply = ""
        finish_reason: Optional[str] = None

        async for chunk in response:
            if not chunk.choices:
                continue
            finish_reason = chunk.choices[0].finish_reason or finish_reason
            delta = chunk.choices[0].delta
            if delta.tool_calls:
                for tc in delta.tool_calls:
                    slot = tc.index if tc.index is not None else 0
                    # Gemini can send several calls under the same index, each with its own id.
                    if tc.id and slot in tool_calls_accumulator and tool_calls_accumulator[slot]["id"] != tc.id:
                        slot = next(
                            (i for i, call in tool_calls_accumulator.items() if call["id"] == tc.id),
                            max(tool_calls_accumulator) + 1,
                        )
                    if slot not in tool_calls_accumulator:
                        tool_calls_accumulator[slot] = {
                            "id": tc.id or f"tool-call-{slot}",
                            "type": "function",
                            "function": {
                                "name": tc.function.name if tc.function and tc.function.name else "",
                                "arguments": "",
                            },
                        }
                    # Gemini rejects the follow-up request unless its signature is sent back unchanged.
                    extra_content = (tc.model_extra or {}).get("extra_content")
                    if extra_content:
                        tool_calls_accumulator[slot]["extra_content"] = extra_content
                    if tc.function and tc.function.arguments:
                        tool_calls_accumulator[slot]["function"]["arguments"] += tc.function.arguments
            elif delta.content and just_chatting:
                held_reply += delta.content
            elif delta.content:
                yielded_any = True
                await asyncio.sleep(0)
                yield delta.content

        # Small talk is a line or two, so it is sent only once it is whole. If it stopped early,
        # nothing has been shown yet and the next provider can still answer.
        if held_reply.strip():
            if _is_cut_off(held_reply, finish_reason):
                print(f"[{model}] Small talk reply was cut off (finish_reason={finish_reason})")
                raise CutOffReplyError
            yielded_any = True
            yield held_reply

        if not tool_calls_accumulator:
            # With nothing said and nothing done yet, end silently so the next provider gets a turn.
            if not yielded_any and used_tools:
                yield "I'm having a little trouble processing that. Can you rephrase?"
            break

        used_tools = True
        formatted_messages.append({
            "role": "assistant",
            "content": None,
            "tool_calls": [tool_calls_accumulator[idx] for idx in sorted(tool_calls_accumulator)],
        })

        for idx in sorted(tool_calls_accumulator.keys()):
            tc = tool_calls_accumulator[idx]
            func_name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"]["arguments"]) if tc["function"]["arguments"] else {}
            except json.JSONDecodeError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            if site == "garage" and func_name == "notify_chief_of_lead" and not _typed_by_visitor(str(args.get("email", "")), history):
                result = "NOT sent: the visitor has not given an email address. Ask for it, and say nothing was sent yet."
            else:
                result = await execute_tool(func_name, args, session_id=session_id)
            formatted_messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "name": func_name,
                "content": result,
            })
    else:
        yield "I stopped a repeated tool loop before it could waste more time. Try a narrower request."


ProviderFactory = Callable[..., AsyncGenerator[str, None]]


def _provider(base_url: str, api_key_env: str, model: str) -> ProviderFactory:
    def factory(messages: List[Message], session_id: Optional[str] = None, site: str = "portfolio") -> AsyncGenerator[str, None]:
        return _openai_compatible_generator(
            messages,
            base_url=base_url,
            api_key_env=api_key_env,
            model=model,
            session_id=session_id,
            site=site,
        )

    return factory


GROQ_URL = "https://api.groq.com/openai/v1"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
OPENROUTER_URL = "https://openrouter.ai/api/v1"

groq_generator = _provider(GROQ_URL, "GROQ_API_KEY", GROQ_MODEL)
groq_backup_generator = _provider(GROQ_URL, "GROQ_API_KEY", GROQ_BACKUP_MODEL)
gemini_generator = _provider(GEMINI_URL, "GOOGLE_GENERATIVE_AI_API_KEY", GEMINI_MODEL)
openrouter_generator = _provider(OPENROUTER_URL, "OPENROUTER_API_KEY", OPENROUTER_MODEL)



@dataclass(frozen=True)
class ProviderSpec:
    name: str
    model: str
    api_key_env: str
    factory: ProviderFactory
    first_token_timeout: float


# Tried in order. Groq limits each model separately, so its second model still answers when the
# first one is out of tokens. Providers without a key are skipped.
PROVIDER_SPECS = (
    ProviderSpec("Groq", GROQ_MODEL, "GROQ_API_KEY", groq_generator, 12.0),
    ProviderSpec("Groq backup", GROQ_BACKUP_MODEL, "GROQ_API_KEY", groq_backup_generator, 12.0),
    ProviderSpec("Gemini", GEMINI_MODEL, "GOOGLE_GENERATIVE_AI_API_KEY", gemini_generator, 18.0),
    ProviderSpec("OpenRouter", OPENROUTER_MODEL, "OPENROUTER_API_KEY", openrouter_generator, 12.0),
)
# Short, so a slow start still leaves the others time to answer.
SMALL_TALK_FIRST_TOKEN_TIMEOUT = 8.0


def providers_for(messages: List[Message], site: str = "portfolio") -> Tuple[ProviderSpec, ...]:
    """Gemini sounds most like a person in small talk, so it goes first there. Questions keep the usual order.
    In the garage it always goes first: its character there was written and tried out with Gemini."""
    if site != "garage" and not is_small_talk(_recent_history(messages)):
        return PROVIDER_SPECS
    chatty = [replace(p, first_token_timeout=SMALL_TALK_FIRST_TOKEN_TIMEOUT) for p in PROVIDER_SPECS if p.name == "Gemini"]
    return (*chatty, *(p for p in PROVIDER_SPECS if p.name != "Gemini"))
