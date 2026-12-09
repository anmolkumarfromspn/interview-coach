"""Calls the language model through Groq's OpenAI-compatible API.

Settings come from backend/.env: LLM_API_KEY, LLM_BASE_URL and LLM_MODEL.
The key is only ever used here, on the server. It is never sent to the browser.
"""

import os
from pathlib import Path

import openai
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv(Path(__file__).resolve().parent / ".env")

TIMEOUT_SECONDS = 20


class LLMError(Exception):
    """The model service failed or sent an empty reply."""


class LLMBusyError(LLMError):
    """The model service is busy, rate-limited, slow or unreachable."""


class LLMConfigError(LLMError):
    """The settings in backend/.env are missing or the key was rejected."""


_client = None


def _setting(name):
    return os.getenv(name, "").strip()


def is_configured():
    return all(_setting(name) for name in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"))


def _get_client():
    global _client
    if _client is None:
        for name in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
            if not _setting(name):
                raise LLMConfigError(f"{name} is empty in backend/.env")
        _client = OpenAI(
            api_key=_setting("LLM_API_KEY"),
            base_url=_setting("LLM_BASE_URL"),
            timeout=TIMEOUT_SECONDS,
            max_retries=1,
        )
    return _client


def complete(messages):
    """Send chat messages to the model and return the text of its reply."""
    client = _get_client()
    try:
        response = client.chat.completions.create(
            model=_setting("LLM_MODEL"),
            messages=messages,
            temperature=0.6,
            max_tokens=800,
        )
    except openai.AuthenticationError as exc:
        raise LLMConfigError("the model service rejected LLM_API_KEY") from exc
    except (openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError) as exc:
        # APIConnectionError also covers timeouts.
        raise LLMBusyError(f"model service busy or unreachable: {type(exc).__name__}") from exc
    except openai.APIStatusError as exc:
        if exc.status_code in (429, 498, 503):
            raise LLMBusyError(f"model service busy: HTTP {exc.status_code}") from exc
        raise LLMError(f"model service returned HTTP {exc.status_code}") from exc
    except openai.APIError as exc:
        raise LLMError(f"model service error: {type(exc).__name__}") from exc

    content = response.choices[0].message.content if response.choices else None
    if not content or not content.strip():
        raise LLMError("model sent an empty reply")
    return content
