# Shop-Floor MCP Toolkit

[![CI](https://github.com/iramadhanil/shopfloor-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/iramadhanil/shopfloor-mcp/actions/workflows/ci.yml)

Two [Model Context Protocol](https://modelcontextprotocol.io) servers that let an LLM agent look at a production line without being able to touch it, and a harness that proves both.

- **`shopfloor-opcua`** (Python) reads machine signals over OPC UA: current values and history.
- **`shopfloor-mes`** (TypeScript) reads MES exports in CSV: work orders, board inspections, downtime.
- **`shopfloor-replay`** records an agent's tool calls against both servers and replays them in CI, so a change in any answer fails the build.

All data is simulated by [`data/generate.py`](data/generate.py). No real factory, machine or product is in this repository.

## Why

An engineer who asks "why did this work order lose yield?" needs the MES and the machine at the same time. An agent can join them, but a plant will only allow it if three questions have good answers:

| Question from plant IT | Answer here |
|---|---|
| Can it change anything? | No write path exists. The OPC UA gateway has a read and a history function, nothing else. The simulator has a writable recipe setting next to the signals, and every harness run checks that it did not change. |
| What can it see? | Only signals named in an allowlist file. The agent asks by name and never sends a node id. |
| What did it do? | Every call that reaches a tool is logged before it runs and again with its outcome. If the log cannot be written, the call is refused. |

## Example

> Why did work order WO-1003 lose yield, and what fixed it?

The recorded calls ([cassette](harness/cassettes/why_did_wo_1003_lose_yield.json)) give these facts:

1. WO-1003 passed 90.83% of boards. WO-1001, the same product earlier that day, passed 98.5%.
2. 31 of its 44 failed boards have a MISSING part, all 31 at position C21.
3. Vacuum on nozzle 7 left its normal range at 10:03 UTC. Nozzle 8 on the same head never did.
4. Mispicks went out of range at 09:36, before the vacuum limit was crossed: the limit is too loose to warn in time.
5. The first stop reseated the feeder and mispicks came back. The second cleaned nozzle 7, and WO-1004 passed 98.81%.

These steps were written by hand as a scenario. They show what the tools can answer, not how well a given model finds the path.

## Run it

Needs Python 3.12+ and Node.js 22+.

```bash
cd mes-server && npm ci && npm run build && cd ..
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e "python[dev]"
shopfloor-replay replay
```

To use it from an agent, start the simulated plant in one terminal:

```bash
shopfloor-plant-sim
```

and add both servers to the MCP client's configuration, with full paths:

```json
{
  "mcpServers": {
    "shopfloor-opcua": {
      "command": "/path/to/shopfloor-mcp/.venv/bin/shopfloor-opcua-mcp",
      "env": { "SHOPFLOOR_AUDIT_DIR": "/path/to/audit" }
    },
    "shopfloor-mes": {
      "command": "node",
      "args": ["/path/to/shopfloor-mcp/mes-server/dist/index.js"],
      "env": { "SHOPFLOOR_AUDIT_DIR": "/path/to/audit" }
    }
  }
}
```

| Variable | Used by | Default |
|---|---|---|
| `OPCUA_ENDPOINT` | opcua | the simulator, `opc.tcp://127.0.0.1:48400/shopfloor` |
| `OPCUA_ALLOWLIST` | opcua | `data/signals/allowlist.json` |
| `MES_EXPORT_DIR` | mes | `data/mes` |
| `SHOPFLOOR_AUDIT_DIR` | both | `audit` in the working directory |

## Tools

| Tool | Answers |
|---|---|
| `opcua_list_signals` | Which signals can I read, in what unit, and what is normal? |
| `opcua_read_signals` | What are the values now, and are they in range? |
| `opcua_get_signal_history` | When did this signal start to drift? (min, mean, max per time slice) |
| `mes_list_work_orders` | What ran on this line, and when? |
| `mes_get_work_order_quality` | What was the first-pass yield? |
| `mes_get_defect_pareto` | Which defect, station or component position dominates? |
| `mes_list_downtime` | When did the line stop, and what did the operator note? |

## Design decisions

- **Summaries, not raw data.** History comes back as time slices with the moment the signal first left its range. Hundreds of raw samples would fill the model's context and it would have to do the arithmetic.
- **Fail loudly.** One bad CSV row stops the MES server and names the file and row. A skipped row would become a wrong yield figure. A signal with bad quality is returned as `null`, never as its last number.
- **Errors are written for the agent.** They say what to call next. Unexpected errors in the OPC UA server stay generic for the agent and are detailed in the audit log.
- **A hash chain in the audit log.** Each line holds the SHA-256 of the line before it, in the same format from both languages. `shopfloor-replay verify audit/*.jsonl` finds an edited or deleted line.
- **A deterministic plant.** The simulator serves one recorded shift with its original timestamps, so two runs give the same bytes.

## Limits

- The simulator has no security, and the gateway connects anonymously. A real plant needs an encrypted OPC UA connection and a read-only account on the server: this code not writing is one layer, not the only one.
- The audit chain cannot protect its newest line, and someone who can rewrite the whole file can rebuild it. Ship the log elsewhere if that matters.
- Calls refused by the input schema never reach a tool, so they are not in the audit log.
- The servers use stdio and have no user accounts. Whoever starts the process has its access.
- MES data is read once at start-up. Restart the server for a new export.

## Layout

```
data/          simulated shift and its generator
python/        OPC UA server, plant simulator, replay harness, tests
mes-server/    MES server in TypeScript, tests
harness/       scenarios (questions with tool calls) and their recorded answers
```

MIT licence.
