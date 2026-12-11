// Display helpers for alerts. Every time and score shown for an alert comes from
// its immutable first forecast; last_forecast / peak_score are labelled context.

import type { AlertResource, ClipState, ReviewStatus } from "../../api/aa/alerts";
import type { ForecastRecord } from "../../api/aa/forecasts";
import { expectationText } from "../aa/forecastHighlights";

export function actionText(forecast: ForecastRecord): string {
  return forecast.action === "pickup" || forecast.action === "handover"
    ? expectationText(forecast.action, forecast.horizon_s)
    : `${String(forecast.action)} in ${forecast.horizon_s} s`;
}

/** "10 Dec 2026, 15:00:00 (UTC+05:00) · 10:00:00 UTC" */
export function localAndUtc(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const local = date.toLocaleString(undefined, {
    day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  });
  return `${local} · ${date.toISOString().slice(11, 19)} UTC`;
}

export function participants(forecast: ForecastRecord): string {
  return forecast.person_ids.map((id) => `#${id}`).join(", ") || "—";
}

/** The values of the first issue, exactly as stored; used by the log and the detail view. */
export function firstIssue(alert: AlertResource) {
  const f = alert.forecast;
  return {
    issuedAt: f.issued_at,
    observationTimeS: f.observation_time_s,
    frameId: f.frame_id,
    score: f.score,
    threshold: f.threshold,
    horizonS: f.horizon_s,
  };
}

export const REVIEW_TEXT: Record<ReviewStatus, string> = {
  unreviewed: "Unreviewed",
  confirmed: "Confirmed",
  rejected: "Rejected",
  uncertain: "Uncertain",
};

export const CLIP_TEXT: Record<ClipState, string> = {
  pending: "Clip collecting",
  encoding: "Clip encoding",
  ready: "Clip ready",
  partial: "Clip partial",
  disabled: "No clip (recording off)",
  failed: "Clip failed",
  interrupted: "Clip interrupted",
  missing: "Clip missing",
};
