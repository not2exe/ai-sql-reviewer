from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from ai_sql_reviewer.config import MigrationsConfig
from ai_sql_reviewer.domain.models import AgentReview, CriticReview, FinalReview, SQLStatement
from ai_sql_reviewer.llm.client import FakeModelClient
from ai_sql_reviewer.orchestration.pipeline import ReviewPipeline
from ai_sql_reviewer.schema.context import select_schema_context
from ai_sql_reviewer.schema.provider import MigrationSchemaProvider
from ai_sql_reviewer.sql.parser import SQLParser


def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(
        ["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
    ).returncode == 0


@pytest.mark.integration
@pytest.mark.skipif(not docker_available(), reason="Docker daemon is unavailable")
@pytest.mark.asyncio
async def test_migrations_schema_and_fake_review() -> None:
    root = Path(__file__).parents[2]
    provider = MigrationSchemaProvider(
        MigrationsConfig(command="python tests/fixtures/migrate.py", timeout_seconds=90), root
    )
    schema = await provider.get_schema()
    containers = await asyncio.to_thread(
        subprocess.run,
        ["docker", "ps", "-a", "--filter", "name=ai-sql-reviewer-", "--quiet"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert not containers.stdout.strip()
    tables = {table.name: table for table in schema.tables}
    assert set(tables) == {"orders", "users"}
    assert tables["orders"].foreign_keys[0].referenced_table == "users"
    assert any(index.predicate for index in tables["orders"].indexes)
    assert any(index.expressions for index in tables["users"].indexes)

    parsed = SQLParser().parse_file(
        "SELECT u.email, o.total FROM users u JOIN orders o ON o.user_id = u.id;",
        "query.sql",
    )
    assert len(parsed) == 1 and isinstance(parsed[0], SQLStatement)
    client = FakeModelClient(
        [
            AgentReview(findings=[]),
            AgentReview(findings=[]),
            AgentReview(findings=[]),
            CriticReview(challenges=[]),
            FinalReview(summary="No supported findings.", findings=[]),
        ]
    )
    pipeline = ReviewPipeline(client, ["performance", "architecture", "correctness"], 0.65, 10)
    result = await pipeline.review(parsed[0], select_schema_context(schema, parsed[0]))
    assert result.review.summary == "No supported findings."
    assert len(client.requests) == 5
