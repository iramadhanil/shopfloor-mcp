#!/usr/bin/env node
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { serveStdio } from "@modelcontextprotocol/server/stdio";
import { AuditLog } from "./audit.js";
import { createServer } from "./server.js";
import { MesStore } from "./store.js";

const dataDir = process.env.MES_EXPORT_DIR ?? fileURLToPath(new URL("../../data/mes", import.meta.url));
const store = new MesStore(dataDir);
const audit = new AuditLog(join(process.env.SHOPFLOOR_AUDIT_DIR ?? "audit", "mes.jsonl"), "mes");

serveStdio(() => createServer(store, audit)); // stdout carries the protocol; log to stderr only
