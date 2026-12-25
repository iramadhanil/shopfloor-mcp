"""MCP server: read-only, logged access to the OPC UA signals on the allowlist. Runs on stdio."""

import logging
import math
import os
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import AwareDatetime, BaseModel, Field

from .audit import AuditError, AuditLog
from .gateway import Gateway, GatewayError, load_allowlist
from .plant_sim import DATA, DEFAULT_ENDPOINT

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


class SignalInfo(BaseModel):
    name: str
    unit: str
    normal_low: float
    normal_high: float
    description: str


class SignalPage(BaseModel):
    total: int
    signals: list[SignalInfo]
    next_offset: int | None


class SignalValue(BaseModel):
    name: str
    value: float | None = Field(description="null when the quality is not good")
    unit: str
    at: str
    quality: str
    in_normal_range: bool | None


class SignalValues(BaseModel):
    values: list[SignalValue]


class Bucket(BaseModel):
    start: str
    minimum: float
    mean: float
    maximum: float


class SignalHistory(BaseModel):
    name: str
    unit: str
    normal_low: float
    normal_high: float
    samples: int
    bad_samples: int
    samples_out_of_range: int
    first_out_of_range_at: str | None
    buckets: list[Bucket]


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_server(gateway: Gateway, audit: AuditLog) -> MCPServer:
    mcp = MCPServer(
        "shopfloor-opcua",
        instructions="Read-only machine signals. All times are UTC. Nothing here can change a machine setting.",
        log_level="WARNING",
    )

    async def logged[T](tool: str, args: dict, run: Callable[[], Awaitable[T]]) -> T:
        try:
            return await audit.call(tool, args, run)
        except (GatewayError, AuditError) as e:  # messages written for the agent; anything else stays generic
            raise ToolError(str(e)) from e

    @mcp.tool(title="List machine signals", annotations=READ_ONLY)
    async def opcua_list_signals(
        contains: Annotated[
            str, Field(description="Only names that contain this text, e.g. 'L1.Placer'", max_length=100)
        ] = "",
        limit: Annotated[int, Field(ge=1, le=100)] = 50,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> SignalPage:
        """List the machine signals you can read, with unit and normal range. Start here to get exact names."""

        async def run() -> SignalPage:
            hits = [s for s in gateway.signals if contains.lower() in s.name.lower()]
            page = hits[offset : offset + limit]
            more = offset + len(page) < len(hits)
            info = [
                SignalInfo(name=s.name, unit=s.unit, normal_low=s.low, normal_high=s.high, description=s.description)
                for s in page
            ]
            return SignalPage(total=len(hits), signals=info, next_offset=offset + len(page) if more else None)

        return await logged("opcua_list_signals", {"contains": contains, "limit": limit, "offset": offset}, run)

    @mcp.tool(title="Read current values", annotations=READ_ONLY)
    async def opcua_read_signals(
        names: Annotated[
            list[str], Field(min_length=1, max_length=20, description="Exact names from opcua_list_signals")
        ],
    ) -> SignalValues:
        """Read the current value of up to 20 signals, with quality, timestamp and whether it is in its normal range."""

        async def run() -> SignalValues:
            return SignalValues(
                values=[
                    SignalValue(
                        name=s.name,
                        value=None if math.isnan(r.value) else r.value,
                        unit=s.unit,
                        at=_iso(r.at),
                        quality="good" if r.good else "bad",
                        in_normal_range=None if math.isnan(r.value) else s.in_range(r.value),
                    )
                    for s, r in await gateway.read(names)
                ]
            )

        return await logged("opcua_read_signals", {"names": names}, run)

    @mcp.tool(title="Get signal history", annotations=READ_ONLY)
    async def opcua_get_signal_history(
        name: Annotated[str, Field(description="Exact name from opcua_list_signals")],
        start: Annotated[AwareDatetime, Field(description="Inclusive, with time zone, e.g. 2026-01-15T09:00:00Z")],
        end: Annotated[AwareDatetime, Field(description="Exclusive, with time zone")],
        buckets: Annotated[int, Field(ge=1, le=100, description="How many equal time slices to summarise into")] = 12,
    ) -> SignalHistory:
        """Summarise one signal over a period: min, mean and max per time slice, and when it first left its normal range.

        Use it to see when a drift began, then compare that time with work orders or downtime from the MES server.
        """

        async def run() -> SignalHistory:
            if end <= start:
                raise GatewayError("'end' must be after 'start'.")
            signal, readings = await gateway.history(name, start, end)
            readings = [r for r in readings if start <= r.at < end]
            good = [r for r in readings if not math.isnan(r.value)]
            outside = [r for r in good if not signal.in_range(r.value)]
            width = (end - start) / buckets
            groups: dict[int, list[float]] = {}
            for r in good:
                groups.setdefault(int((r.at - start) / width), []).append(r.value)
            return SignalHistory(
                name=signal.name,
                unit=signal.unit,
                normal_low=signal.low,
                normal_high=signal.high,
                samples=len(readings),
                bad_samples=len(readings) - len(good),
                samples_out_of_range=len(outside),
                first_out_of_range_at=_iso(outside[0].at) if outside else None,
                buckets=[
                    Bucket(
                        start=_iso(start + k * width),
                        minimum=min(v),
                        mean=round(math.fsum(v) / len(v), 2),
                        maximum=max(v),
                    )
                    for k, v in sorted(groups.items())
                ],
            )

        args = {"name": name, "start": start.isoformat(), "end": end.isoformat(), "buckets": buckets}
        return await logged("opcua_get_signal_history", args, run)

    return mcp


def main() -> None:
    logging.basicConfig(level=logging.ERROR)  # stderr; stdout carries the protocol
    gateway = Gateway(
        os.environ.get("OPCUA_ENDPOINT", DEFAULT_ENDPOINT),
        load_allowlist(Path(os.environ.get("OPCUA_ALLOWLIST", DATA / "allowlist.json"))),
    )
    audit = AuditLog(Path(os.environ.get("SHOPFLOOR_AUDIT_DIR", "audit")) / "opcua.jsonl", "opcua")
    build_server(gateway, audit).run()


if __name__ == "__main__":
    main()
