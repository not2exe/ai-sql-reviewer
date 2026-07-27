from __future__ import annotations

import pytest

from ai_sql_reviewer.domain.models import (
    AgentFinding,
    FindingCategory,
    SchemaContext,
    Severity,
    SQLStatement,
)


@pytest.fixture
def statement() -> SQLStatement:
    return SQLStatement(
        file_path="queries/users.sql",
        raw_sql="SELECT id FROM users;",
        normalized_sql="SELECT\n  id\nFROM users",
        start_line=3,
        end_line=3,
        dialect="postgres",
        referenced_tables=["users"],
        referenced_columns=["id"],
    )


@pytest.fixture
def empty_context() -> SchemaContext:
    return SchemaContext(tables=[])


@pytest.fixture
def finding() -> AgentFinding:
    return AgentFinding(
        id="perf-1",
        category=FindingCategory.PERFORMANCE,
        severity=Severity.WARNING,
        confidence=0.9,
        title="Filter lacks a supporting index",
        description=(
            "Fact: status is filtered. Assumption: the table may grow. "
            "Recommendation: assess an index."
        ),
        evidence=["WHERE users.status = 'active'", "No index starts with status"],
        file="queries/users.sql",
        start_line=3,
        end_line=3,
        suggested_sql=None,
    )
