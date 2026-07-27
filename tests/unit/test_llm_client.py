from __future__ import annotations

import json

import pytest

from ai_sql_reviewer.config import LLMConfig
from ai_sql_reviewer.domain.models import AgentReview
from ai_sql_reviewer.llm.client import LiteLLMModelClient, ModelClientError, ModelRequest


@pytest.mark.asyncio
async def test_retries_invalid_structured_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_API_KEY", "secret")
    responses = iter(["not json", json.dumps({"findings": []})])
    calls = 0

    async def completion(request: ModelRequest, response_model: type[object]) -> str:
        nonlocal calls
        calls += 1
        return next(responses)

    client = LiteLLMModelClient(
        LLMConfig(model="test/model", api_key_env="TEST_API_KEY", max_retries=1),
        completion=completion,  # type: ignore[arg-type]
    )
    assert await client.generate(ModelRequest("system", "input"), AgentReview) == AgentReview(
        findings=[]
    )
    assert calls == 2


@pytest.mark.asyncio
async def test_exhausted_retries_are_controlled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_API_KEY", "secret")

    async def completion(request: ModelRequest, response_model: type[object]) -> str:
        return "{}"

    client = LiteLLMModelClient(
        LLMConfig(model="test/model", api_key_env="TEST_API_KEY", max_retries=0),
        completion=completion,  # type: ignore[arg-type]
    )
    with pytest.raises(ModelClientError, match="valid AgentReview"):
        await client.generate(ModelRequest("system", "input"), AgentReview)
