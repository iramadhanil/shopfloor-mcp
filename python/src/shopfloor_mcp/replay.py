"""Record and replay agent tool calls against both MCP servers, over stdio, exactly as an agent client starts them.

  shopfloor-replay record            run every scenario and save the answers as cassettes
  shopfloor-replay replay            run them again and fail on any difference
  shopfloor-replay verify LOG...     check the hash chain of audit logs

A scenario is a question plus the tool calls that answer it. Each run also checks the promises in the README: every
tool declares itself read-only, every call left its audit lines, and the plant's writable setting did not change.
"""

import argparse
import asyncio
import difflib
import json
import logging
import os
import shutil
import socket
import sys
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

from asyncua import ua
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from .audit import AuditError, verify
from .plant_sim import plant

ROOT = Path(__file__).resolve().parents[3]
SCENARIOS, CASSETTES = ROOT / "harness" / "scenarios", ROOT / "harness" / "cassettes"


class HarnessError(RuntimeError):
    """A promise was broken or a replay differed."""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _servers(endpoint: str, audit_dir: Path, data: Path) -> dict[str, StdioServerParameters]:
    node, entry = shutil.which("node"), ROOT / "mes-server" / "dist" / "index.js"
    if not node or not entry.exists():
        raise HarnessError(
            "The MES server is not built. Install Node.js 22 or newer, then: cd mes-server && npm ci && npm run build"
        )
    env = os.environ | {
        "SHOPFLOOR_AUDIT_DIR": str(audit_dir),
        "OPCUA_ENDPOINT": endpoint,
        "OPCUA_ALLOWLIST": str(data / "signals" / "allowlist.json"),
        "MES_EXPORT_DIR": str(data / "mes"),
    }
    return {
        "opcua": StdioServerParameters(command=sys.executable, args=["-m", "shopfloor_mcp.opcua_server"], env=env),
        "mes": StdioServerParameters(command=node, args=[str(entry)], env=env),
    }


async def run_scenario(scenario: dict, data: Path = ROOT / "data") -> dict:
    """Run one scenario on fresh servers and return its cassette."""
    endpoint = f"opc.tcp://127.0.0.1:{_free_port()}/shopfloor"
    with tempfile.TemporaryDirectory() as tmp:
        async with plant(endpoint, data / "signals") as sim, AsyncExitStack() as stack:
            clients = {
                name: await stack.enter_async_context(Client(params))
                for name, params in _servers(endpoint, Path(tmp), data).items()
            }
            for name, client in clients.items():
                for tool in (await client.list_tools()).tools:
                    if not (tool.annotations and tool.annotations.read_only_hint):
                        raise HarnessError(f"{name}: tool {tool.name} is not declared read-only")

            hidden = json.loads((data / "signals" / "hidden.json").read_text(encoding="utf-8"))
            setting = sim.get_node(ua.NodeId(hidden["node"], 2))
            before = await setting.read_value()
            steps = []
            for step in scenario["steps"]:
                r = await clients[step["server"]].call_tool(step["tool"], step["args"])
                answer = {"error": r.content[0].text} if r.is_error else {"result": r.structured_content}
                steps.append(step | answer)
            if await setting.read_value() != before:
                raise HarnessError("A read-only run changed a machine setting")

        for name in clients:
            log, calls = Path(tmp) / f"{name}.jsonl", sum(s["server"] == name for s in steps)
            lines = verify(log) if log.exists() else 0
            if lines != 2 * calls:  # one line for the request, one for the outcome
                raise HarnessError(f"{name}: {calls} calls left {lines} audit lines instead of {2 * calls}")
    return {"question": scenario["question"], "steps": steps}


def _dump(cassette: dict) -> str:
    return json.dumps(cassette, indent=2, ensure_ascii=False) + "\n"


def record(path: Path, data: Path = ROOT / "data") -> None:
    cassette = asyncio.run(run_scenario(json.loads(path.read_text(encoding="utf-8")), data))
    CASSETTES.mkdir(exist_ok=True)
    (CASSETTES / path.name).write_text(_dump(cassette), encoding="utf-8", newline="\n")


def replay(path: Path, data: Path = ROOT / "data") -> None:
    saved = CASSETTES / path.name
    if not saved.exists():
        raise HarnessError(f"{path.stem} has no cassette yet. Run: shopfloor-replay record")
    want = saved.read_text(encoding="utf-8")
    got = _dump(asyncio.run(run_scenario(json.loads(path.read_text(encoding="utf-8")), data)))
    if got != want:
        diff = difflib.unified_diff(want.splitlines(), got.splitlines(), "recorded", "now", lineterm="", n=2)
        raise HarnessError(f"{path.stem} differs from its recording:\n" + "\n".join(list(diff)[:60]))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["record", "replay", "verify"])
    p.add_argument("logs", nargs="*", type=Path, help="audit logs, for verify")
    a = p.parse_args()
    logging.basicConfig(level=logging.ERROR)
    failed = False
    if a.action == "verify" and not a.logs:
        p.error("verify needs at least one log file")
    for item in a.logs if a.action == "verify" else sorted(SCENARIOS.glob("*.json")):
        try:
            if a.action == "verify":
                print(f"OK    {item}: {verify(item)} lines, chain intact")
            else:
                {"record": record, "replay": replay}[a.action](item)
                print(f"OK    {a.action} {item.stem}")
        except (HarnessError, AuditError, OSError) as e:
            failed = True
            print(f"FAIL  {e}")
    sys.exit(failed)


if __name__ == "__main__":
    main()
