from ai_sql_reviewer.domain.models import InvalidSQL, SQLStatement
from ai_sql_reviewer.sql.parser import SQLParser, statements_intersecting_ranges


def test_extracts_complete_changed_statement_with_line_numbers() -> None:
    sql = """SELECT 1;

SELECT id,
       email
FROM users
WHERE active = true;

DELETE FROM audit_log;
"""
    parsed = SQLParser().parse_file(sql, "query.sql")
    selected = statements_intersecting_ranges(parsed, [(4, 4)])
    assert len(selected) == 1
    assert isinstance(selected[0], SQLStatement)
    assert selected[0].start_line == 3
    assert selected[0].end_line == 6
    assert selected[0].referenced_tables == ["users"]


def test_semicolon_inside_string_and_dollar_quote_does_not_split() -> None:
    sql = "SELECT ';';\nDO $$ BEGIN RAISE NOTICE ';'; END $$;\nSELECT 2;"
    assert len(SQLParser().parse_file(sql, "query.sql")) == 3


def test_comment_only_input_has_no_statement() -> None:
    assert SQLParser().parse_file("-- changed comment\n/* another comment */", "query.sql") == []


def test_backslash_escaped_quote_does_not_hide_next_statement() -> None:
    parsed = SQLParser().parse_file("SELECT E'a\\\';b';\nSELECT 2;", "query.sql")
    assert len(parsed) == 2
    assert parsed[1].start_line == 2


def test_invalid_sql_has_location_without_parser_reason() -> None:
    parsed = SQLParser().parse_file("\nSELECT (\nFROM users;", "bad.sql")
    assert parsed == [InvalidSQL(file_path="bad.sql", start_line=2, end_line=3)]
