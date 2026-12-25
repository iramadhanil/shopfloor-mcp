"""The only code that talks to the machine. It can connect, read a value and read history. It has no way to write.

Signals are looked up by name in an allowlist file. A caller never supplies a node id, so an agent cannot reach a
node that the plant engineer did not put on the list.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from asyncua import Client, ua


class GatewayError(RuntimeError):
    """A problem whose message is written for the agent: what went wrong and what to do next."""


@dataclass(frozen=True)
class Signal:
    name: str
    node_id: ua.NodeId
    unit: str
    low: float
    high: float
    description: str

    def in_range(self, value: float) -> bool:
        return self.low <= value <= self.high


@dataclass(frozen=True)
class Reading:
    at: datetime
    value: float
    good: bool


def load_allowlist(path: Path) -> dict[str, Signal]:
    entries = json.loads(path.read_text(encoding="utf-8"))["signals"]
    signals = [Signal(**e | {"node_id": ua.NodeId.from_string(e["node_id"])}) for e in entries]
    if len({s.name for s in signals}) != len(signals):
        raise ValueError(f"{path}: duplicate signal names")
    return {s.name: s for s in signals}


class Gateway:
    def __init__(self, endpoint: str, allowlist: dict[str, Signal], timeout: float = 5.0):
        self._endpoint, self._allowlist, self._timeout = endpoint, allowlist, timeout

    @property
    def signals(self) -> list[Signal]:
        return list(self._allowlist.values())

    def signal(self, name: str) -> Signal:
        try:
            return self._allowlist[name]
        except KeyError:
            raise GatewayError(
                f"Unknown signal '{name}'. Call opcua_list_signals for the names you can read."
            ) from None

    async def read(self, names: list[str]) -> list[tuple[Signal, Reading]]:
        signals = [self.signal(n) for n in names]  # check every name before touching the machine
        async with self._session() as client:
            values = [await client.get_node(s.node_id).read_data_value(raise_on_bad_status=False) for s in signals]
        return [(s, _reading(v)) for s, v in zip(signals, values, strict=True)]

    async def history(self, name: str, start: datetime, end: datetime) -> tuple[Signal, list[Reading]]:
        signal = self.signal(name)
        async with self._session() as client:
            values = await client.get_node(signal.node_id).read_raw_history(start, end, return_bounds=False)
        return signal, sorted((_reading(v) for v in values), key=lambda r: r.at)

    def _session(self) -> "_Session":
        return _Session(self._endpoint, self._timeout)


class _Session:
    """One short connection per call. Slower than a shared one, but a dropped line never leaves a stale session."""

    def __init__(self, endpoint: str, timeout: float):
        self._endpoint, self._client = endpoint, Client(endpoint, timeout=timeout)

    async def __aenter__(self) -> Client:
        try:
            await self._client.connect()
        except (OSError, TimeoutError, ua.UaError) as e:
            raise GatewayError(f"No connection to the OPC UA server at {self._endpoint}. Is it running?") from e
        return self._client

    async def __aexit__(self, kind, error, tb) -> None:
        await self._client.disconnect()
        if isinstance(error, (TimeoutError, ua.UaError)):
            raise GatewayError(f"The OPC UA server refused or did not answer the read: {error}") from error


def _reading(v: ua.DataValue) -> Reading:
    at = v.SourceTimestamp or v.ServerTimestamp or datetime.now(UTC)
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    good = v.StatusCode is None or v.StatusCode.is_good()
    return Reading(at, float(v.Value.Value) if good and v.Value and v.Value.Value is not None else float("nan"), good)
