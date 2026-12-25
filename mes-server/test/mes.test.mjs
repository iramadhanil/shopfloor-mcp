import assert from "node:assert/strict";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/client";
import { StdioClientTransport } from "@modelcontextprotocol/client/stdio";
import { AuditLog } from "../dist/audit.js";
import { MesStore } from "../dist/store.js";

const data = fileURLToPath(new URL("../../data/mes", import.meta.url));
const tmp = mkdtempSync(join(tmpdir(), "mes-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
const store = new MesStore(data);

test("yield matches a count made straight from the CSV", () => {
  const rows = readFileSync(join(data, "inspections.csv"), "utf8").split("\n").filter((l) => l.includes(",WO-1003,"));
  const passed = rows.filter((l) => l.includes(",pass,")).length;
  const q = store.quality("WO-1003");
  assert.deepEqual([q.inspected, q.passed], [rows.length, passed]);
  assert.equal(q.first_pass_yield_percent, Math.round((passed / rows.length) * 10000) / 100);
});

test("a work order without inspections has no yield, not 0 or 100", () => {
  assert.equal(store.quality("WO-2004").first_pass_yield_percent, null);
});

test("the Pareto is sorted, adds up, and respects the period in any time zone", () => {
  const all = store.pareto("defect", { line: "L1" });
  const counts = all.groups.map((g) => g.count);
  assert.deepEqual(counts, counts.toSorted((a, b) => b - a));
  assert.equal(counts.reduce((a, b) => a + b, 0), all.boards_failed);
  assert.equal(all.groups.at(-1).cumulative_percent, 100);
  const utc = store.pareto("defect", { from: "2026-01-15T09:30:00Z", to: "2026-01-15T10:30:00Z" });
  const jst = store.pareto("defect", { from: "2026-01-15T18:30:00+09:00", to: "2026-01-15T19:30:00+09:00" });
  assert.deepEqual(utc, jst);
  assert.ok(utc.boards_inspected > 0 && utc.boards_inspected < all.boards_inspected);
});

test("downtime counts stops that overlap the edge of the period", () => {
  const { events } = store.downtime({ line: "L1", from: "2026-01-15T10:55:00Z", to: "2026-01-15T11:31:00Z" });
  assert.deepEqual(events.map((e) => e.minutes), [12, 15]);
});

test("a bad row stops the server and names the file and row", () => {
  const dir = join(tmp, "bad");
  cpSync(data, dir, { recursive: true });
  const file = join(dir, "inspections.csv");
  const lines = readFileSync(file, "utf8").split("\n");
  lines[4] = lines[4].replace(",pass,", ",maybe,");
  writeFileSync(file, lines.join("\n"));
  assert.throws(() => new MesStore(dir), /inspections\.csv row 5/);
});

test("no audit line means no data", () => {
  let ran = false;
  const log = new AuditLog(join(tmp, "a", "log.jsonl"), "mes");
  rmSync(join(tmp, "a"), { recursive: true });
  assert.throws(() => log.call("t", {}, () => (ran = true)), /refused/);
  assert.equal(ran, false);
});

test("over stdio: every tool is read-only and wrong arguments are refused", async () => {
  const client = new Client({ name: "test", version: "1.0.0" });
  const entry = fileURLToPath(new URL("../dist/index.js", import.meta.url));
  await client.connect(
    new StdioClientTransport({ command: process.execPath, args: [entry], env: { ...process.env, SHOPFLOOR_AUDIT_DIR: join(tmp, "audit") } }),
  );
  const { tools } = await client.listTools();
  assert.equal(tools.length, 4);
  assert.ok(tools.every((t) => t.annotations?.readOnlyHint === true));
  const r = await client.callTool({ name: "mes_list_work_orders", arguments: { line: "L1", sql: "DROP TABLE" } });
  assert.equal(r.isError, true);
  await client.close();
});
