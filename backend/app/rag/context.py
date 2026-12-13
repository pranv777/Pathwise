"""Keep retrieved context useful and bounded before it reaches the model."""

from collections.abc import Iterable

from app.config import settings


def pack_context(chunks: Iterable[str]) -> str:
    selected: list[str] = []
    seen: set[str] = set()
    remaining = settings.rag_context_max_chars
    for chunk in chunks:
        if not chunk or chunk in seen:
            continue
        seen.add(chunk)
        separator = 5 if selected else 0
        if remaining <= separator:
            break
        text = chunk[: remaining - separator]
        selected.append(text)
        remaining -= len(text) + separator
    return "\n---\n".join(selected)
