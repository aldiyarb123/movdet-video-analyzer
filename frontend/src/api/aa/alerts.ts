// Forecast alerts (DIP-61).
//
// Alerts are mocked until DIP-60 (alerts/history API); the shape is derived from
// runtime-forecast fields only (docs/schemas/action-anticipation/runtime-forecast.schema.json).
// Fields marked MOCK-ONLY exist only in this frontend mock. Everything about
// alerts — type, derivation, deduplication, expiry and storage — is kept in
// this file behind ALERTS_SOURCE, so DIP-60 replaces only this module.
//
// Rules: only state=forecast creates or refreshes an alert (below_threshold,
// no_event, insufficient_data and expired never do). Repeated forecasts for the
// same source + object + people + action inside the active window refresh one
// alert instead of creating new cards. An alert ends when source time passes
// horizon_end_time_s (or, live, when remaining_horizon_s elapses locally); it
// is never turned into "the action happened".

import type { HorizonS } from "../jobs";
import type { ForecastAction, ForecastRecord } from "./forecasts";

// "api" is reserved for DIP-60; only the mock is implemented.
type AlertsSource = "mock" | "api";
const ALERTS_SOURCE = "mock" as AlertsSource;

export interface ForecastAlert {
  // Derived from runtime-forecast records:
  /** Observation namespace: job ID, or "SESSION/connection-N" for cameras. */
  source_id: string;
  action: ForecastAction;
  object_id: number;
  person_ids: number[];
  object_class: string;
  model_version: string;
  horizons_s: HorizonS[];
  /** Score and threshold of the latest refreshing record; a softmax score, not a probability. */
  score: number;
  threshold: number;
  score_kind: ForecastRecord["score_kind"];
  first_forecast_id: string;
  first_frame_id: number;
  first_observation_time_s: number;
  first_issued_at: string;
  last_forecast_id: string;
  last_frame_id: number;
  last_observation_time_s: number;
  last_issued_at: string;
  /** Upper edge of the active window in source time (max over refreshing records). */
  horizon_end_time_s: number;

  // MOCK-ONLY (until DIP-60):
  /** MOCK-ONLY: stable local ID (key + first forecast_id). */
  alert_id: string;
  /** MOCK-ONLY: forecasts that refreshed this alert after the first one. */
  repeats: number;
  /** MOCK-ONLY: active while the window is open, then expired. */
  status: "active" | "expired";
}

export function alertKey(record: Pick<ForecastRecord, "source_id" | "object_id" | "person_ids" | "action">): string {
  const persons = [...record.person_ids].sort((a, b) => a - b).join("-");
  return `${record.source_id}|${record.object_id}|${persons}|${record.action}`;
}

function isAlerting(record: ForecastRecord): record is ForecastRecord & { action: ForecastAction; score: number; threshold: number } {
  return (
    record.state === "forecast" &&
    (record.action === "pickup" || record.action === "handover") &&
    record.score !== null &&
    record.threshold !== null
  );
}

function newAlert(record: ForecastRecord & { action: ForecastAction; score: number; threshold: number }): ForecastAlert {
  return {
    source_id: record.source_id,
    action: record.action,
    object_id: record.object_id,
    person_ids: [...record.person_ids].sort((a, b) => a - b),
    object_class: record.object_class,
    model_version: record.model_version,
    horizons_s: [record.horizon_s],
    score: record.score,
    threshold: record.threshold,
    score_kind: record.score_kind,
    first_forecast_id: record.forecast_id,
    first_frame_id: record.frame_id,
    first_observation_time_s: record.observation_time_s,
    first_issued_at: record.issued_at,
    last_forecast_id: record.forecast_id,
    last_frame_id: record.frame_id,
    last_observation_time_s: record.observation_time_s,
    last_issued_at: record.issued_at,
    horizon_end_time_s: record.horizon_end_time_s,
    alert_id: `${alertKey(record)}|${record.forecast_id}`,
    repeats: 0,
    status: "active",
  };
}

function refresh(alert: ForecastAlert, record: ForecastRecord & { score: number; threshold: number }): ForecastAlert {
  const sameFrame = record.frame_id === alert.last_frame_id;
  const horizons = alert.horizons_s.includes(record.horizon_s)
    ? alert.horizons_s
    : [...alert.horizons_s, record.horizon_s].sort((a, b) => a - b);
  return {
    ...alert,
    horizons_s: horizons,
    score: record.score,
    threshold: record.threshold,
    model_version: record.model_version,
    last_forecast_id: record.forecast_id,
    last_frame_id: record.frame_id,
    last_observation_time_s: record.observation_time_s,
    last_issued_at: record.issued_at,
    horizon_end_time_s: Math.max(alert.horizon_end_time_s, record.horizon_end_time_s),
    // Several horizons of one frame are one observation, not repeats.
    repeats: sameFrame ? alert.repeats : alert.repeats + 1,
  };
}

/**
 * Tracks alerts from a stream of forecast records (live camera or replay).
 * Pure in-memory state; persistence is a separate call (saveAlerts).
 */
export class AlertTracker {
  private active = new Map<string, ForecastAlert>();
  /** Live only: local performance.now() deadline from remaining_horizon_s. */
  private deadlines = new Map<string, number>();

  /** Feed records in observation order (call expire() for that time first). Returns alerts created or refreshed. */
  ingest(records: readonly ForecastRecord[], now: number | null = null): ForecastAlert[] {
    const changed = new Map<string, ForecastAlert>();
    for (const record of records) {
      if (!isAlerting(record)) continue;
      const key = alertKey(record);
      const current = this.active.get(key);
      const refreshing = current !== undefined && record.observation_time_s <= current.horizon_end_time_s;
      const next = refreshing ? refresh(current, record) : newAlert(record);
      this.active.set(key, next);
      changed.set(key, next);
      if (now !== null && record.remaining_horizon_s !== null) {
        const deadline = now + record.remaining_horizon_s * 1000;
        const previous = refreshing ? (this.deadlines.get(key) ?? 0) : 0;
        this.deadlines.set(key, Math.max(deadline, previous));
      }
    }
    return [...changed.values()];
  }

  /** End alerts whose window closed by source time or local live deadline. Returns them. */
  expire(sourceTime: number, now: number | null = null): ForecastAlert[] {
    const ended: ForecastAlert[] = [];
    for (const [key, alert] of this.active) {
      const deadline = this.deadlines.get(key);
      const late = now !== null && deadline !== undefined && now > deadline;
      if (sourceTime > alert.horizon_end_time_s || late) {
        this.active.delete(key);
        this.deadlines.delete(key);
        ended.push({ ...alert, status: "expired" });
      }
    }
    return ended;
  }

  /** Drop everything (connection change, stop). Returns the dropped alerts as expired. */
  clear(): ForecastAlert[] {
    const ended = [...this.active.values()].map((alert) => ({ ...alert, status: "expired" as const }));
    this.active.clear();
    this.deadlines.clear();
    return ended;
  }

  list(): ForecastAlert[] {
    return [...this.active.values()].sort((a, b) => a.first_observation_time_s - b.first_observation_time_s);
  }
}

/**
 * Alerts active at source time `t` of a recording, using only records observed
 * at or before `t` (seeking never reveals later forecasts).
 */
export function alertsAt(records: readonly ForecastRecord[], t: number): ForecastAlert[] {
  const tracker = new AlertTracker();
  for (const record of records) {
    if (record.observation_time_s > t) break;
    tracker.expire(record.observation_time_s);
    tracker.ingest([record]);
  }
  tracker.expire(t);
  return tracker.list();
}

/** All alert episodes of a finished recording (each ends expired). */
export function alertEpisodes(records: readonly ForecastRecord[]): ForecastAlert[] {
  const tracker = new AlertTracker();
  const episodes: ForecastAlert[] = [];
  for (const record of records) {
    episodes.push(...tracker.expire(record.observation_time_s));
    tracker.ingest([record]);
  }
  episodes.push(...tracker.clear());
  return episodes.sort((a, b) => a.first_observation_time_s - b.first_observation_time_s);
}

// ---- Storage (MOCK-ONLY: localStorage until DIP-60) -----------------------

const STORAGE_KEY = "motionscope.alerts.mock";
const MAX_STORED = 500;

function readStore(): ForecastAlert[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "[]");
    return Array.isArray(raw) ? (raw as ForecastAlert[]) : [];
  } catch {
    return [];
  }
}

function requireMock(): void {
  if (ALERTS_SOURCE !== "mock") throw new Error("Only the mock alert store is available until DIP-60.");
}

/** Insert or update alerts by alert_id. */
export async function saveAlerts(alerts: readonly ForecastAlert[]): Promise<void> {
  requireMock();
  if (alerts.length === 0) return;
  const byId = new Map(readStore().map((alert) => [alert.alert_id, alert]));
  for (const alert of alerts) byId.set(alert.alert_id, alert);
  const all = [...byId.values()]
    .sort((a, b) => b.last_issued_at.localeCompare(a.last_issued_at))
    .slice(0, MAX_STORED);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(all));
  } catch {
    // Storage full or disabled: alerts stay visible but are not kept.
  }
}

export interface AlertQuery {
  /** Prefix of source_id (a job ID or a camera session ID). */
  source?: string;
  action?: ForecastAction;
}

/** Stored alerts, newest first. */
export async function listAlerts(query: AlertQuery = {}): Promise<ForecastAlert[]> {
  requireMock();
  return readStore()
    .filter((alert) => (query.source ? alert.source_id.startsWith(query.source) : true))
    .filter((alert) => (query.action ? alert.action === query.action : true));
}
