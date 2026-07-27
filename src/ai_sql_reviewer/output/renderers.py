from __future__ import annotations

from ai_sql_reviewer.domain.models import InvalidSQL, ReviewReport, ReviewResult


def invalid_sql_line(result: InvalidSQL) -> str:
    return f"INVALID SQL — {result.file_path}:{result.start_line}-{result.end_line}"


def render_json(report: ReviewReport) -> str:
    if len(report.results) == 1 and isinstance(report.results[0], InvalidSQL):
        return invalid_sql_line(report.results[0])
    return report.model_dump_json(indent=2)


def _finding_markdown(result: ReviewResult) -> list[str]:
    location = (
        f"{result.statement.file_path}:"
        f"{result.statement.start_line}-{result.statement.end_line}"
    )
    lines = [f"## {location}", ""]
    lines.extend([result.review.summary, ""])
    for finding in result.review.findings:
        lines.extend(
            [
                f"### {finding.severity.value.upper()}: {finding.title}",
                "",
                finding.description,
                "",
                f"Confidence: {finding.confidence:.2f}",
                "",
                "Evidence:",
                "",
            ]
        )
        lines.extend(f"- {evidence}" for evidence in finding.evidence)
        lines.append("")
    if result.review.suggested_patch:
        lines.extend(
            [
                "### Suggested diff",
                "",
                "```diff",
                result.review.suggested_patch.unified_diff.rstrip(),
                "```",
                "",
            ]
        )
    return lines


def render_markdown(report: ReviewReport) -> str:
    if len(report.results) == 1 and isinstance(report.results[0], InvalidSQL):
        return invalid_sql_line(report.results[0])
    lines = ["# SQL review", ""]
    for result in report.results:
        if isinstance(result, InvalidSQL):
            lines.extend([invalid_sql_line(result), ""])
        else:
            lines.extend(_finding_markdown(result))
    return "\n".join(lines).rstrip()


def render_console(report: ReviewReport) -> str:
    if len(report.results) == 1 and isinstance(report.results[0], InvalidSQL):
        return invalid_sql_line(report.results[0])
    lines: list[str] = []
    for result in report.results:
        if isinstance(result, InvalidSQL):
            lines.append(invalid_sql_line(result))
            continue
        lines.append(
            f"{result.statement.file_path}:{result.statement.start_line}-{result.statement.end_line}"
        )
        lines.append(result.review.summary)
        for finding in result.review.findings:
            lines.append(
                f"[{finding.severity.value.upper()}] {finding.title} "
                f"(confidence {finding.confidence:.2f})"
            )
            lines.append(f"  {finding.description}")
            for evidence in finding.evidence:
                lines.append(f"  Evidence: {evidence}")
        if result.review.suggested_patch:
            lines.extend(["Suggested diff:", result.review.suggested_patch.unified_diff.rstrip()])
    return "\n".join(lines)
