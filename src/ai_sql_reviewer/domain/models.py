from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Confidence = Annotated[float, Field(ge=0, le=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FindingCategory(StrEnum):
    PERFORMANCE = "performance"
    ARCHITECTURE = "architecture"
    CORRECTNESS = "correctness"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class CriticVerdict(StrEnum):
    SUPPORTED = "supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    REJECTED = "rejected"


class SQLStatement(StrictModel):
    file_path: str
    raw_sql: str
    normalized_sql: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    dialect: str
    referenced_tables: list[str]
    referenced_columns: list[str]


class InvalidSQL(StrictModel):
    status: Literal["invalid_sql"] = "invalid_sql"
    file_path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class SchemaColumn(StrictModel):
    name: str
    data_type: str
    nullable: bool
    default: str | None = None


class PrimaryKey(StrictModel):
    name: str
    columns: list[str]


class ForeignKey(StrictModel):
    name: str
    columns: list[str]
    referenced_schema: str
    referenced_table: str
    referenced_columns: list[str]


class UniqueConstraint(StrictModel):
    name: str
    columns: list[str]


class SchemaIndex(StrictModel):
    name: str
    columns: list[str]
    unique: bool
    predicate: str | None = None
    expressions: list[str] = Field(default_factory=list)
    definition: str


class SchemaTable(StrictModel):
    schema_name: str
    name: str
    columns: list[SchemaColumn]
    primary_key: PrimaryKey | None = None
    foreign_keys: list[ForeignKey] = Field(default_factory=list)
    unique_constraints: list[UniqueConstraint] = Field(default_factory=list)
    indexes: list[SchemaIndex] = Field(default_factory=list)

    @property
    def qualified_name(self) -> str:
        return f"{self.schema_name}.{self.name}"


class DatabaseSchema(StrictModel):
    schemas: list[str]
    tables: list[SchemaTable]


class SchemaContext(StrictModel):
    tables: list[SchemaTable]


class AgentFinding(StrictModel):
    id: str
    category: FindingCategory
    severity: Severity
    confidence: Confidence
    title: str
    description: str
    evidence: list[str] = Field(min_length=1)
    file: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    suggested_sql: str | None = None


class AgentReview(StrictModel):
    findings: list[AgentFinding]


class FindingChallenge(StrictModel):
    finding_id: str
    verdict: CriticVerdict
    confidence: Confidence
    rationale: str
    semantic_risk: str | None = None


class CriticReview(StrictModel):
    challenges: list[FindingChallenge]
    additional_findings: list[AgentFinding] = Field(default_factory=list)


class FinalFinding(AgentFinding):
    source_ids: list[str] = Field(default_factory=list)


class SuggestedPatch(StrictModel):
    original_sql: str
    suggested_sql: str
    unified_diff: str


class FinalReview(StrictModel):
    summary: str
    findings: list[FinalFinding]
    suggested_patch: SuggestedPatch | None = None


class ReviewResult(StrictModel):
    status: Literal["reviewed"] = "reviewed"
    statement: SQLStatement
    review: FinalReview


class ReviewReport(StrictModel):
    schema_version: Literal["1.0"] = "1.0"
    results: list[ReviewResult | InvalidSQL]
