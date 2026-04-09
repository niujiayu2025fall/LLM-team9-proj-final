from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re


@dataclass
class SystemPromptConfig:
    prompt_text: str
    prompt_version: str


_PROMPT_DIR = Path(__file__).parent
_PROMPT_FILE_PATTERN = re.compile(r"system_prompt_(v\d+)\.txt$")


def _discover_versions() -> list[str]:
    versions: list[str] = []
    for path in _PROMPT_DIR.glob("system_prompt_v*.txt"):
        match = _PROMPT_FILE_PATTERN.search(path.name)
        if match:
            versions.append(match.group(1))
    versions.sort(key=lambda v: int(v[1:]))
    return versions


def load_system_prompt(version: str = "latest") -> SystemPromptConfig:
    versions = _discover_versions()
    if not versions:
        raise FileNotFoundError("No system prompt templates found under guardrails/prompts/")

    if version == "latest":
        selected = versions[-1]
    else:
        selected = version
        if selected not in versions:
            raise ValueError(f"Unknown prompt version '{version}'. Available versions: {versions}")

    path = _PROMPT_DIR / f"system_prompt_{selected}.txt"
    prompt_text = path.read_text(encoding="utf-8")
    return SystemPromptConfig(prompt_text=prompt_text, prompt_version=selected)
