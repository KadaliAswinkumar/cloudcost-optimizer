"""Groq retires model ids; chat must fall back to models the key can still use."""

from types import SimpleNamespace

import pytest

from src.services.conversational_ai import ConversationalAI


class _FakeCompletions:
    def __init__(self, working_model: str):
        self.working_model = working_model
        self.calls: list[str] = []

    async def create(self, *, model, **_kwargs):
        self.calls.append(model)
        if model != self.working_model:
            raise RuntimeError(f"The model `{model}` does not exist or you do not have access to it.")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
        )


class _FakeModels:
    async def list(self):
        return SimpleNamespace(
            data=[
                SimpleNamespace(id="whisper-large-v3", active=True),
                SimpleNamespace(id="meta-llama/llama-guard-4-12b", active=True),
                SimpleNamespace(id="openai/gpt-oss-120b", active=True),
            ]
        )


@pytest.mark.asyncio
async def test_chat_falls_back_to_discovered_model(monkeypatch) -> None:
    monkeypatch.setattr(ConversationalAI, "_discovered_models", None)
    ai = ConversationalAI(db=None)
    completions = _FakeCompletions(working_model="openai/gpt-oss-120b")
    ai.client = SimpleNamespace(chat=SimpleNamespace(completions=completions), models=_FakeModels())

    async def no_context(_message):
        return None

    monkeypatch.setattr(ai, "_get_context_from_db", no_context)

    result = await ai.chat("hello")

    assert result["success"] is True
    assert result["model"] == "openai/gpt-oss-120b"
    assert "whisper-large-v3" not in completions.calls
    assert "meta-llama/llama-guard-4-12b" not in completions.calls
