import { McpServer } from "@modelcontextprotocol/server";
import * as z from "zod/v4";
import type { AuditLog } from "./audit.js";
import type { MesStore } from "./store.js";

const annotations = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false };

const line = z.string().min(1).max(50).optional().describe("Line name, e.g. 'L1'. Leave out for all lines");
const from = z.iso.datetime({ offset: true }).optional().describe("Inclusive start with time zone, e.g. 2026-01-15T09:00:00Z");
const to = z.iso.datetime({ offset: true }).optional().describe("Exclusive end with time zone");

const workOrder = z.object({
  id: z.string(),
  line: z.string(),
  product: z.string(),
  status: z.string(),
  started_at: z.string().nullable(),
  ended_at: z.string().nullable(),
  planned_qty: z.number(),
});

export function createServer(store: MesStore, audit: AuditLog): McpServer {
  const server = new McpServer(
    { name: "shopfloor-mes", version: "0.1.0" },
    { instructions: "Read-only MES exports: work orders, board inspections, downtime. All times are UTC." },
  );

  /** Every tool goes through here, so none can answer without an audit line. */
  const answer = <T extends Record<string, unknown>>(tool: string, args: unknown, run: () => T) => {
    const data = audit.call(tool, args, run);
    return { content: [{ type: "text" as const, text: JSON.stringify(data) }], structuredContent: data };
  };

  server.registerTool(
    "mes_list_work_orders",
    {
      title: "List work orders",
      description: "List work orders with line, product, status and times. Use mes_get_work_order_quality for the yield of one.",
      inputSchema: z.strictObject({
        line,
        status: z.enum(["planned", "running", "completed"]).optional(),
        limit: z.number().int().min(1).max(100).default(50),
        offset: z.number().int().min(0).default(0),
      }),
      outputSchema: z.object({ total: z.number(), work_orders: z.array(workOrder), next_offset: z.number().nullable() }),
      annotations,
    },
    async (args) =>
      answer("mes_list_work_orders", args, () => {
        const all = store.workOrders(args);
        const page = all.slice(args.offset, args.offset + args.limit);
        const next = args.offset + page.length;
        return { total: all.length, work_orders: page, next_offset: next < all.length ? next : null };
      }),
  );

  server.registerTool(
    "mes_get_work_order_quality",
    {
      title: "Get work order quality",
      description: "First-pass yield of one work order: boards inspected, passed and failed. Yield is null before the first inspection.",
      inputSchema: z.strictObject({ id: z.string().min(1).max(50).describe("Work order id, e.g. 'WO-1003'") }),
      outputSchema: workOrder.extend({
        inspected: z.number(),
        passed: z.number(),
        failed: z.number(),
        first_pass_yield_percent: z.number().nullable(),
      }),
      annotations,
    },
    async (args) => answer("mes_get_work_order_quality", args, () => store.quality(args.id)),
  );

  server.registerTool(
    "mes_get_defect_pareto",
    {
      title: "Get defect Pareto",
      description:
        "Rank failed boards by defect type, by the station that caused them, or by component position. " +
        "Start with group_by 'defect', then set 'defect' and group by 'position' to see where the largest one sits.",
      inputSchema: z.strictObject({
        group_by: z.enum(["defect", "station", "position"]).default("defect"),
        line,
        work_order: z.string().min(1).max(50).optional(),
        defect: z.string().min(1).max(50).optional().describe("Count only this defect, e.g. 'MISSING'"),
        from,
        to,
      }),
      outputSchema: z.object({
        group_by: z.string(),
        boards_inspected: z.number(),
        boards_failed: z.number(),
        groups: z.array(
          z.object({ key: z.string(), count: z.number(), share_percent: z.number().nullable(), cumulative_percent: z.number().nullable() }),
        ),
      }),
      annotations,
    },
    async (args) => answer("mes_get_defect_pareto", args, () => store.pareto(args.group_by, args)),
  );

  server.registerTool(
    "mes_list_downtime",
    {
      title: "List downtime",
      description: "Line stops that overlap a period, with station, reason, operator note and minutes.",
      inputSchema: z.strictObject({ line, from, to }),
      outputSchema: z.object({
        total_minutes: z.number(),
        events: z.array(
          z.object({
            line: z.string(),
            started_at: z.string(),
            ended_at: z.string(),
            station: z.string(),
            reason: z.string(),
            note: z.string(),
            minutes: z.number(),
          }),
        ),
      }),
      annotations,
    },
    async (args) => answer("mes_list_downtime", args, () => store.downtime(args)),
  );

  return server;
}
