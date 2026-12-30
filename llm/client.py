import os
from functools import cache

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

DEFAULT_MODEL = os.getenv('LLM_MODEL') or 'gpt-5.4-mini'
MAX_WEB_SEARCHES = 4  # per response; without a limit some models search over and over


@cache
def get_client() -> OpenAI:
    return OpenAI(timeout=90, max_retries=3)  # reads OPENAI_API_KEY


def call_llm(instructions: str, messages: list, tools: list[dict], model: str, tool_choice: str | dict):
    # This is the Responses API, because web search isn't available in Chat Completions.
    return get_client().responses.create(
        model=model, instructions=instructions, input=messages, tools=tools, tool_choice=tool_choice,
        max_tool_calls=MAX_WEB_SEARCHES,
    )
