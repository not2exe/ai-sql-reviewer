from __future__ import annotations

import json

from ai_sql_reviewer.agents.base import load_prompt
from ai_sql_reviewer.domain.models import (
    AgentReview,
    CriticReview,
    SchemaContext,
    SQLStatement,
)
from ai_sql_reviewer.llm.client import ModelClient, ModelRequest


class CriticAgent:
    def __init__(self, client: ModelClient) -> None:
        self._client = client

    async def review(
        self,
        statement: SQLStatement,
        schema: SchemaContext,
        reviews: list[AgentReview],
    ) -> CriticReview:
        payload = {
            "sql": statement.model_dump(mode="json"),
            "schema_context": schema.model_dump(mode="json"),
            "specialist_reviews": [review.model_dump(mode="json") for review in reviews],
        }
        return await self._client.generate(
            ModelRequest(
                system_prompt=load_prompt("critic.txt"),
                user_prompt=json.dumps(payload, ensure_ascii=False),
            ),
            CriticReview,
        )
