from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlglot import TokenType, exp, parse_one, tokenize
from sqlglot.errors import ErrorLevel, ParseError, TokenError

from ai_sql_reviewer.domain.models import InvalidSQL, SQLStatement

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StatementSource:
    sql: str
    start_line: int
    end_line: int


def _statement_ranges(sql: str) -> list[StatementSource]:
    ranges: list[StatementSource] = []
    start = 0
    line = 1
    start_line = 1
    index = 0
    quote: str | None = None
    dollar_tag: str | None = None
    line_comment = False
    block_depth = 0

    def append_statement(end: int, end_line: int) -> None:
        nonlocal start, start_line
        fragment = sql[start:end]
        stripped = fragment.strip()
        if stripped:
            leading_lines = fragment[: len(fragment) - len(fragment.lstrip())].count("\n")
            trailing_lines = fragment[len(fragment.rstrip()) :].count("\n")
            ranges.append(
                StatementSource(
                    sql=stripped,
                    start_line=start_line + leading_lines,
                    end_line=max(start_line + leading_lines, end_line - trailing_lines),
                )
            )

    while index < len(sql):
        char = sql[index]
        pair = sql[index : index + 2]
        if line_comment:
            if char == "\n":
                line_comment = False
                line += 1
            index += 1
            continue
        if block_depth:
            if pair == "/*":
                block_depth += 1
                index += 2
            elif pair == "*/":
                block_depth -= 1
                index += 2
            else:
                line += char == "\n"
                index += 1
            continue
        if dollar_tag is not None:
            if sql.startswith(dollar_tag, index):
                index += len(dollar_tag)
                dollar_tag = None
            else:
                line += char == "\n"
                index += 1
            continue
        if quote is not None:
            if quote == "'" and char == "\\" and index + 1 < len(sql):
                line += sql[index + 1] == "\n"
                index += 2
                continue
            if char == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    index += 2
                    continue
                quote = None
            line += char == "\n"
            index += 1
            continue
        if pair == "--":
            line_comment = True
            index += 2
            continue
        if pair == "/*":
            block_depth = 1
            index += 2
            continue
        if char in {"'", '"'}:
            quote = char
            index += 1
            continue
        if char == "$":
            tag_end = sql.find("$", index + 1)
            if tag_end >= 0:
                candidate = sql[index : tag_end + 1]
                if candidate[1:-1].replace("_", "a").isalnum() or candidate == "$$":
                    dollar_tag = candidate
                    index = tag_end + 1
                    continue
        if char == ";":
            append_statement(index + 1, line)
            start = index + 1
            start_line = line
        line += char == "\n"
        index += 1
    append_statement(len(sql), line)
    return ranges


class SQLParser:
    def __init__(self, dialect: str = "postgres") -> None:
        self.dialect = dialect

    def parse_file(self, sql: str, file_path: str) -> list[SQLStatement | InvalidSQL]:
        statements: list[SQLStatement | InvalidSQL] = []
        for source in _statement_ranges(sql):
            try:
                tokens = tokenize(source.sql, dialect=self.dialect)
            except TokenError:
                tokens = None
            if tokens is not None and (
                not tokens or all(token.token_type is TokenType.SEMICOLON for token in tokens)
            ):
                continue
            statements.append(self.parse_source(source, file_path))
        return statements

    def parse_source(
        self, source: StatementSource, file_path: str
    ) -> SQLStatement | InvalidSQL:
        try:
            tree = parse_one(source.sql, read=self.dialect, error_level=ErrorLevel.RAISE)
            if tree is None:
                raise ParseError("Empty parsed expression")
        except (ParseError, TokenError) as exc:
            logger.debug(
                "SQL parser rejected %s:%d-%d: %s",
                file_path,
                source.start_line,
                source.end_line,
                exc,
            )
            return InvalidSQL(
                file_path=file_path,
                start_line=source.start_line,
                end_line=source.end_line,
            )
        tables = sorted(
            {
                f"{table.db}.{table.name}" if table.db else table.name
                for table in tree.find_all(exp.Table)
                if table.name
            }
        )
        columns = sorted(
            {
                f"{column.table}.{column.name}" if column.table else column.name
                for column in tree.find_all(exp.Column)
                if column.name
            }
        )
        return SQLStatement(
            file_path=file_path,
            raw_sql=source.sql,
            normalized_sql=tree.sql(dialect=self.dialect, pretty=True),
            start_line=source.start_line,
            end_line=source.end_line,
            dialect=self.dialect,
            referenced_tables=tables,
            referenced_columns=columns,
        )


def statements_intersecting_ranges(
    parsed: list[SQLStatement | InvalidSQL], ranges: list[tuple[int, int]]
) -> list[SQLStatement | InvalidSQL]:
    return [
        statement
        for statement in parsed
        if any(
            statement.start_line <= changed_end and statement.end_line >= changed_start
            for changed_start, changed_end in ranges
        )
    ]
