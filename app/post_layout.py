"""One layout for every post a card goes out with: the headline, then each
fact on its own with a blank line between, then the tags. X shows the link
after the tags."""
from __future__ import annotations


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else text + "."


def post_layout(head: str, facts: list[str], tags: str) -> str:
    """'Head.\n\nFact.\n\nFact.\n\n#tags'."""
    return "\n\n".join([_sentence(head), *(_sentence(f) for f in facts if f.strip()), tags.strip()])
