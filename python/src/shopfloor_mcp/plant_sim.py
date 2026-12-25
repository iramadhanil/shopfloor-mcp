"""OPC UA server that plays the simulated shift in data/signals. For demos and tests only: no security, localhost.

The trace is loaded as history with its original timestamps and the current value is the last row, so every read
returns the same answer on every run. That is what makes the replay harness possible.
"""

import argparse
import asyncio
import csv
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from asyncua import Server, ua
from asyncua.server.history import HistoryDict

DEFAULT_ENDPOINT = "opc.tcp://127.0.0.1:48400/shopfloor"
DATA = Path(__file__).resolve().parents[3] / "data" / "signals"


def _value(raw: str, at: datetime) -> ua.DataValue:
    return ua.DataValue(ua.Variant(float(raw), ua.VariantType.Double), SourceTimestamp=at, ServerTimestamp=at)


@asynccontextmanager
async def plant(endpoint: str = DEFAULT_ENDPOINT, data: Path = DATA):
    server = Server()
    await server.init()
    server.set_endpoint(endpoint)
    server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
    if await server.register_namespace("urn:shopfloor-mcp:simulated-plant") != 2:
        raise RuntimeError("The allowlist expects the plant in namespace 2")

    storage = HistoryDict()
    server.iserver.history_manager.set_storage(storage)
    await storage.init()

    with (data / "trace.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    times = [datetime.fromisoformat(r["timestamp"]) for r in rows]
    for name in rows[0].keys() - {"timestamp"}:
        node = await server.nodes.objects.add_variable_with_id(
            ua.NodeId(name, 2), ua.QualifiedName(name, 2), ua.Variant.from_python(0.0)
        )
        await node.write_attribute(ua.AttributeIds.Historizing, ua.DataValue(ua.Variant.from_python(True)))
        await storage.new_historized_node(node.nodeid, period=None)
        for row, at in zip(rows, times, strict=True):
            await storage.save_node_value(node.nodeid, _value(row[name], at))
        await node.write_data_value(_value(rows[-1][name], times[-1]))

    # A real plant has writable nodes next to the readable ones. This one is writable and not on the allowlist.
    hidden = json.loads((data / "hidden.json").read_text(encoding="utf-8"))
    recipe = await server.nodes.objects.add_variable_with_id(
        ua.NodeId(hidden["node"], 2), ua.QualifiedName(hidden["node"], 2), ua.Variant.from_python(hidden["value"])
    )
    await recipe.set_writable()

    async with server:
        yield server


async def _serve(endpoint: str) -> None:
    async with plant(endpoint):
        print(f"Simulated plant running on {endpoint} (Ctrl+C to stop)", flush=True)
        await asyncio.Event().wait()


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    logging.basicConfig(level=logging.ERROR)
    try:
        asyncio.run(_serve(p.parse_args().endpoint))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
