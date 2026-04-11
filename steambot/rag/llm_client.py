"""
Thin wrapper around the shared team LLM endpoint.

Reads LLM_BASE_URL and LLM_MODEL from environment (.env).
Falls back to reasonable defaults so the module can be imported without .env.
"""
from __future__ import annotations

import os


class LLMClient:
    """
    OpenAI-compatible client for the team's shared qwen endpoint.

    Usage:
        client = LLMClient()
        response = client.chat("What is Steam's refund policy?")
    """

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        temperature: float = 0.1,
    ):
        from openai import OpenAI

        self.base_url = base_url or os.getenv(
            "LLM_BASE_URL", "https://rsm-8430-finalproject.bjlkeng.io"
        )
        self.model = model or os.getenv("LLM_MODEL", "qwen3-30b-a3b-fp8")
        self.default_temperature = temperature
        api_key = os.getenv("LLM_API_KEY", "not-needed")
        self._client = OpenAI(base_url=self.base_url, api_key=api_key)

    def chat(self, prompt: str, temperature: float | None = None) -> str:
        """
        Single-turn chat completion.

        Args:
            prompt:      Full prompt string (system + user combined).
            temperature: Override default temperature if needed.

        Returns:
            Model response text, stripped of leading/trailing whitespace.
        """
        response = self._client.chat.completions.create(
            model=self.model,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature if temperature is not None else self.default_temperature,
        )
        return response.choices[0].message.content.strip()

    def chat_messages(self, messages: list[dict], temperature: float | None = None) -> str:
        """
        Multi-message chat completion (for future conversation history injection).

        Args:
            messages: List of {"role": ..., "content": ...} dicts.

        Returns:
            Model response text.
        """
        response = self._client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature if temperature is not None else self.default_temperature,
        )
        return response.choices[0].message.content.strip()
