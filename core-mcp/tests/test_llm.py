import asyncio
from types import SimpleNamespace

import pytest

from app.memory import llm


@pytest.fixture
def sent(monkeypatch):
    calls = []

    async def create_with_completion(**kwargs):
        calls.append(kwargs)
        return "parsed", SimpleNamespace(usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3))

    completions = SimpleNamespace(create_with_completion=create_with_completion)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    monkeypatch.setattr(llm, "_client", lambda api_key, base_url: client)
    monkeypatch.setenv("CONTINUUM_FACT_EXTRACTION_MODEL", "openai/small-model")
    monkeypatch.setenv("CONTINUUM_FACT_EXTRACTION_API_KEY", "key")
    monkeypatch.delenv("CONTINUUM_FACT_EXTRACTION_REASONING_EFFORT", raising=False)
    return calls


def test_rules_and_text_are_sent_as_separate_messages(sent):
    assert asyncio.run(llm.structured_with_usage("text", str, system="rules")) == ("parsed", 7, 3)
    assert sent[0]["model"] == "small-model"
    assert [message["role"] for message in sent[0]["messages"]] == ["system", "user"]
    assert sent[0]["reasoning_effort"] == "none"


def test_reasoning_effort_can_be_left_out(sent, monkeypatch):
    monkeypatch.setenv("CONTINUUM_FACT_EXTRACTION_REASONING_EFFORT", "")
    asyncio.run(llm.structured("text", str))
    assert "reasoning_effort" not in sent[0]
    assert [message["role"] for message in sent[0]["messages"]] == ["user"]
