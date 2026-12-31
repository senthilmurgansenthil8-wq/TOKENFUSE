"""
Deterministic mock AI provider for local development and testing.

Design goals
------------
* No network calls, no API keys required.
* Fully deterministic: the same input always produces the same output.
  This makes tests stable and reproducible.
* Fast: synchronous, zero I/O.
* Realistic: returns a structure that matches what a real provider would return.

The provider picks a canned reply by hashing the last user message, so there
is variety in responses while still being deterministic.
"""

from __future__ import annotations

import hashlib
from typing import List

from app.models import Message, Role, TokenUsage

PROVIDER_NAME = "mock-provider"
MODEL_NAME = "mock-v1"
IS_MOCK = True


def is_available() -> bool:
    return True


def availability_reason() -> str:
    return "Mock provider ready (local development/testing only)."

# ---------------------------------------------------------------------------
# Canned responses
# ---------------------------------------------------------------------------
# Indexed deterministically by hash(last user message) % len(RESPONSES).

_RESPONSES: List[str] = [
    (
        "TOKENFUSE routes your request to the most cost-efficient model that "
        "meets your quality requirements, then returns a detailed token-usage "
        "breakdown so you can optimise spend over time."
    ),
    (
        "Token optimisation works by analysing the complexity of each prompt "
        "and selecting the smallest model capable of answering it accurately. "
        "Simpler prompts are routed to cheaper, faster models automatically."
    ),
    (
        "I am the TOKENFUSE mock provider. In production this response would "
        "come from a real language model selected by the routing engine. "
        "The token counts below are estimated using a whitespace tokeniser."
    ),
    (
        "Cost transparency is a core TOKENFUSE principle. Every response "
        "includes an estimated_usage field with prompt_tokens, "
        "completion_tokens, and total_tokens so you always know what you are spending."
    ),
    (
        "The TOKENFUSE gateway is a thin routing layer. It accepts a "
        "standard chat-completion request, selects the right backend model, "
        "and returns the response with added cost metadata."
    ),
]


# ---------------------------------------------------------------------------
# Simple token estimator
# ---------------------------------------------------------------------------


def _estimate_tokens(text: str) -> int:
    """
    Approximate token count using whitespace splitting.

    Rule of thumb: 1 token ≈ 0.75 words for English text.
    We use 1 token per word here for simplicity; label clearly as 'estimated'.
    """
    return max(1, len(text.split()))


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------


def generate(messages: List[Message], max_tokens: int = 256) -> tuple[Message, TokenUsage]:
    """
    Generate a deterministic response for the given conversation.

    Parameters
    ----------
    messages:
        The full conversation history. The last message must have role 'user'.
    max_tokens:
        Upper bound on the response length.  The mock provider does not
        actually truncate (all canned responses are short), but the value is
        reflected back so callers can verify it was respected.

    Returns
    -------
    (assistant_message, token_usage)
    """
    last_user_content = next(
        (m.content for m in reversed(messages) if m.role == Role.user),
        "",
    )

    # Deterministic index selection via SHA-256
    digest = hashlib.sha256(last_user_content.encode()).hexdigest()
    index = int(digest, 16) % len(_RESPONSES)
    reply_text = _RESPONSES[index]

    # Enforce max_tokens: truncate the reply to at most max_tokens words.
    # The whitespace estimator treats each word as one token, so we split,
    # limit, and rejoin to honour the caller's budget.
    words = reply_text.split()
    if len(words) > max_tokens:
        words = words[:max_tokens]
        reply_text = " ".join(words)

    # Estimate prompt tokens as the sum of all message word counts
    prompt_text = " ".join(m.content for m in messages)
    prompt_tokens = _estimate_tokens(prompt_text)
    completion_tokens = _estimate_tokens(reply_text)

    usage = TokenUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
    )

    assistant_message = Message(role=Role.assistant, content=reply_text)
    return assistant_message, usage
