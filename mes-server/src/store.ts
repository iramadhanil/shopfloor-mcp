/**
 * MES exports loaded from CSV and checked row by row at start-up. Read-only by construction: files are opened for
 * reading once, and nothing in this module writes. A bad row stops the server with its file and line, because a
 * silently skipped row would become a wrong yield figure in someone's report.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { parse } from "csv-parse/sync";
import * as z from "zod/v4";

const time = z.iso.datetime();
const optionalTime = z.union([time, z.literal("").transform(() => null)]);
const optionalText = z.string().transform((s) => s || null);

const WorkOrderRow = z.strictObject({
  id: z.string().min(1),
  line: z.string().min(1),
  product: z.string().min(1),
  status: z.enum(["planned", "running", "completed"]),
  started_at: optionalTime,
  ended_at: optionalTime,
  planned_qty: z.coerce.number().int().positive(),
});
const InspectionRow = z
  .strictObject({
    board_id: z.string().min(1),
    work_order: z.string().min(1),
    inspected_at: time,
    result: z.enum(["pass", "fail"]),
    defect: optionalText,
    station: optionalText,
    position: optionalText,
  })
  .refine((r) => (r.result === "fail") === (r.defect !== null), "a failed board needs a defect, a passed one has none");
const DowntimeRow = z.strictObject({
  line: z.string().min(1),
  started_at: time,
  ended_at: time,
  station: z.string().min(1),
  reason: z.string().min(1),
  note: z.string(),
});

export type WorkOrder = z.infer<typeof WorkOrderRow>;
export type Inspection = z.infer<typeof InspectionRow>;
export type Downtime = z.infer<typeof DowntimeRow>;

export interface Period {
  from?: string | undefined;
  to?: string | undefined;
}

function load<T>(dir: string, file: string, schema: z.ZodType<T>): T[] {
  const rows: unknown[] = parse(readFileSync(join(dir, file), "utf8"), { columns: true, bom: true, skip_empty_lines: true });
  return rows.map((row, i) => {
    const r = schema.safeParse(row);
    if (!r.success) throw new Error(`${file} row ${i + 2}: ${z.prettifyError(r.error)}`);
    return r.data;
  });
}

const ms = (t: string) => Date.parse(t);
const inPeriod = (t: string, { from, to }: Period) => (!from || ms(t) >= ms(from)) && (!to || ms(t) < ms(to));
const percent = (part: number, whole: number) => (whole ? Math.round((part / whole) * 10000) / 100 : null);

export class MesStore {
  readonly #orders: WorkOrder[];
  readonly #inspections: Inspection[];
  readonly #downtime: Downtime[];
  readonly #lineOf: Map<string, string>;

  constructor(dir: string) {
    this.#orders = load(dir, "work_orders.csv", WorkOrderRow);
    this.#inspections = load(dir, "inspections.csv", InspectionRow);
    this.#downtime = load(dir, "downtime.csv", DowntimeRow);
    this.#lineOf = new Map(this.#orders.map((o) => [o.id, o.line]));
    const orphan = this.#inspections.find((r) => !this.#lineOf.has(r.work_order));
    if (orphan) throw new Error(`inspections.csv: board ${orphan.board_id} belongs to unknown work order ${orphan.work_order}`);
  }

  workOrders(filter: { line?: string | undefined; status?: string | undefined }): WorkOrder[] {
    return this.#orders.filter((o) => (!filter.line || o.line === filter.line) && (!filter.status || o.status === filter.status));
  }

  quality(id: string) {
    const order = this.#orders.find((o) => o.id === id);
    if (!order) throw new Error(`Unknown work order '${id}'. Call mes_list_work_orders for valid ids.`);
    const boards = this.#inspections.filter((r) => r.work_order === id);
    const passed = boards.filter((r) => r.result === "pass").length;
    return { ...order, inspected: boards.length, passed, failed: boards.length - passed, first_pass_yield_percent: percent(passed, boards.length) };
  }

  pareto(groupBy: "defect" | "station" | "position", filter: Period & { line?: string | undefined; work_order?: string | undefined; defect?: string | undefined }) {
    if (filter.work_order) this.quality(filter.work_order); // unknown id: say so instead of returning "no defects"
    const boards = this.#inspections.filter(
      (r) =>
        (!filter.line || this.#lineOf.get(r.work_order) === filter.line) &&
        (!filter.work_order || r.work_order === filter.work_order) &&
        inPeriod(r.inspected_at, filter),
    );
    const failed = boards.filter((r) => r.result === "fail" && (!filter.defect || r.defect === filter.defect));
    const counts = new Map<string, number>();
    for (const r of failed) counts.set(r[groupBy] ?? "UNKNOWN", (counts.get(r[groupBy] ?? "UNKNOWN") ?? 0) + 1);
    let running = 0;
    const groups = [...counts]
      .sort(([a, x], [b, y]) => y - x || a.localeCompare(b))
      .map(([key, count]) => {
        running += count;
        return { key, count, share_percent: percent(count, failed.length), cumulative_percent: percent(running, failed.length) };
      });
    return { group_by: groupBy, boards_inspected: boards.length, boards_failed: failed.length, groups };
  }

  /** Stops that overlap the period, with their full length. */
  downtime(filter: Period & { line?: string | undefined }) {
    const events = this.#downtime
      .filter(
        (d) =>
          (!filter.line || d.line === filter.line) &&
          (!filter.from || ms(d.ended_at) > ms(filter.from)) &&
          (!filter.to || ms(d.started_at) < ms(filter.to)),
      )
      .map((d) => ({ ...d, minutes: (ms(d.ended_at) - ms(d.started_at)) / 60_000 }));
    return { total_minutes: events.reduce((sum, d) => sum + d.minutes, 0), events };
  }
}
