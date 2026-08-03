from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ai_sql_reviewer.domain.models import (
    AgentFinding,
    InvalidSQL,
    ReviewReport,
    ReviewResult,
    Severity,
    SuggestedPatch,
)
from ai_sql_reviewer.git.repository import ChangedSQLFile
from ai_sql_reviewer.output.renderers import invalid_sql_line
from ai_sql_reviewer.security.redaction import SecretRedactor

SUMMARY_MARKER = "<!-- ai-sql-reviewer:summary -->"
INLINE_MARKER = "<!-- ai-sql-reviewer:inline -->"
_LEGACY_SUMMARY_MARKER = "<!-- ai-sql-reviewer -->"
_INVALID_SQL = re.compile(r"^INVALID SQL — (.+):(\d+)-(\d+)$")


class GitHubPublishError(RuntimeError):
    """A GitHub review could not be published."""


@dataclass(frozen=True)
class InlineComment:
    path: str
    line: int
    body: str


def load_review_output(path: Path) -> ReviewReport:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError("Review output is empty")
    if text == "No changed SQL statements found":
        return ReviewReport(results=[])
    try:
        return ReviewReport.model_validate_json(text)
    except ValidationError as exc:
        match = _INVALID_SQL.fullmatch(text)
        if not match:
            raise ValueError("Review output does not match schema version 1.0") from exc
        return ReviewReport(
            results=[
                InvalidSQL(
                    file_path=match.group(1),
                    start_line=int(match.group(2)),
                    end_line=int(match.group(3)),
                )
            ]
        )


def _changed_line(
    ranges: list[tuple[int, int]], start_line: int, end_line: int
) -> int | None:
    for range_start, range_end in ranges:
        overlap_start = max(range_start, start_line)
        if overlap_start <= min(range_end, end_line):
            return overlap_start
    return None


def _inline_finding(
    finding: AgentFinding,
    patch: SuggestedPatch | None,
) -> str:
    alert = {
        Severity.ERROR: "CAUTION",
        Severity.WARNING: "WARNING",
        Severity.INFO: "NOTE",
    }[finding.severity]
    lines = [
        INLINE_MARKER,
        f"> [!{alert}]",
        f"> **{finding.severity.value.upper()} · {finding.category.value}**",
        f"> **{finding.title}**",
        ">",
        f"> {finding.description}",
        "",
        f"Confidence: **{finding.confidence:.0%}**",
        "",
        "<details>",
        "<summary>Evidence</summary>",
        "",
    ]
    lines.extend(f"- {evidence}" for evidence in finding.evidence)
    lines.extend(["", "</details>"])
    if finding.suggested_sql:
        lines.extend(
            [
                "",
                "<details>",
                "<summary>Suggested SQL</summary>",
                "",
                "```sql",
                finding.suggested_sql.rstrip(),
                "```",
                "",
                "This suggestion is not applied automatically.",
                "",
                "</details>",
            ]
        )
    if patch:
        lines.extend(
            [
                "",
                "<details>",
                "<summary>Suggested diff</summary>",
                "",
                "```diff",
                patch.unified_diff.rstrip(),
                "```",
                "",
                "This patch is not applied automatically.",
                "",
                "</details>",
            ]
        )
    return "\n".join(lines)


def build_inline_comments(
    report: ReviewReport,
    changed_files: list[ChangedSQLFile],
    max_comments: int,
) -> tuple[list[InlineComment], int]:
    ranges_by_path = {file.path: file.changed_ranges for file in changed_files}
    comments: list[InlineComment] = []
    skipped = 0
    for result in report.results:
        if isinstance(result, InvalidSQL):
            line = _changed_line(
                ranges_by_path.get(result.file_path, []), result.start_line, result.end_line
            )
            if line is None:
                skipped += 1
                continue
            comments.append(
                InlineComment(
                    path=result.file_path,
                    line=line,
                    body=f"{INLINE_MARKER}\n{invalid_sql_line(result)}",
                )
            )
            continue
        for index, finding in enumerate(result.review.findings):
            start_line = max(finding.start_line, result.statement.start_line)
            end_line = min(finding.end_line, result.statement.end_line)
            line = _changed_line(
                ranges_by_path.get(result.statement.file_path, []), start_line, end_line
            )
            if line is None:
                line = _changed_line(
                    ranges_by_path.get(result.statement.file_path, []),
                    result.statement.start_line,
                    result.statement.end_line,
                )
            if line is None:
                skipped += 1
                continue
            patch = result.review.suggested_patch if index == 0 else None
            comments.append(
                InlineComment(
                    path=result.statement.file_path,
                    line=line,
                    body=_inline_finding(finding, patch),
                )
            )
    if len(comments) > max_comments:
        skipped += len(comments) - max_comments
        comments = comments[:max_comments]
    return comments, skipped


def render_github_summary(
    report: ReviewReport,
    inline_count: int,
    skipped_count: int,
    run_url: str | None,
) -> str:
    reviewed = [result for result in report.results if isinstance(result, ReviewResult)]
    invalid = [result for result in report.results if isinstance(result, InvalidSQL)]
    findings = [finding for result in reviewed for finding in result.review.findings]
    severities = Counter(finding.severity for finding in findings)
    categories = Counter(finding.category.value for finding in findings)
    lines = [SUMMARY_MARKER, "## SQL review summary", ""]
    if invalid or severities[Severity.ERROR]:
        lines.extend(
            [
                "> [!CAUTION]",
                "> The review found SQL that requires attention before merge.",
                "",
            ]
        )
    elif severities[Severity.WARNING]:
        lines.extend(
            [
                "> [!WARNING]",
                "> The SQL is valid, with review findings worth addressing.",
                "",
            ]
        )
    else:
        lines.extend(["> [!NOTE]", "> No blocking SQL findings were reported.", ""])
    lines.extend(
        [
            "| Statements | Findings | Errors | Warnings | Info | Invalid SQL |",
            "| ---: | ---: | ---: | ---: | ---: | ---: |",
            (
                f"| {len(reviewed)} | {len(findings)} | {severities[Severity.ERROR]} | "
                f"{severities[Severity.WARNING]} | {severities[Severity.INFO]} | "
                f"{len(invalid)} |"
            ),
            "",
            "### Review direction",
            "",
        ]
    )
    if categories:
        for category in ("correctness", "performance", "architecture"):
            count = categories[category]
            if count:
                lines.append(f"- **{category.title()}**: {count} finding(s)")
    else:
        lines.append("- No findings above the configured confidence threshold.")
    lines.extend(
        [
            "",
            f"Detailed findings were published as **{inline_count} inline comment(s)**.",
        ]
    )
    if skipped_count:
        lines.append(
            f"{skipped_count} finding(s) could not be attached to a changed line or exceeded "
            "the inline comment limit."
        )
    lines.extend(["", "<details>", "<summary>Statement summaries</summary>", ""])
    for result in report.results:
        if isinstance(result, InvalidSQL):
            lines.extend([invalid_sql_line(result), ""])
            continue
        lines.extend(
            [
                (
                    f"**{result.statement.file_path}:"
                    f"{result.statement.start_line}-{result.statement.end_line}**"
                ),
                "",
                result.review.summary,
                "",
            ]
        )
    if not report.results:
        lines.extend(["No changed SQL statements were found.", ""])
    lines.append("</details>")
    if run_url:
        lines.extend(["", f"[Workflow run]({run_url})"])
    return "\n".join(lines)


def render_github_failure(run_url: str | None) -> str:
    lines = [
        SUMMARY_MARKER,
        "## SQL review summary",
        "",
        "> [!CAUTION]",
        "> SQL review failed before producing structured output.",
        "",
        "See the workflow log for the sanitized provider or infrastructure error.",
    ]
    if run_url:
        lines.extend(["", f"[Workflow run]({run_url})"])
    return "\n".join(lines)


class GitHubPublisher:
    def __init__(
        self,
        repository: str,
        pull_request: int,
        token: str,
        api_url: str = "https://api.github.com",
    ) -> None:
        self._repository = repository
        self._pull_request = pull_request
        self._token = token
        self._api_url = api_url.rstrip("/")
        self._redactor = SecretRedactor([token])

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            f"{self._api_url}{path}",
            data=data,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "Content-Type": "application/json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                content = response.read()
        except urllib.error.HTTPError as exc:
            detail = self._redactor.redact(exc.read().decode(errors="replace")).strip()
            raise GitHubPublishError(
                f"GitHub API {method} {path} failed with HTTP {exc.code}: {detail}"
            ) from exc
        except urllib.error.URLError as exc:
            detail = self._redactor.redact(str(exc.reason))
            raise GitHubPublishError(f"GitHub API request failed: {detail}") from exc
        return json.loads(content) if content else None

    def _list(self, path: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            separator = "&" if "?" in path else "?"
            result = self._request("GET", f"{path}{separator}per_page=100&page={page}")
            if not isinstance(result, list):
                raise GitHubPublishError("GitHub API returned a non-list response")
            items.extend(item for item in result if isinstance(item, dict))
            if len(result) < 100:
                return items
            page += 1

    def _remove_summary_comments(self) -> None:
        path = f"/repos/{self._repository}/issues/{self._pull_request}/comments"
        existing = [
            comment
            for comment in self._list(path)
            if comment.get("user", {}).get("login") == "github-actions[bot]"
            and str(comment.get("body", "")).startswith(
                (SUMMARY_MARKER, _LEGACY_SUMMARY_MARKER)
            )
        ]
        for comment in existing:
            self._request(
                "DELETE",
                f"/repos/{self._repository}/issues/comments/{comment['id']}",
            )

    def _remove_pending_reviews(self) -> None:
        path = f"/repos/{self._repository}/pulls/{self._pull_request}/reviews"
        pending = [
            review
            for review in self._list(path)
            if review.get("user", {}).get("login") == "github-actions[bot]"
            and review.get("state") == "PENDING"
            and str(review.get("body", "")).startswith(SUMMARY_MARKER)
        ]
        for review in pending:
            self._request("DELETE", f"{path}/{review['id']}")

    def _replace_inline(
        self,
        summary: str,
        comments: list[InlineComment],
        head: str,
    ) -> None:
        comments_path = f"/repos/{self._repository}/pulls/{self._pull_request}/comments"
        existing = [
            comment
            for comment in self._list(comments_path)
            if comment.get("user", {}).get("login") == "github-actions[bot]"
            and str(comment.get("body", "")).startswith(INLINE_MARKER)
        ]
        for existing_comment in existing:
            self._request(
                "DELETE",
                f"/repos/{self._repository}/pulls/comments/{existing_comment['id']}",
            )
        reviews_path = f"/repos/{self._repository}/pulls/{self._pull_request}/reviews"
        review_payload: dict[str, Any] = {
            "body": summary,
            "commit_id": head,
            "comments": [
                {
                    "body": comment.body,
                    "path": comment.path,
                    "line": comment.line,
                    "side": "RIGHT",
                }
                for comment in comments
            ],
        }
        if not comments:
            review_payload["event"] = "COMMENT"
            self._request("POST", reviews_path, review_payload)
            return
        review = self._request("POST", reviews_path, review_payload)
        if not isinstance(review, dict) or not isinstance(review.get("id"), int):
            raise GitHubPublishError("GitHub API returned an invalid pending review")
        review_id = review["id"]
        try:
            self._request(
                "POST",
                f"{reviews_path}/{review_id}/events",
                {"body": summary, "event": "COMMENT"},
            )
        except GitHubPublishError:
            try:
                self._request("DELETE", f"{reviews_path}/{review_id}")
            except GitHubPublishError:
                pass
            raise

    def publish(self, summary: str, comments: list[InlineComment], head: str) -> None:
        self._remove_summary_comments()
        self._remove_pending_reviews()
        self._replace_inline(summary, comments, head)
