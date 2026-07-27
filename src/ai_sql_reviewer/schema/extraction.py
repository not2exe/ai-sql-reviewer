from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

import asyncpg

from ai_sql_reviewer.domain.models import (
    DatabaseSchema,
    ForeignKey,
    PrimaryKey,
    SchemaColumn,
    SchemaIndex,
    SchemaTable,
    UniqueConstraint,
)

TABLES_SQL = """
SELECT n.nspname AS schema_name, c.relname AS table_name
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND n.nspname !~ '^pg_toast'
ORDER BY n.nspname, c.relname
"""

COLUMNS_SQL = """
SELECT n.nspname AS schema_name, c.relname AS table_name, a.attname AS column_name,
       pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
       NOT a.attnotnull AS nullable, pg_get_expr(d.adbin, d.adrelid) AS default_expression
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
WHERE c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
  AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname !~ '^pg_toast'
ORDER BY n.nspname, c.relname, a.attnum
"""

CONSTRAINTS_SQL = """
SELECT ns.nspname AS schema_name, tbl.relname AS table_name, con.conname,
       con.contype::text AS contype, array_agg(att.attname ORDER BY keys.ordinality) AS columns,
       refns.nspname AS referenced_schema, reftbl.relname AS referenced_table,
       array_agg(refatt.attname ORDER BY keys.ordinality)
         FILTER (WHERE refatt.attname IS NOT NULL) AS referenced_columns
FROM pg_constraint con
JOIN pg_class tbl ON tbl.oid = con.conrelid
JOIN pg_namespace ns ON ns.oid = tbl.relnamespace
LEFT JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS keys(attnum, ordinality) ON true
LEFT JOIN pg_attribute att ON att.attrelid = tbl.oid AND att.attnum = keys.attnum
LEFT JOIN pg_class reftbl ON reftbl.oid = con.confrelid
LEFT JOIN pg_namespace refns ON refns.oid = reftbl.relnamespace
LEFT JOIN LATERAL unnest(con.confkey) WITH ORDINALITY AS refkeys(attnum, ordinality)
  ON refkeys.ordinality = keys.ordinality
LEFT JOIN pg_attribute refatt ON refatt.attrelid = reftbl.oid AND refatt.attnum = refkeys.attnum
WHERE con.contype IN ('p', 'u', 'f')
  AND ns.nspname NOT IN ('pg_catalog', 'information_schema')
GROUP BY ns.nspname, tbl.relname, con.conname, con.contype,
         refns.nspname, reftbl.relname
ORDER BY ns.nspname, tbl.relname, con.conname
"""

INDEXES_SQL = """
SELECT ns.nspname AS schema_name, tbl.relname AS table_name, idx.relname AS index_name,
       i.indisunique AS is_unique, pg_get_expr(i.indpred, i.indrelid) AS predicate,
       pg_get_indexdef(i.indexrelid) AS definition,
       ARRAY(
         SELECT pg_get_indexdef(i.indexrelid, position, true)
         FROM generate_series(1, i.indnkeyatts) AS position
         ORDER BY position
       ) AS index_items,
       ARRAY(
         SELECT att.attname
         FROM unnest(i.indkey) WITH ORDINALITY AS keys(attnum, position)
         JOIN pg_attribute att ON att.attrelid = tbl.oid AND att.attnum = keys.attnum
         WHERE keys.position <= i.indnkeyatts AND keys.attnum > 0
         ORDER BY keys.position
       ) AS columns,
       ARRAY(
         SELECT pg_get_indexdef(i.indexrelid, keys.position::integer, true)
         FROM unnest(i.indkey) WITH ORDINALITY AS keys(attnum, position)
         WHERE keys.position <= i.indnkeyatts AND keys.attnum = 0
         ORDER BY keys.position
       ) AS expressions
FROM pg_index i
JOIN pg_class idx ON idx.oid = i.indexrelid
JOIN pg_class tbl ON tbl.oid = i.indrelid
JOIN pg_namespace ns ON ns.oid = tbl.relnamespace
WHERE ns.nspname NOT IN ('pg_catalog', 'information_schema') AND ns.nspname !~ '^pg_toast'
ORDER BY ns.nspname, tbl.relname, idx.relname
"""


def schema_from_rows(
    table_rows: Iterable[Mapping[str, Any]],
    column_rows: Iterable[Mapping[str, Any]],
    constraint_rows: Iterable[Mapping[str, Any]],
    index_rows: Iterable[Mapping[str, Any]],
) -> DatabaseSchema:
    columns: dict[tuple[str, str], list[SchemaColumn]] = defaultdict(list)
    for row in column_rows:
        columns[(row["schema_name"], row["table_name"])].append(
            SchemaColumn(
                name=row["column_name"],
                data_type=row["data_type"],
                nullable=row["nullable"],
                default=row["default_expression"],
            )
        )
    primary_keys: dict[tuple[str, str], PrimaryKey] = {}
    foreign_keys: dict[tuple[str, str], list[ForeignKey]] = defaultdict(list)
    unique_constraints: dict[tuple[str, str], list[UniqueConstraint]] = defaultdict(list)
    for row in constraint_rows:
        key = (row["schema_name"], row["table_name"])
        if row["contype"] == "p":
            primary_keys[key] = PrimaryKey(name=row["conname"], columns=list(row["columns"]))
        elif row["contype"] == "u":
            unique_constraints[key].append(
                UniqueConstraint(name=row["conname"], columns=list(row["columns"]))
            )
        elif row["contype"] == "f":
            foreign_keys[key].append(
                ForeignKey(
                    name=row["conname"],
                    columns=list(row["columns"]),
                    referenced_schema=row["referenced_schema"],
                    referenced_table=row["referenced_table"],
                    referenced_columns=list(row["referenced_columns"] or []),
                )
            )
    indexes: dict[tuple[str, str], list[SchemaIndex]] = defaultdict(list)
    for row in index_rows:
        key = (row["schema_name"], row["table_name"])
        column_names = list(row["columns"] or [])
        expressions = list(row.get("expressions") or [])
        indexes[key].append(
            SchemaIndex(
                name=row["index_name"],
                columns=column_names,
                unique=row["is_unique"],
                predicate=row["predicate"],
                expressions=expressions,
                definition=row["definition"],
            )
        )
    tables = []
    for row in table_rows:
        key = (row["schema_name"], row["table_name"])
        tables.append(
            SchemaTable(
                schema_name=key[0],
                name=key[1],
                columns=columns[key],
                primary_key=primary_keys.get(key),
                foreign_keys=foreign_keys[key],
                unique_constraints=unique_constraints[key],
                indexes=indexes[key],
            )
        )
    return DatabaseSchema(schemas=sorted({table.schema_name for table in tables}), tables=tables)


async def extract_schema(connection_url: str) -> DatabaseSchema:
    connection = await asyncpg.connect(connection_url)
    try:
        results = await connection.fetch(TABLES_SQL)
        columns = await connection.fetch(COLUMNS_SQL)
        constraints = await connection.fetch(CONSTRAINTS_SQL)
        indexes = await connection.fetch(INDEXES_SQL)
    finally:
        await connection.close()
    return schema_from_rows(results, columns, constraints, indexes)
