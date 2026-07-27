from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from ai_sql_reviewer.cli import app


def test_invalid_sql_does_not_require_api_key_or_modify_file(tmp_path: Path) -> None:
    config = tmp_path / ".ai-sql-reviewer.yml"
    config.write_text(
        """
dialect: postgres
migrations:
  command: ./migrate.sh
llm:
  model: provider/model
  api_key_env: DEFINITELY_NOT_SET
output:
  format: markdown
""",
        encoding="utf-8",
    )
    sql_file = tmp_path / "invalid.sql"
    original = "SELECT (\nFROM users;"
    sql_file.write_text(original, encoding="utf-8")
    result = CliRunner().invoke(
        app,
        ["review-file", str(sql_file), "--config", str(config)],
    )
    assert result.exit_code == 2
    assert result.stdout.strip() == f"INVALID SQL — {sql_file}:1-2"
    assert sql_file.read_text(encoding="utf-8") == original
