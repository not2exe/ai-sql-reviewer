from __future__ import annotations

from ai_sql_reviewer.domain.models import DatabaseSchema, SchemaContext, SchemaTable, SQLStatement


def _matches(table: SchemaTable, reference: str) -> bool:
    normalized = reference.strip('"').lower()
    return normalized in {table.name.lower(), table.qualified_name.lower()}


def select_schema_context(
    schema: DatabaseSchema, statement: SQLStatement, include_fk_neighbors: bool = True
) -> SchemaContext:
    selected = [
        table
        for table in schema.tables
        if any(_matches(table, reference) for reference in statement.referenced_tables)
    ]
    if include_fk_neighbors:
        names = {table.qualified_name.lower() for table in selected}
        related = {
            f"{foreign_key.referenced_schema}.{foreign_key.referenced_table}".lower()
            for table in selected
            for foreign_key in table.foreign_keys
        }
        for table in schema.tables:
            points_to_selected = any(
                f"{foreign_key.referenced_schema}.{foreign_key.referenced_table}".lower()
                in names
                for foreign_key in table.foreign_keys
            )
            if table.qualified_name.lower() in related or points_to_selected:
                selected.append(table)
    unique = {table.qualified_name: table for table in selected}
    return SchemaContext(tables=[unique[name] for name in sorted(unique)])
