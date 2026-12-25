"""Append-only audit log: one JSON line per tool call, each line carrying the SHA-256 of the line before it.

Changing or deleting a line breaks the chain at the next one, so `verify` finds it. Two limits, on purpose stated here:
the newest line has nothing after it to protect it, and someone who rewrites the whole file can rebuild the chain.
Ship the log to a system the operator does not control if that matters.

The MES server (TypeScript) writes the same format, so one verifier covers both.
"""

import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GENESIS = "0" * 64


class AuditError(RuntimeError):
    """The log cannot be written or its chain is broken."""


def _digest(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


class AuditLog:
    def __init__(self, path: Path, server: str):
        self.path, self.server = path, server
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        self._prev = _digest(lines[-1]) if lines else GENESIS

    def write(self, **entry: Any) -> None:
        record = {"prev": self._prev, "ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "server": self.server}
        line = json.dumps(record | entry, ensure_ascii=False, separators=(",", ":"))
        try:
            with self.path.open("a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
        except OSError as e:
            raise AuditError(f"Audit log {self.path} is not writable, so the call was refused.") from e
        self._prev = _digest(line)

    async def call[T](self, tool: str, args: dict[str, Any], run: Callable[[], Awaitable[T]]) -> T:
        """Log the request first, run it, then log the outcome. No log line, no data."""
        self.write(event="call", tool=tool, args=args)
        t0 = time.perf_counter()
        try:
            result = await run()
        except Exception as e:
            self.write(event="error", tool=tool, error=str(e), ms=round((time.perf_counter() - t0) * 1000))
            raise
        self.write(event="ok", tool=tool, ms=round((time.perf_counter() - t0) * 1000))
        return result


def verify(path: Path) -> int:
    """Return the number of lines, or raise AuditError naming the first line whose chain is broken."""
    prev = GENESIS
    lines = path.read_text(encoding="utf-8").splitlines()
    for n, line in enumerate(lines, 1):
        try:
            ok = json.loads(line)["prev"] == prev
        except (ValueError, KeyError, TypeError):
            ok = False
        if not ok:
            raise AuditError(f"{path}: chain broken at line {n}")
        prev = _digest(line)
    return len(lines)
