from __future__ import annotations

import json
from importlib.resources import files

from ai_sql_reviewer.domain.models import AgentReview, SchemaContext, SQLStatement
from ai_sql_reviewer.llm.client import ModelClient, ModelRequest


def load_prompt(name: str) -> str:
    return files("ai_sql_reviewer.prompts").joinpath(name).read_text(encoding="utf-8")


def review_input(statement: SQLStatement, schema: SchemaContext) -> str:
    return json.dumps(
        {
            "sql": statement.model_dump(mode="json"),
            "schema_context": schema.model_dump(mode="json"),
        },
        ensure_ascii=False,
    )


class SpecialistAgent:
    prompt_name: str

    def __init__(self, client: ModelClient) -> None:
        self._client = client

    async def review(self, statement: SQLStatement, schema: SchemaContext) -> AgentReview:
        return await self._client.generate(
            ModelRequest(
                system_prompt=load_prompt(self.prompt_name),
                user_prompt=review_input(statement, schema),
            ),
            AgentReview,
        )
