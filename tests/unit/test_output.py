from ai_sql_reviewer.domain.models import (
    FinalFinding,
    FinalReview,
    InvalidSQL,
    ReviewReport,
    ReviewResult,
)
from ai_sql_reviewer.output.renderers import render_json, render_markdown


def test_invalid_sql_output_is_only_location() -> None:
    report = ReviewReport(results=[InvalidSQL(file_path="bad.sql", start_line=10, end_line=24)])
    expected = "INVALID SQL — bad.sql:10-24"
    assert render_markdown(report) == expected
    assert render_json(report) == expected


def test_markdown_contains_review_evidence(statement: object, finding: object) -> None:
    report = ReviewReport(
        results=[
            ReviewResult(
                statement=statement,
                review=FinalReview(
                    summary="Review summary.",
                    findings=[FinalFinding(**finding.model_dump(), source_ids=[finding.id])],
                ),
            )
        ]
    )
    rendered = render_markdown(report)
    assert "# SQL review" in rendered
    assert "Evidence:" in rendered
    assert "No index starts with status" in rendered
