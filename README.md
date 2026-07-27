# ai-sql-reviewer

CLI-инструмент для schema-aware ревью изменённых PostgreSQL-запросов в CI.

## Возможности

- Извлекает изменённые statements из Git diff и сохраняет номера строк.
- Проверяет синтаксис через SQLGlot до любых модельных вызовов.
- Восстанавливает схему миграциями во временном PostgreSQL-контейнере.
- Запускает независимые performance, architecture и correctness reviews, critic и final reviewer.
- Валидирует все ответы Pydantic-моделями и показывает безопасные предложения как diff.
- Поддерживает console, Markdown и JSON; исходные SQL-файлы не изменяет.

## Требования

Python 3.12+, uv, Docker и доступный из shell migration command.

## Установка

```bash
uv tool install ai-sql-reviewer
```

## Конфигурация

```yaml
dialect: postgres
migrations:
  command: ./scripts/migrate.sh
  postgres_version: "17"
  timeout_seconds: 120
llm:
  model: openai/example-model
  api_key_env: OPENAI_API_KEY
  api_base: null
  temperature: 0
  timeout_seconds: 60
  max_retries: 2
review:
  agents: [performance, architecture, correctness]
  minimum_confidence: 0.65
  max_findings: 10
output:
  format: markdown
```

Секрет хранится только в environment variable, имя которой задаёт `api_key_env`.

## CLI

```bash
ai-sql-review review-diff --base origin/main --head HEAD --format markdown
ai-sql-review review-file path/to/query.sql --format console
ai-sql-review review-sql "SELECT * FROM users" --format json
```

`--debug` включает технические сообщения orchestration и parser без публикации внутренних model responses.

## GitHub Actions

```yaml
- uses: astral-sh/setup-uv@v6
- run: uv tool install ai-sql-reviewer
- env:
    OPENAI_API_KEY: ${{ secrets.OPENAI_API_KEY }}
  run: ai-sql-review review-diff --base "${{ github.event.pull_request.base.sha }}" --head "${{ github.sha }}" --format markdown
```

Полный пример: `examples/github-actions/sql-review.yml`.

## Ограничения MVP

- Поддерживается только PostgreSQL и миграции, запускаемые одной shell-командой.
- Нет GitHub App, публикации PR-комментариев, query-plan execution и автоматического применения fixes.
- Качество выводов зависит от выбранной через LiteLLM модели и предоставленной схемы.

## Разработка

```bash
uv sync
uv run ruff check .
uv run mypy src
uv run pytest
uv build
```
