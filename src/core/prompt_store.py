"""Prompts live in files; their content hash is the version, recorded on every LLM call."""

import hashlib
from functools import lru_cache
from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"


@lru_cache
def load_prompt(name: str) -> tuple[str, str]:
    """Return (text, version). version changes whenever the file changes."""
    text = (PROMPT_DIR / f"{name}.md").read_text()
    return text, hashlib.sha256(text.encode()).hexdigest()[:8]
