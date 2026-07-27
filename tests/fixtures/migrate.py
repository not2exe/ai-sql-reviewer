from __future__ import annotations

import asyncio
import os

import asyncpg


async def main() -> None:
    connection = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await connection.execute(
            """
            CREATE TABLE users (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                email text NOT NULL UNIQUE,
                active boolean NOT NULL DEFAULT true,
                created_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE TABLE orders (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                user_id bigint NOT NULL REFERENCES users(id),
                total numeric(12, 2) NOT NULL,
                status text,
                created_at timestamptz NOT NULL DEFAULT now()
            );
            CREATE INDEX orders_user_created_idx ON orders (user_id, created_at DESC);
            CREATE INDEX orders_open_idx ON orders (created_at) WHERE status = 'open';
            CREATE INDEX users_lower_email_idx ON users (lower(email));
            """
        )
    finally:
        await connection.close()


asyncio.run(main())
