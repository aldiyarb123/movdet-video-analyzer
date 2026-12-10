// Persistent alerts and history (DIP-60): GET /api/alerts, GET /api/alerts/{id}.
//
// Types follow docs/schemas/action-anticipation/alert.schema.json (copied to
// ./alert.schema.json; a test checks it is identical). `forecast` is the
// immutable first runtime-forecast record (time, issue time, score);
// `last_forecast`, `forecast_count` and `peak_score` are context only.
// A softmax score is not a verified probability or proof that an incident occurred.

import Ajv2020 from "ajv/dist/2020";
import { API_BASE_URL, ApiError, isRecord, patchJson, readJson, request } from "../http";
import type { TargetClass } from "../jobs";
import alertSchema from "./alert.schema.json";
import { isValidRuntimeRecord, type ForecastAction, type ForecastRecord } from "./forecasts";

/** $defs/AlertSettings — opt-in persistent alerts and evidence clips. */
export interface AlertSettings {
  enabled: boolean;
  actions: ForecastAction[];
  object_classes: TargetClass[];
  min_score: number;
  grouping_window_s: number;
  save_clips: boolean;
  pre_roll_s: number;
  post_roll_s: number;
  max_clip_s: number;
}

/** Defaults of src/backend/alert_models.py AlertSettings. */
export const DEFAULT_ALERT_SETTINGS: AlertSettings = {
  enabled: false,
  actions: ["pickup", "handover"],
  object_classes: ["laptop", "backpack", "suitcase"],
  min_score: 0,
  grouping_window_s: 1,
  save_clips: true,
  pre_roll_s: 3,
  post_roll_s: 3,
  max_clip_s: 20,
};

export const ALERT_LIMITS = {
  min_score: [0, 1],
  grouping_window_s: [0.1, 5],
  pre_roll_s: [0, 10],
  post_roll_s: [0, 10],
  max_clip_s: [1, 30],
} as const;

export type ClipState = "pending" | "encoding" | "ready" | "partial" | "disabled" | "failed" | "interrupted" | "missing";

/** $defs/ClipInfo */
export interface ClipInfo {
  state: ClipState;
  url: string | null;
  error_code: string | null;
  requested_start_s: number;
  requested_end_s: number;
  start_s: number | null;
  end_s: number | null;
  pre_roll_complete: boolean;
  post_roll_complete: boolean;
  fps: number | null;
  frames: number;
  width: number | null;
  height: number | null;
  sample_timestamps_s: number[];
  gaps_s: number[][];
  codec: string | null;
}

export type ReviewStatus = "unreviewed" | "confirmed" | "rejected" | "uncertain";

/** $defs/Confirmation */
export interface Confirmation {
  status: ReviewStatus;
  revision: number;
  reviewed_at: string | null;
  reviewer: string | null;
  note: string | null;
}

/** AlertResource */
export interface AlertResource {
  id: string;
  source_kind: "file" | "camera";
  /** Job ID or camera session ID. */
  run_id: string;
  /** Observation namespace, e.g. "SESSION/connection-N" for cameras. */
  source_id: string;
  /** Immutable first forecast (runtime-forecast record, original issued_at). */
  forecast: ForecastRecord;
  last_forecast: ForecastRecord;
  forecast_count: number;
  /** Context only; filters and the card use the first forecast's score. */
  peak_score: number;
  policy_version: string;
  policy: AlertSettings;
  confirmation: Confirmation;
  review_history: Record<string, unknown>[];
  clip: ClipInfo;
  /** Storage times; never a substitute for forecast.issued_at. */
  created_at: string;
  updated_at: string;
}

export interface AlertPage {
  schema_version: "alerts-v1";
  alerts: AlertResource[];
  next_cursor: string | null;
}

/** Filters of GET /api/alerts and the exports; since/until refer to the first UTC issue time. */
export interface AlertFilters {
  source_kind?: "file" | "camera";
  run_id?: string;
  source_id?: string;
  action?: ForecastAction;
  object_class?: TargetClass;
  model_version?: string;
  min_score?: number;
  confirmation?: ReviewStatus;
  clip_state?: ClipState;
  /** ISO 8601 with a timezone. */
  since?: string;
  until?: string;
}

const ajv = new Ajv2020({ allErrors: false, strict: false, validateFormats: false });
const validateAlertSchema = ajv.compile(alertSchema);

/** True when the alert matches alert.schema.json and its forecasts match the runtime schema. */
export function isValidAlert(alert: unknown): alert is AlertResource {
  return (
    validateAlertSchema(alert) === true &&
    isRecord(alert) &&
    isValidRuntimeRecord(alert.forecast) &&
    isValidRuntimeRecord(alert.last_forecast)
  );
}

function asAlert(data: unknown): AlertResource {
  if (!isValidAlert(data)) {
    const error = validateAlertSchema.errors?.[0];
    const where = error ? ` (${error.instancePath || "/"} ${error.message ?? ""})` : "";
    throw new ApiError("invalid_response", `API returned an alert that does not match alert.schema.json${where}.`);
  }
  return data;
}

export function asAlertPage(data: unknown): AlertPage {
  if (!isRecord(data) || data.schema_version !== "alerts-v1" || !Array.isArray(data.alerts)) {
    throw new ApiError("invalid_response", "API returned an invalid alert page.");
  }
  const cursor = data.next_cursor;
  if (cursor !== null && typeof cursor !== "string") {
    throw new ApiError("invalid_response", "API returned an invalid next_cursor.");
  }
  return { schema_version: "alerts-v1", alerts: data.alerts.map(asAlert), next_cursor: cursor };
}

/** Query string for history/export requests; empty values are omitted. */
export function alertQuery(filters: AlertFilters, limit?: number, cursor?: string | null): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value === undefined || value === null || value === "") continue;
    params.set(key, String(value));
  }
  if (limit !== undefined) params.set("limit", String(limit));
  if (cursor) params.set("cursor", cursor);
  const text = params.toString();
  return text ? `?${text}` : "";
}

/** One history page, newest first issue time first. 422 for invalid bounds or cursor. */
export async function listAlerts(filters: AlertFilters = {}, limit = 50, cursor: string | null = null): Promise<AlertPage> {
  return asAlertPage(await readJson(await request(`/alerts${alertQuery(filters, limit, cursor)}`)));
}

/** 404 when the alert does not exist. */
export async function getAlert(alertId: string): Promise<AlertResource> {
  return asAlert(await readJson(await request(`/alerts/${encodeURIComponent(alertId)}`)));
}

// ---- DIP-62: review, clips and exports -------------------------------------

export interface ConfirmationUpdate {
  status: ReviewStatus;
  /** The confirmation.revision the reviewer saw; a stale value returns 409. */
  expected_revision: number;
  /** User-entered label, 1–80 characters; not an authenticated identity. */
  reviewer: string;
  note: string;
}

export const REVIEW_CONFLICT = "confirmation_revision_conflict";
export const STORAGE_UNAVAILABLE = "alert_storage_unavailable";

/** 409 with ApiError.code = confirmation_revision_conflict when the revision changed. */
export async function updateConfirmation(alertId: string, update: ConfirmationUpdate): Promise<AlertResource> {
  const response = await patchJson(`/alerts/${encodeURIComponent(alertId)}/confirmation`, update);
  return asAlert(await readJson(response));
}

/** URL for <video src>; the backend serves MP4 with Range support. */
export function alertClipUrl(alertId: string): string {
  return `${API_BASE_URL}/alerts/${encodeURIComponent(alertId)}/clip`;
}

export type ClipProbe =
  | { kind: "pending"; state: "pending" | "encoding"; retryAfterS: number }
  | { kind: "playable"; completeness: "ready" | "partial" }
  | { kind: "unavailable"; state: "disabled" | "failed" | "interrupted" | "missing"; code: string | null };

const UNAVAILABLE = ["disabled", "failed", "interrupted", "missing"] as const;

/**
 * Ask the clip endpoint for its state without downloading the video:
 * 202 pending/encoding (retry after 1 s), 200/206 ready/partial
 * (X-Clip-Completeness), 409 disabled/failed/interrupted, 404 missing.
 * A 404 without a clip code means the alert itself does not exist (thrown).
 */
export async function probeClip(alertId: string, signal?: AbortSignal): Promise<ClipProbe> {
  let response: Response;
  try {
    response = await request(`/alerts/${encodeURIComponent(alertId)}/clip`, { headers: { Range: "bytes=0-0" }, signal });
  } catch (error) {
    if (error instanceof ApiError && (error.status === 409 || error.status === 404) && error.code?.startsWith("clip_")) {
      const state = error.code.slice("clip_".length);
      const known = UNAVAILABLE.find((value) => value === state) ?? (error.status === 404 ? "missing" : "failed");
      return { kind: "unavailable", state: known, code: error.code };
    }
    throw error;
  }
  if (response.status === 202) {
    const data = await readJson(response);
    const detail = isRecord(data) && isRecord(data.detail) ? data.detail : {};
    const retry = Number(response.headers.get("Retry-After"));
    return {
      kind: "pending",
      state: detail.state === "encoding" ? "encoding" : "pending",
      retryAfterS: Number.isFinite(retry) && retry > 0 ? retry : 1,
    };
  }
  void response.body?.cancel();
  return { kind: "playable", completeness: response.headers.get("X-Clip-Completeness") === "partial" ? "partial" : "ready" };
}

export type ExportFormat = "json" | "csv";

export interface ExportPage {
  /** Raw page body (JSON envelope or CSV with its header row). */
  text: string;
  /** Alerts on this page. */
  count: number;
  nextCursor: string | null;
}

/** Count CSV records outside quoted fields (notes may contain line breaks). */
export function countCsvRecords(text: string): number {
  let records = 0;
  let quoted = false;
  let fieldChars = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === '"') quoted = !quoted;
    if (!quoted && c === "\n") {
      records++;
      fieldChars = false;
    } else if (c !== "\r") {
      fieldChars = true;
    }
  }
  if (fieldChars) records++;
  return Math.max(0, records - 1); // minus the header row
}

/** One bounded export page (limit 100) for the given filters and cursor. */
export async function exportAlertsPage(
  format: ExportFormat,
  filters: AlertFilters,
  cursor: string | null,
  signal?: AbortSignal
): Promise<ExportPage> {
  const response = await request(`/alerts/export.${format}${alertQuery(filters, 100, cursor)}`, { signal });
  const text = await response.text();
  if (format === "csv") {
    const next = response.headers.get("X-Next-Cursor");
    return { text, count: countCsvRecords(text), nextCursor: next ? next : null };
  }
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    throw new ApiError("invalid_response", "Export returned invalid JSON.");
  }
  const page = asAlertPage(data);
  return { text, count: page.alerts.length, nextCursor: page.next_cursor };
}

/** Merge JSON export pages into one alerts-v1 envelope. */
export function mergeJsonPages(pages: readonly string[]): string {
  const alerts = pages.flatMap((text) => asAlertPage(JSON.parse(text)).alerts);
  return `${JSON.stringify({ schema_version: "alerts-v1", alerts, next_cursor: null }, null, 2)}\n`;
}

/** Merge CSV export pages, keeping the header row of the first page only. */
export function mergeCsvPages(pages: readonly string[]): string {
  return pages
    .map((text, index) => {
      if (index === 0) return text;
      const end = text.indexOf("\n");
      return end === -1 ? "" : text.slice(end + 1);
    })
    .join("");
}

export const MAX_EXPORT_PAGES = 100;

export interface ExportProgress {
  pages: number;
  alerts: number;
}

export interface ExportResult {
  content: string;
  pages: number;
  alerts: number;
  /** True when MAX_EXPORT_PAGES was reached and more pages remain. */
  truncated: boolean;
}

/** Follow export cursors with unchanged filters; abort with the signal to cancel. */
export async function exportAllAlerts(
  format: ExportFormat,
  filters: AlertFilters,
  onProgress: (progress: ExportProgress) => void,
  signal?: AbortSignal,
  maxPages: number = MAX_EXPORT_PAGES
): Promise<ExportResult> {
  const pages: string[] = [];
  let alerts = 0;
  let cursor: string | null = null;
  do {
    if (signal?.aborted) throw new DOMException("Export cancelled", "AbortError");
    const page = await exportAlertsPage(format, filters, cursor, signal);
    pages.push(page.text);
    alerts += page.count;
    cursor = page.nextCursor;
    onProgress({ pages: pages.length, alerts });
  } while (cursor && pages.length < maxPages);
  return {
    content: format === "csv" ? mergeCsvPages(pages) : mergeJsonPages(pages),
    pages: pages.length,
    alerts,
    truncated: cursor !== null,
  };
}

/** Readable text for history/review/clip errors. */
export function describeAlertError(error: unknown): string {
  if (error instanceof DOMException && error.name === "AbortError") return "Cancelled.";
  if (!(error instanceof ApiError)) return error instanceof Error ? error.message : "Request failed.";
  if (error.kind === "network") return "The backend is unavailable. Check that the API is running.";
  if (error.code === STORAGE_UNAVAILABLE) return "Alert history storage is unavailable on the server (alert_storage_unavailable).";
  if (error.code === REVIEW_CONFLICT) return "The review was changed elsewhere (confirmation_revision_conflict).";
  if (error.status === 404) return "Alert not found.";
  if (error.status === 422) return `Invalid filter or cursor: ${error.message}`;
  return error.message;
}
