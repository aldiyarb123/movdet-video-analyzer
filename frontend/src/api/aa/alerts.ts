// Persistent alerts and history (DIP-60): GET /api/alerts, GET /api/alerts/{id}.
//
// Types follow docs/schemas/action-anticipation/alert.schema.json (copied to
// ./alert.schema.json; a test checks it is identical). `forecast` is the
// immutable first runtime-forecast record (time, issue time, score);
// `last_forecast`, `forecast_count` and `peak_score` are context only.
// A softmax score is not a verified probability or proof that an incident occurred.

import Ajv2020 from "ajv/dist/2020";
import { ApiError, isRecord, readJson, request } from "../http";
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
