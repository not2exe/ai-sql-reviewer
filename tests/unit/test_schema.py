from ai_sql_reviewer.domain.models import (
    DatabaseSchema,
    ForeignKey,
    SchemaColumn,
    SchemaTable,
    SQLStatement,
)
from ai_sql_reviewer.schema.context import select_schema_context
from ai_sql_reviewer.schema.extraction import schema_from_rows


def test_schema_extraction_normalizes_constraints_and_expression_index() -> None:
    schema = schema_from_rows(
        [{"schema_name": "public", "table_name": "users"}],
        [
            {
                "schema_name": "public",
                "table_name": "users",
                "column_name": "id",
                "data_type": "bigint",
                "nullable": False,
                "default_expression": None,
            }
        ],
        [
            {
                "schema_name": "public",
                "table_name": "users",
                "conname": "users_pkey",
                "contype": "p",
                "columns": ["id"],
                "referenced_schema": None,
                "referenced_table": None,
                "referenced_columns": None,
            }
        ],
        [
            {
                "schema_name": "public",
                "table_name": "users",
                "index_name": "users_lower_email",
                "is_unique": True,
                "predicate": "active",
                "definition": (
                    "CREATE UNIQUE INDEX users_lower_email ON users (lower(email)) WHERE active"
                ),
                "index_items": ["lower(email)"],
                "columns": [],
                "expressions": ["lower(email)"],
            }
        ],
    )
    table = schema.tables[0]
    assert table.primary_key and table.primary_key.columns == ["id"]
    assert table.indexes[0].expressions == ["lower(email)"]
    assert table.indexes[0].predicate == "active"


def test_schema_context_selects_referenced_and_fk_neighbor() -> None:
    users = SchemaTable(
        schema_name="public",
        name="users",
        columns=[SchemaColumn(name="id", data_type="bigint", nullable=False)],
    )
    orders = SchemaTable(
        schema_name="public",
        name="orders",
        columns=[SchemaColumn(name="user_id", data_type="bigint", nullable=False)],
        foreign_keys=[
            ForeignKey(
                name="orders_user_id_fkey",
                columns=["user_id"],
                referenced_schema="public",
                referenced_table="users",
                referenced_columns=["id"],
            )
        ],
    )
    unrelated = SchemaTable(schema_name="public", name="logs", columns=[])
    statement = SQLStatement(
        file_path="query.sql",
        raw_sql="SELECT * FROM users",
        normalized_sql="SELECT * FROM users",
        start_line=1,
        end_line=1,
        dialect="postgres",
        referenced_tables=["users"],
        referenced_columns=["*"],
    )
    context = select_schema_context(
        DatabaseSchema(schemas=["public"], tables=[users, orders, unrelated]), statement
    )
    assert [table.name for table in context.tables] == ["orders", "users"]
