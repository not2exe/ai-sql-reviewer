from __future__ import annotations

import asyncio
import logging
import os
from enum import StrEnum
from pathlib import Path
from typing import Annotated, cast

import typer

from ai_sql_reviewer.config import AppConfig, ConfigError, load_config
from ai_sql_reviewer.domain.models import InvalidSQL, ReviewReport, ReviewResult, SQLStatement
from ai_sql_reviewer.git.repository import GitCLIRepository, GitError
from ai_sql_reviewer.llm.client import LiteLLMModelClient, ModelClientError
from ai_sql_reviewer.orchestration.pipeline import ReviewPipeline
from ai_sql_reviewer.output.github import (
    GitHubPublisher,
    GitHubPublishError,
    build_inline_comments,
    load_review_output,
    render_github_failure,
    render_github_summary,
)
from ai_sql_reviewer.output.renderers import render_console, render_json, render_markdown
from ai_sql_reviewer.schema.context import select_schema_context
from ai_sql_reviewer.schema.provider import MigrationSchemaProvider, SchemaProviderError
from ai_sql_reviewer.sql.parser import SQLParser, StatementSource, statements_intersecting_ranges

app = typer.Typer(no_args_is_help=True, add_completion=False)


class OutputFormat(StrEnum):
    CONSOLE = "console"
    MARKDOWN = "markdown"
    JSON = "json"


def _configure_logging(debug: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    logging.getLogger("litellm").setLevel(logging.WARNING)


def _format_report(report: ReviewReport, output_format: OutputFormat) -> str:
    if output_format is OutputFormat.JSON:
        return render_json(report)
    if output_format is OutputFormat.MARKDOWN:
        return render_markdown(report)
    return render_console(report)


async def _review_parsed(
    parsed: list[SQLStatement | InvalidSQL],
    config: AppConfig,
) -> ReviewReport:
    valid = [statement for statement in parsed if isinstance(statement, SQLStatement)]
    if not valid:
        return ReviewReport(results=cast(list[ReviewResult | InvalidSQL], parsed))
    client = LiteLLMModelClient(config.llm)
    schema = await MigrationSchemaProvider(config.migrations).get_schema()
    pipeline = ReviewPipeline(
        client,
        config.review.agents,
        config.review.minimum_confidence,
        config.review.max_findings,
    )
    reviewed = []
    for statement in valid:
        context = select_schema_context(schema, statement)
        reviewed.append(await pipeline.review(statement, context))
    by_location = {
        (result.statement.file_path, result.statement.start_line, result.statement.end_line): result
        for result in reviewed
    }
    results = [
        by_location[(item.file_path, item.start_line, item.end_line)]
        if isinstance(item, SQLStatement)
        else item
        for item in parsed
    ]
    return ReviewReport(results=results)


def _read_config(config_path: Path) -> AppConfig:
    try:
        return load_config(config_path)
    except ConfigError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc


def _execute(
    parsed: list[SQLStatement | InvalidSQL],
    config: AppConfig,
    output_format: OutputFormat | None,
    debug: bool,
) -> None:
    _configure_logging(debug)
    try:
        selected_format = output_format or OutputFormat(config.output.format)
        report = asyncio.run(_review_parsed(parsed, config))
    except (ConfigError, GitError, ModelClientError, SchemaProviderError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(_format_report(report, selected_format))
    if any(isinstance(result, InvalidSQL) for result in report.results):
        raise typer.Exit(2)


@app.command("review-file")
def review_file(
    path: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    config: Annotated[Path, typer.Option("--config", "-c")] = Path(".ai-sql-reviewer.yml"),
    output_format: Annotated[OutputFormat | None, typer.Option("--format")] = None,
    debug: Annotated[bool, typer.Option("--debug")] = False,
) -> None:
    parser_config = _read_config(config)
    parsed = SQLParser(parser_config.dialect).parse_file(
        path.read_text(encoding="utf-8"), str(path)
    )
    _execute(parsed, parser_config, output_format, debug)


@app.command("review-sql")
def review_sql(
    sql: Annotated[str, typer.Argument()],
    config: Annotated[Path, typer.Option("--config", "-c")] = Path(".ai-sql-reviewer.yml"),
    output_format: Annotated[OutputFormat | None, typer.Option("--format")] = None,
    debug: Annotated[bool, typer.Option("--debug")] = False,
) -> None:
    parser_config = _read_config(config)
    parser = SQLParser(parser_config.dialect)
    source = StatementSource(sql=sql, start_line=1, end_line=sql.count("\n") + 1)
    parsed = [parser.parse_source(source, "<sql>")]
    _execute(parsed, parser_config, output_format, debug)


@app.command("review-diff")
def review_diff(
    base: Annotated[str, typer.Option("--base")] = "origin/main",
    head: Annotated[str, typer.Option("--head")] = "HEAD",
    config: Annotated[Path, typer.Option("--config", "-c")] = Path(".ai-sql-reviewer.yml"),
    output_format: Annotated[OutputFormat | None, typer.Option("--format")] = None,
    debug: Annotated[bool, typer.Option("--debug")] = False,
) -> None:
    parser_config = _read_config(config)

    async def collect() -> list[SQLStatement | InvalidSQL]:
        repository = GitCLIRepository()
        changed = await repository.changed_sql_files(base, head)
        parser = SQLParser(parser_config.dialect)
        results: list[SQLStatement | InvalidSQL] = []
        for file in changed:
            parsed = parser.parse_file(file.content, file.path)
            results.extend(statements_intersecting_ranges(parsed, file.changed_ranges))
        return results

    try:
        parsed = asyncio.run(collect())
    except GitError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    if not parsed:
        typer.echo("No changed SQL statements found")
        return
    _execute(parsed, parser_config, output_format, debug)


@app.command("publish-github")
def publish_github_review(
    report_path: Annotated[Path, typer.Argument(dir_okay=False)],
    base: Annotated[str, typer.Option("--base")],
    head: Annotated[str, typer.Option("--head")],
    repository: Annotated[str, typer.Option("--repository")],
    pull_request: Annotated[int, typer.Option("--pull-request", min=1)],
    run_url: Annotated[str | None, typer.Option("--run-url")] = None,
    token_env: Annotated[str, typer.Option("--token-env")] = "GITHUB_TOKEN",
    api_url: Annotated[str, typer.Option("--api-url")] = "https://api.github.com",
    max_comments: Annotated[int, typer.Option("--max-comments", min=1, max=100)] = 50,
) -> None:
    token = os.environ.get(token_env)
    if not token:
        typer.echo(f"Error: Required GitHub token variable {token_env!r} is not set", err=True)
        raise typer.Exit(1)
    publisher = GitHubPublisher(repository, pull_request, token, api_url)
    try:
        report = load_review_output(report_path)
    except (OSError, ValueError):
        try:
            publisher.publish(render_github_failure(run_url), [], head)
        except GitHubPublishError as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(1) from exc
        typer.echo("Published GitHub review failure summary")
        return
    try:
        changed_files = asyncio.run(GitCLIRepository().changed_sql_files(base, head))
        comments, skipped = build_inline_comments(report, changed_files, max_comments)
        summary = render_github_summary(report, len(comments), skipped, run_url)
        publisher.publish(summary, comments, head)
    except (GitError, GitHubPublishError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Published GitHub summary and {len(comments)} inline comment(s)")


if __name__ == "__main__":
    app()
