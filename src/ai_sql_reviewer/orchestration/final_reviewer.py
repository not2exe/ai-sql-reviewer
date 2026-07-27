from __future__ import annotations

import difflib
import json

from ai_sql_reviewer.agents.base import load_prompt
from ai_sql_reviewer.domain.models import (
    AgentFinding,
    AgentReview,
    CriticReview,
    CriticVerdict,
    FinalFinding,
    FinalReview,
    SchemaContext,
    Severity,
    SQLStatement,
    SuggestedPatch,
)
from ai_sql_reviewer.llm.client import ModelClient, ModelRequest


def deduplicate_findings(findings: list[FinalFinding]) -> list[FinalFinding]:
    result: list[FinalFinding] = []
    seen_ids: set[str] = set()
    seen_signatures: set[tuple[str, str, int, int, str]] = set()
    for finding in findings:
        signature = (
            finding.category.value,
            finding.file,
            finding.start_line,
            finding.end_line,
            " ".join(finding.title.lower().split()),
        )
        if finding.id in seen_ids or signature in seen_signatures:
            continue
        seen_ids.add(finding.id)
        seen_signatures.add(signature)
        result.append(finding)
    return result


def build_patch(statement: SQLStatement, suggested_sql: str) -> SuggestedPatch:
    original = statement.raw_sql.rstrip() + "\n"
    suggested = suggested_sql.rstrip() + "\n"
    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            suggested.splitlines(keepends=True),
            fromfile=f"a/{statement.file_path}",
            tofile=f"b/{statement.file_path}",
        )
    )
    return SuggestedPatch(
        original_sql=statement.raw_sql,
        suggested_sql=suggested_sql,
        unified_diff=diff,
    )


class FinalReviewer:
    def __init__(
        self,
        client: ModelClient,
        minimum_confidence: float,
        max_findings: int,
    ) -> None:
        self._client = client
        self._minimum_confidence = minimum_confidence
        self._max_findings = max_findings

    async def review(
        self,
        statement: SQLStatement,
        schema: SchemaContext,
        reviews: list[AgentReview],
        critic: CriticReview,
    ) -> FinalReview:
        original_findings = [finding for review in reviews for finding in review.findings]
        payload = {
            "sql": statement.model_dump(mode="json"),
            "schema_context": schema.model_dump(mode="json"),
            "specialist_findings": [item.model_dump(mode="json") for item in original_findings],
            "critic_review": critic.model_dump(mode="json"),
            "minimum_confidence": self._minimum_confidence,
            "max_findings": self._max_findings,
        }
        proposed = await self._client.generate(
            ModelRequest(
                system_prompt=load_prompt("final.txt"),
                user_prompt=json.dumps(payload, ensure_ascii=False),
            ),
            FinalReview,
        )
        return self._enforce_policy(statement, proposed, original_findings, critic)

    def _enforce_policy(
        self,
        statement: SQLStatement,
        proposed: FinalReview,
        original_findings: list[AgentFinding],
        critic: CriticReview,
    ) -> FinalReview:
        challenges = {challenge.finding_id: challenge for challenge in critic.challenges}
        accepted: dict[str, float] = {}
        for finding in original_findings:
            challenge = challenges.get(finding.id)
            if challenge and challenge.verdict is not CriticVerdict.REJECTED:
                accepted[finding.id] = min(finding.confidence, challenge.confidence)
        for finding in critic.additional_findings:
            accepted[finding.id] = finding.confidence
        findings: list[FinalFinding] = []
        for finding in proposed.findings:
            source_ids = finding.source_ids or [finding.id]
            confidence_values = [
                accepted[source_id] for source_id in source_ids if source_id in accepted
            ]
            if not confidence_values:
                continue
            confidence = min(finding.confidence, max(confidence_values))
            if confidence < self._minimum_confidence:
                continue
            findings.append(finding.model_copy(update={"confidence": confidence}))
        severity_order = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}
        findings = deduplicate_findings(findings)
        findings.sort(key=lambda item: (severity_order[item.severity], -item.confidence, item.id))
        findings = findings[: self._max_findings]
        patch = None
        semantic_risk = any(
            challenge.semantic_risk
            for challenge in critic.challenges
            if challenge.finding_id in accepted
        )
        if (
            proposed.suggested_patch
            and proposed.suggested_patch.suggested_sql.strip()
            and not semantic_risk
        ):
            patch = build_patch(statement, proposed.suggested_patch.suggested_sql)
            if not patch.unified_diff:
                patch = None
        return FinalReview(summary=proposed.summary, findings=findings, suggested_patch=patch)
