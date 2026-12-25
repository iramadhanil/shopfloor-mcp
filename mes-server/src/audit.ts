/**
 * Append-only audit log, same format as python/src/shopfloor_mcp/audit.py: one JSON line per event, each carrying the
 * SHA-256 of the line before it. `shopfloor-replay verify` checks both servers' logs. Limits are described there.
 */
import { createHash } from "node:crypto";
import { appendFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { dirname } from "node:path";

const GENESIS = "0".repeat(64);
const digest = (line: string) => createHash("sha256").update(line, "utf8").digest("hex");

export class AuditLog {
  readonly #path: string;
  readonly #server: string;
  #prev: string;

  constructor(path: string, server: string) {
    this.#path = path;
    this.#server = server;
    mkdirSync(dirname(path), { recursive: true });
    const lines = existsSync(path) ? readFileSync(path, "utf8").split("\n").filter(Boolean) : [];
    this.#prev = lines.length ? digest(lines.at(-1)!) : GENESIS;
  }

  write(entry: Record<string, unknown>): void {
    const line = JSON.stringify({ prev: this.#prev, ts: new Date().toISOString(), server: this.#server, ...entry });
    try {
      appendFileSync(this.#path, line + "\n", "utf8");
    } catch (cause) {
      throw new Error(`Audit log ${this.#path} is not writable, so the call was refused.`, { cause });
    }
    this.#prev = digest(line);
  }

  /** Log the request first, run it, then log the outcome. No log line, no data. */
  call<T>(tool: string, args: unknown, run: () => T): T {
    this.write({ event: "call", tool, args });
    const t0 = performance.now();
    const ms = () => Math.round(performance.now() - t0);
    let result: T;
    try {
      result = run();
    } catch (error) {
      this.write({ event: "error", tool, error: error instanceof Error ? error.message : String(error), ms: ms() });
      throw error;
    }
    this.write({ event: "ok", tool, ms: ms() });
    return result;
  }
}
