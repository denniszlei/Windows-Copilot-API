"""Flatten an OpenAI ``messages`` array into a single Copilot prompt.

Copilot's protocol has no role/system channel — it takes one prompt string per
turn — so we collapse the whole conversation into one piece of text.
"""

from typing import Any, List, Optional, Union

from .schemas import ChatMessage


def content_text(content: Optional[Union[str, List[Any]]]) -> str:
    """Extract plain text from a message's content (string or content-parts)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for part in content:
        if isinstance(part, dict):
            if part.get("type") == "text":
                parts.append(part.get("text", ""))
        else:
            parts.append(str(part))
    return "\n".join(p for p in parts if p)


def extract_images(messages: List[ChatMessage]) -> List[str]:
    """Image URLs (data: or https:) from OpenAI content parts, in order.

    Only embeddable URLs are extracted — local file paths are never read on
    behalf of an API caller. File-document parts are out of scope.
    """
    urls: List[str] = []
    for m in messages:
        if not isinstance(m.content, list):
            continue
        for part in m.content:
            if not isinstance(part, dict):
                continue
            url = None
            if part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url")
            elif part.get("type") == "input_image":
                url = part.get("image_url") or part.get("url")
            if isinstance(url, str) and url.lower().startswith(("data:", "http://", "https://")):
                urls.append(url)
    return urls


def continuation_prompt(messages: List[ChatMessage]) -> str:
    """Prompt for a stateful turn: only the latest user message (+ system).

    Used when the caller continues a server-side Copilot conversation via
    ``conversation_id`` — earlier turns already live in that thread, so
    resending the flattened transcript would duplicate them.
    """
    system = "\n\n".join(
        content_text(m.content) for m in messages if m.role == "system" and m.content
    )
    last_user = next(
        (m for m in reversed(messages) if m.role == "user"), None
    )
    body = content_text(last_user.content) if last_user else ""
    if system and body:
        return f"{system}\n\n{body}"
    return body or system


def messages_to_prompt(messages: List[ChatMessage]) -> str:
    """Flatten an OpenAI ``messages`` array into a single Copilot prompt."""
    system = "\n\n".join(
        content_text(m.content) for m in messages if m.role == "system" and m.content
    )
    convo = [m for m in messages if m.role != "system"]

    if len(convo) == 1 and convo[0].role == "user":
        body = content_text(convo[0].content)  # simple single-turn request
    else:
        lines = []
        for m in convo:
            label = "User" if m.role == "user" else "Assistant"
            lines.append(f"{label}: {content_text(m.content)}")
        lines.append("Assistant:")  # cue Copilot to continue
        body = "\n".join(lines)

    if system and body:
        return f"{system}\n\n{body}"
    return system or body
