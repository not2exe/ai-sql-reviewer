from __future__ import annotations

import asyncio
import os
import secrets
import shlex
import socket
import string
import sys
import time
from pathlib import Path
from typing import Protocol

import asyncpg

from ai_sql_reviewer.config import MigrationsConfig
from ai_sql_reviewer.domain.models import DatabaseSchema
from ai_sql_reviewer.schema.extraction import extract_schema
from ai_sql_reviewer.security.redaction import SecretRedactor


class SchemaProviderError(RuntimeError):
    """Temporary schema reconstruction failed."""


class SchemaProvider(Protocol):
    async def get_schema(self) -> DatabaseSchema: ...


async def _run_process(
    *args: str,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout_seconds: float | None = None,
    capture: bool = True,
    secrets_to_redact: list[str] | None = None,
) -> tuple[str, str]:
    process = await asyncio.create_subprocess_exec(
        *args,
        cwd=cwd,
        env=env,
        stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout_seconds)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    if process.returncode:
        message = stderr.decode(errors="replace").strip()
        detail = message or f"Command {shlex.join(args)} failed"
        raise SchemaProviderError(SecretRedactor(secrets_to_redact or []).redact(detail))
    return (
        stdout.decode(errors="replace") if stdout is not None else "",
        stderr.decode(errors="replace") if stderr is not None else "",
    )


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class MigrationSchemaProvider:
    def __init__(self, config: MigrationsConfig, project_root: Path | None = None) -> None:
        self.config = config
        self.project_root = project_root or Path.cwd()

    async def get_schema(self) -> DatabaseSchema:
        suffix = secrets.token_hex(6)
        container = f"ai-sql-reviewer-{suffix}"
        network = f"ai-sql-reviewer-net-{suffix}"
        alphabet = string.ascii_letters + string.digits
        password = "".join(secrets.choice(alphabet) for _ in range(32))
        port = _free_port()
        url = f"postgresql://reviewer:{password}@127.0.0.1:{port}/review"
        network_created = False
        container_created = False
        try:
            await _run_process(
                "docker", "network", "create", network, cwd=self.project_root
            )
            network_created = True
            docker_env = dict(os.environ)
            docker_env["POSTGRES_PASSWORD"] = password
            await _run_process(
                "docker",
                "create",
                "--name",
                container,
                "--network",
                network,
                "--publish",
                f"127.0.0.1:{port}:5432",
                "--env",
                "POSTGRES_USER=reviewer",
                "--env",
                "POSTGRES_PASSWORD",
                "--env",
                "POSTGRES_DB=review",
                "--tmpfs",
                "/var/lib/postgresql/data:rw,noexec,nosuid,size=512m",
                f"postgres:{self.config.postgres_version}",
                cwd=self.project_root,
                env=docker_env,
                secrets_to_redact=[password],
            )
            container_created = True
            await _run_process("docker", "start", container, cwd=self.project_root)
            await self._wait_ready(url)
            migration_env = dict(os.environ)
            migration_env[self.config.database_url_env] = url
            try:
                await _run_process(
                    "/bin/sh",
                    "-c",
                    self.config.command,
                    cwd=self.project_root,
                    env=migration_env,
                    timeout_seconds=self.config.timeout_seconds,
                    secrets_to_redact=[password, url],
                )
            except TimeoutError as exc:
                raise SchemaProviderError(
                    f"Migration command timed out after {self.config.timeout_seconds} seconds"
                ) from exc
            except SchemaProviderError as exc:
                raise SchemaProviderError("Migration command failed") from exc
            return await extract_schema(url)
        finally:
            password = ""
            url = ""
            cleanup_errors: list[str] = []
            if container_created:
                try:
                    await _run_process(
                        "docker", "rm", "--force", container, cwd=self.project_root, capture=False
                    )
                except SchemaProviderError as exc:
                    cleanup_errors.append(str(exc))
            if network_created:
                try:
                    await _run_process(
                        "docker", "network", "rm", network, cwd=self.project_root, capture=False
                    )
                except SchemaProviderError as exc:
                    cleanup_errors.append(str(exc))
            if cleanup_errors and sys.exception() is None:
                detail = "; ".join(cleanup_errors)
                raise SchemaProviderError(f"Temporary PostgreSQL cleanup failed: {detail}")

    async def _wait_ready(self, url: str) -> None:
        deadline = time.monotonic() + min(self.config.timeout_seconds, 60)
        while time.monotonic() < deadline:
            try:
                connection = await asyncpg.connect(url, timeout=2)
                await connection.close()
                return
            except (OSError, asyncpg.PostgresError, TimeoutError):
                await asyncio.sleep(0.25)
        raise SchemaProviderError("Temporary PostgreSQL did not become ready")
