from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class GitError(RuntimeError):
    """Git operation failed."""


@dataclass(frozen=True)
class ChangedSQLFile:
    path: str
    content: str
    changed_ranges: list[tuple[int, int]]


class GitRepository(Protocol):
    async def changed_sql_files(self, base: str, head: str) -> list[ChangedSQLFile]: ...


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def parse_added_ranges(diff: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for line in diff.splitlines():
        match = _HUNK.match(line)
        if not match:
            continue
        start = int(match.group(1))
        count = int(match.group(2) or "1")
        if count > 0:
            ranges.append((start, start + count - 1))
    return ranges


class GitCLIRepository:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or Path.cwd()

    async def _run(self, *args: str) -> bytes:
        process = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=self.root,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        if process.returncode:
            message = stderr.decode(errors="replace").strip()
            raise GitError(message or f"git {' '.join(args)} failed")
        return stdout

    async def changed_sql_files(self, base: str, head: str) -> list[ChangedSQLFile]:
        raw = await self._run(
            "diff", "--name-status", "-z", "--find-renames", base, head, "--", "*.sql"
        )
        fields = raw.decode(errors="surrogateescape").split("\0")
        files: list[ChangedSQLFile] = []
        index = 0
        while index < len(fields) and fields[index]:
            status = fields[index]
            index += 1
            if status.startswith("R"):
                index += 1
                path = fields[index]
                index += 1
            else:
                path = fields[index]
                index += 1
            if status.startswith("D"):
                continue
            content_bytes, diff_bytes = await asyncio.gather(
                self._run("show", f"{head}:{path}"),
                self._run("diff", "--unified=0", base, head, "--", path),
            )
            ranges = parse_added_ranges(diff_bytes.decode(errors="replace"))
            if ranges:
                files.append(
                    ChangedSQLFile(
                        path=path,
                        content=content_bytes.decode(errors="replace"),
                        changed_ranges=ranges,
                    )
                )
        return files
