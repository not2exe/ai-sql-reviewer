from __future__ import annotations

import pytest

from ai_sql_reviewer.domain.models import (
    AgentReview,
    CriticReview,
    CriticVerdict,
    FinalFinding,
    FinalReview,
    FindingChallenge,
    SuggestedPatch,
)
from ai_sql_reviewer.llm.client import FakeModelClient
from ai_sql_reviewer.orchestration.final_reviewer import FinalReviewer, deduplicate_findings


def test_deduplicates_findings(finding: object) -> None:
    first = FinalFinding(**finding.model_dump())
    duplicate = first.model_copy(update={"id": "other"})
    assert deduplicate_findings([first, duplicate]) == [first]


@pytest.mark.asyncio
async def test_critic_verdict_and_confidence_control_final_aggregation(
    statement: object, empty_context: object, finding: object
) -> None:
    final_finding = FinalFinding(**finding.model_dump(), source_ids=[finding.id])
    proposed = FinalReview(
        summary="One issue was reviewed.",
        findings=[final_finding],
        suggested_patch=SuggestedPatch(
            original_sql=statement.raw_sql,
            suggested_sql="SELECT id FROM users ORDER BY id;",
            unified_diff="ignored",
        ),
    )
    reviewer = FinalReviewer(FakeModelClient([proposed]), minimum_confidence=0.65, max_findings=10)
    critic = CriticReview(
        challenges=[
            FindingChallenge(
                finding_id=finding.id,
                verdict=CriticVerdict.PARTIALLY_SUPPORTED,
                confidence=0.7,
                rationale="The risk is conditional.",
            )
        ]
    )
    result = await reviewer.review(
        statement, empty_context, [AgentReview(findings=[finding])], critic
    )
    assert result.findings[0].confidence == 0.7
    assert result.suggested_patch and "@@" in result.suggested_patch.unified_diff


@pytest.mark.asyncio
async def test_rejected_finding_is_removed(
    statement: object, empty_context: object, finding: object
) -> None:
    proposed = FinalReview(
        summary="No supported issues.",
        findings=[FinalFinding(**finding.model_dump(), source_ids=[finding.id])],
    )
    reviewer = FinalReviewer(FakeModelClient([proposed]), 0.65, 10)
    critic = CriticReview(
        challenges=[
            FindingChallenge(
                finding_id=finding.id,
                verdict=CriticVerdict.REJECTED,
                confidence=0.1,
                rationale="Unsupported.",
            )
        ]
    )
    result = await reviewer.review(
        statement, empty_context, [AgentReview(findings=[finding])], critic
    )
    assert result.findings == []
