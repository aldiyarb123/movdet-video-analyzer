// Alert log filters <-> URL query (DIP-62). Filters live in the hash query so
// they survive a page reload and can be shared. since/until refer to the first
// UTC issue time and are always sent with an explicit timezone offset.

import type { AlertFilters, ClipState, ReviewStatus } from "../../api/aa/alerts";
import type { ForecastAction } from "../../api/aa/forecasts";
import type { TargetClass } from "../../api/jobs";

export const SOURCE_KINDS = ["file", "camera"] as const;
export const ACTIONS: readonly ForecastAction[] = ["pickup", "handover"];
export const OBJECT_CLASSES: readonly TargetClass[] = ["laptop", "backpack", "suitcase"];
export const REVIEW_STATUSES: readonly ReviewStatus[] = ["unreviewed", "confirmed", "rejected", "uncertain"];
export const CLIP_STATES: readonly ClipState[] = [
  "pending", "encoding", "ready", "partial", "disabled", "failed", "interrupted", "missing",
];

const TEXT_KEYS = ["run_id", "source_id", "model_version", "since", "until"] as const;

function pick<T extends string>(value: string | null, allowed: readonly T[]): T | undefined {
  return allowed.find((item) => item === value);
}

/** Filters from a query string; unknown or invalid values are dropped. */
export function filtersFromQuery(query: string): AlertFilters {
  const params = new URLSearchParams(query.startsWith("?") ? query.slice(1) : query);
  const filters: AlertFilters = {
    source_kind: pick(params.get("source_kind"), SOURCE_KINDS),
    action: pick(params.get("action"), ACTIONS),
    object_class: pick(params.get("object_class"), OBJECT_CLASSES),
    confirmation: pick(params.get("confirmation"), REVIEW_STATUSES),
    clip_state: pick(params.get("clip_state"), CLIP_STATES),
  };
  for (const key of TEXT_KEYS) {
    const value = params.get(key)?.trim();
    if (value) filters[key] = value;
  }
  const score = params.get("min_score");
  if (score !== null && score.trim() !== "" && Number.isFinite(Number(score))) filters.min_score = Number(score);
  return clean(filters);
}

function clean(filters: AlertFilters): AlertFilters {
  return Object.fromEntries(
    Object.entries(filters).filter(([, value]) => value !== undefined && value !== "")
  ) as AlertFilters;
}

/** Stable query string (fixed key order) for the URL. */
export function queryFromFilters(filters: AlertFilters): string {
  const order: (keyof AlertFilters)[] = [
    "source_kind", "run_id", "source_id", "action", "object_class", "model_version",
    "min_score", "confirmation", "clip_state", "since", "until",
  ];
  const params = new URLSearchParams();
  for (const key of order) {
    const value = filters[key];
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  return params.toString();
}

/** "UTC+05:00" for an offset east of UTC in minutes. */
export function timezoneLabel(offsetMinutes: number): string {
  const sign = offsetMinutes >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMinutes);
  return `UTC${sign}${String(Math.floor(abs / 60)).padStart(2, "0")}:${String(abs % 60).padStart(2, "0")}`;
}

/** Browser offset east of UTC in minutes (Date#getTimezoneOffset is west-positive). */
export function browserOffsetMinutes(date: Date = new Date()): number {
  return -date.getTimezoneOffset();
}

/** "2026-12-10T09:30" (datetime-local) + offset -> "2026-12-10T09:30:00+05:00". */
export function localInputToIso(value: string, offsetMinutes: number): string | null {
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(value);
  if (!match) return null;
  return `${match[1]}T${match[2]}:${match[3]}:${match[4] ?? "00"}${timezoneLabel(offsetMinutes).slice(3)}`;
}

/** ISO with any offset -> datetime-local value in the given offset. */
export function isoToLocalInput(iso: string, offsetMinutes: number): string {
  const time = Date.parse(iso);
  if (Number.isNaN(time)) return "";
  return new Date(time + offsetMinutes * 60_000).toISOString().slice(0, 16);
}

/** Client checks before sending; the backend still validates (422). */
export function checkFilters(filters: AlertFilters): string[] {
  const errors: string[] = [];
  const hasZone = (value: string) => /(Z|[+-]\d{2}:\d{2})$/.test(value);
  for (const key of ["since", "until"] as const) {
    const value = filters[key];
    if (value && (!hasZone(value) || Number.isNaN(Date.parse(value)))) errors.push(`${key} must be a date-time with a timezone.`);
  }
  if (filters.since && filters.until && Date.parse(filters.since) > Date.parse(filters.until)) {
    errors.push("since must be before until.");
  }
  if (filters.min_score !== undefined && !(filters.min_score >= 0 && filters.min_score <= 1)) {
    errors.push("Minimum score must be between 0 and 1.");
  }
  return errors;
}
