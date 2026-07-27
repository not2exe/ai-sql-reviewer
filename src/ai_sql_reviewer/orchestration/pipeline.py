from __future__ import annotations

import asyncio
import logging

from ai_sql_reviewer.agents.base import SpecialistAgent
from ai_sql_reviewer.agents.specialists import (
    ArchitectureAgent,
    CorrectnessAgent,
    PerformanceAgent,
)
from ai_sql_reviewer.domain.models import ReviewResult, SchemaContext, SQLStatement
from ai_sql_reviewer.llm.client import ModelClient
from ai_sql_reviewer.orchestration.critic import CriticAgent
from ai_sql_reviewer.orchestration.final_reviewer import FinalReviewer

logger = logging.getLogger(__name__)


class ReviewPipeline:
    def __init__(
        self,
        client: ModelClient,
        agents: list[str],
        minimum_confidence: float,
        max_findings: int,
    ) -> None:
        available: dict[str, type[SpecialistAgent]] = {
            "performance": PerformanceAgent,
            "architecture": ArchitectureAgent,
            "correctness": CorrectnessAgent,
        }
        unknown = sorted(set(agents) - available.keys())
        if unknown:
            raise ValueError(f"Unknown review agents: {', '.join(unknown)}")
        self._agents = [available[name](client) for name in agents]
        self._critic = CriticAgent(client)
        self._final = FinalReviewer(client, minimum_confidence, max_findings)

    async def review(self, statement: SQLStatement, schema: SchemaContext) -> ReviewResult:
        logger.debug(
            "Starting %d specialist reviews for %s:%d-%d",
            len(self._agents),
            statement.file_path,
            statement.start_line,
            statement.end_line,
        )
        specialist_reviews = list(
            await asyncio.gather(*(agent.review(statement, schema) for agent in self._agents))
        )
        logger.debug(
            "Specialist stage returned %d findings; starting critic",
            sum(len(review.findings) for review in specialist_reviews),
        )
        critic_review = await self._critic.review(statement, schema, specialist_reviews)
        logger.debug("Critic stage complete; starting final reviewer")
        final_review = await self._final.review(
            statement, schema, specialist_reviews, critic_review
        )
        logger.debug("Final reviewer returned %d findings", len(final_review.findings))
        return ReviewResult(statement=statement, review=final_review)
