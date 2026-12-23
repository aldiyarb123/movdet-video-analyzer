// DIP-74: client for the DIP-68 object-event search,
// GET /api/jobs/{job_id}/object-events (tag "search").
//
// Types follow ObjectEventResponse in src/backend/object_events.py and
// docs/action-anticipation/dip-68.md. Three kinds of evidence share one model;
// `source` and `review_state` always say which kind an event is:
//   annotation — a human label (ground truth only when review_state = confirmed);
//   alert      — a model FORECAST: contact_s is null, predicted_window and a
//                softmax model_score (not a probability) are given instead;
//   contact    — a touch detected by the wrist-distance rule, not reviewed.

import { ApiError, isRecord, readJson, request } from "../http";

export const OBJECT_EVENT_KINDS = ["touch", "pickup", "handover"] as const;
export const OBJECT_EVENT_SOURCES = ["annotation", "alert", "contact"] as const;
export const OBJECT_CLASSES = ["laptop", "backpack", "suitcase"] as const;

export type ObjectEventKind = (typeof OBJECT_EVENT_KINDS)[number];
export type ObjectEventSource = (typeof OBJECT_EVENT_SOURCES)[number];
export type ObjectClass = (typeof OBJECT_CLASSES)[number];

export interface EventObject {
  /** Tracker ID of the item in this job. */
  object_id: number;
  object_class: ObjectClass;
}

export interface EventParticipant {
  /** Tracker ID of the person in this job. */
  person_id: number;
  /** actor (touch, pickup), giver/receiver (annotated handover), null when unknown (handover forecasts). */
  role: "actor" | "giver" | "receiver" | null;
}

export interface PredictedWindow {
  /** Source time of the forecast (first forecast of the alert). */
  from_s: number;
  /** from_s + horizon_s: the event is predicted before this time. */
  to_s: number;
  horizon_s: number;
}

export interface ClipReference {
  /** DIP-60 clip state: pending, encoding, ready, partial, failed, interrupted, missing. */
  state: string;
  /** GET URL of the evidence clip once ready/partial, otherwise null. */
  url: string | null;
}

export interface ObjectEvent {
  event_id: string;
  job_id: string;
  kind: ObjectEventKind;
  source: ObjectEventSource;
  /**
   * annotation: confirmed | ambiguous | review_required | review_pending;
   * alert: unreviewed | confirmed | rejected | uncertain; contact: detected.
   */
  review_state: string;
  object: EventObject;
  participants: EventParticipant[];
  /** Time used by the interval rule: annotation contact_s, touch start_s, alert predicted_window.from_s. */
  time_s: number;
  start_s: number | null;
  /** pickup: first contact; handover: receiver's first contact; touch: = start_s; alert: always null. */
  contact_s: number | null;
  end_s: number | null;
  start_frame_id: number | null;
  end_frame_id: number | null;
  predicted_window: PredictedWindow | null;
  /** Alerts only: softmax model score, NOT a probability. */
  model_score: number | null;
  score_kind: "softmax_score_not_verified_probability" | null;
  model_version: string | null;
  alert_id: string | null;
  clip: ClipReference | null;
  /** UI route opening the job viewer at time_s: "#/jobs/<job_id>?t=<seconds>". */
  viewer_url: string;
}

export interface EventQuery {
  object_class: ObjectClass | null;
  object_id: number | null;
  start_s: number | null;
  end_s: number | null;
  kinds: ObjectEventKind[];
  sources: ObjectEventSource[];
  include_unreviewed: boolean;
  touch_max_distance: number;
  touch_min_samples: number;
  touch_max_gap_samples: number;
}

export interface ObjectEventResponse {
  job_id: string;
  query: EventQuery;
  events: ObjectEvent[];
  counts: { by_kind: Record<string, number>; by_source: Record<string, number> };
  sources_available: Record<string, boolean>;
  notes: string[];
}

/** What the viewer asks for. Touch rule parameters keep the server defaults. */
export interface ObjectEventSearch {
  object_class?: ObjectClass | null;
  object_id?: number | null;
  start_s?: number | null;
  end_s?: number | null;
  kinds?: readonly ObjectEventKind[];
  sources?: readonly ObjectEventSource[];
  include_unreviewed?: boolean;
}

const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const isNullableNumber = (value: unknown) => value === null || isNumber(value);
const isNullableString = (value: unknown) => value === null || typeof value === "string";
const isOneOf = <T extends string>(values: readonly T[], value: unknown): value is T =>
  typeof value === "string" && (values as readonly string[]).includes(value);

/** Returns the first contract violation of one event, or null when it matches the DIP-68 model. */
export function eventProblem(value: unknown): string | null {
  if (!isRecord(value)) return "event is not an object";
  const e = value;
  if (typeof e.event_id !== "string" || typeof e.job_id !== "string") return "event_id/job_id missing";
  if (!isOneOf(OBJECT_EVENT_KINDS, e.kind)) return `unknown kind ${String(e.kind)}`;
  if (!isOneOf(OBJECT_EVENT_SOURCES, e.source)) return `unknown source ${String(e.source)}`;
  if (typeof e.review_state !== "string") return "review_state missing";
  if (!isRecord(e.object) || !isNumber(e.object.object_id) || !isOneOf(OBJECT_CLASSES, e.object.object_class)) {
    return "invalid object";
  }
  if (
    !Array.isArray(e.participants) ||
    !e.participants.every(
      (p) => isRecord(p) && isNumber(p.person_id) && (p.role === null || isOneOf(["actor", "giver", "receiver"], p.role))
    )
  ) {
    return "invalid participants";
  }
  if (!isNumber(e.time_s)) return "time_s missing";
  for (const key of ["start_s", "contact_s", "end_s", "start_frame_id", "end_frame_id", "model_score"] as const) {
    if (!isNullableNumber(e[key])) return `${key} must be a number or null`;
  }
  for (const key of ["score_kind", "model_version", "alert_id"] as const) {
    if (!isNullableString(e[key])) return `${key} must be a string or null`;
  }
  const window = e.predicted_window;
  if (window !== null && !(isRecord(window) && isNumber(window.from_s) && isNumber(window.to_s) && isNumber(window.horizon_s))) {
    return "invalid predicted_window";
  }
  const clip = e.clip;
  if (clip !== null && !(isRecord(clip) && typeof clip.state === "string" && isNullableString(clip.url))) {
    return "invalid clip";
  }
  if (typeof e.viewer_url !== "string") return "viewer_url missing";
  // A forecast must never look like an observed event (DIP-68 acceptance criterion 6).
  if (e.source === "alert" && (e.contact_s !== null || window === null)) {
    return "a forecast must have contact_s = null and a predicted_window";
  }
  return null;
}

export function asObjectEventResponse(data: unknown): ObjectEventResponse {
  const invalid = (detail: string) =>
    new ApiError("invalid_response", `API returned an invalid object-event response (${detail}).`);
  if (!isRecord(data) || typeof data.job_id !== "string") throw invalid("job_id missing");
  if (!isRecord(data.query)) throw invalid("query missing");
  if (!Array.isArray(data.events)) throw invalid("events missing");
  data.events.forEach((event, index) => {
    const problem = eventProblem(event);
    if (problem) throw invalid(`event ${index}: ${problem}`);
  });
  const counts = data.counts;
  if (!isRecord(counts) || !isRecord(counts.by_kind) || !isRecord(counts.by_source)) throw invalid("counts missing");
  if (!isRecord(data.sources_available)) throw invalid("sources_available missing");
  if (!Array.isArray(data.notes) || !data.notes.every((note) => typeof note === "string")) throw invalid("notes missing");
  return data as unknown as ObjectEventResponse;
}

/** Query string for the search; defaults are left out so the server applies them. */
export function objectEventQuery(search: ObjectEventSearch): string {
  const params = new URLSearchParams();
  if (search.object_class) params.set("object_class", search.object_class);
  if (search.object_id !== undefined && search.object_id !== null) params.set("object_id", String(search.object_id));
  if (search.start_s !== undefined && search.start_s !== null) params.set("start_s", String(search.start_s));
  if (search.end_s !== undefined && search.end_s !== null) params.set("end_s", String(search.end_s));
  if (search.kinds) params.set("kinds", OBJECT_EVENT_KINDS.filter((k) => search.kinds?.includes(k)).join(","));
  if (search.sources) params.set("sources", OBJECT_EVENT_SOURCES.filter((s) => search.sources?.includes(s)).join(","));
  if (search.include_unreviewed) params.set("include_unreviewed", "true");
  return params.toString();
}

export async function searchObjectEvents(
  jobId: string,
  search: ObjectEventSearch,
  signal?: AbortSignal
): Promise<ObjectEventResponse> {
  const query = objectEventQuery(search);
  const response = await request(`/jobs/${encodeURIComponent(jobId)}/object-events?${query}`, { signal });
  return asObjectEventResponse(await readJson(response));
}

/** Text for a failed search, by status (DIP-68 status table). */
export function describeObjectEventError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.kind === "network") return "The API server is unavailable. Check that the backend is running, then retry.";
    if (error.kind === "invalid_response") return error.message;
    if (error.status === 404) return "Job not found. It may have been deleted.";
    if (error.status === 409) return `The job is not finished, so its events cannot be searched yet. ${error.message}`;
    if (error.status === 422) return `Invalid search: ${error.message}`;
    return error.message;
  }
  return error instanceof Error ? error.message : "The object-event search failed.";
}

// ---- presentation helpers -------------------------------------------------------------

/** Model score as text: never a percentage. */
export function formatModelScore(event: Pick<ObjectEvent, "model_score">): string | null {
  return event.model_score === null ? null : `score ${event.model_score.toFixed(2)} (softmax, not a probability)`;
}

export const REVIEW_STATE_LABELS: Record<string, string> = {
  confirmed: "confirmed",
  ambiguous: "ambiguous",
  review_required: "review required",
  review_pending: "review pending (draft file)",
  unreviewed: "forecast not reviewed",
  rejected: "forecast rejected",
  uncertain: "forecast uncertain",
  detected: "detected, not reviewed",
};

/**
 * People of an event as text. A handover always lists both participants:
 * "giver #1 → receiver #2" when the roles are known (annotations), otherwise
 * every person with "role unknown" (handover forecasts).
 */
export function participantsText(event: Pick<ObjectEvent, "kind" | "participants">): string {
  const people = event.participants;
  if (people.length === 0) return "no person";
  const giver = people.find((p) => p.role === "giver");
  const receiver = people.find((p) => p.role === "receiver");
  if (event.kind === "handover" && giver && receiver) {
    const others = people.filter((p) => p !== giver && p !== receiver).map((p) => `#${p.person_id}`);
    return `giver #${giver.person_id} → receiver #${receiver.person_id}${others.length ? ` (also ${others.join(", ")})` : ""}`;
  }
  return people.map((p) => `#${p.person_id} ${p.role ?? "(role unknown)"}`).join(", ");
}

/** True for annotations that are not ground truth yet. */
export function isUnconfirmedAnnotation(event: Pick<ObjectEvent, "source" | "review_state">): boolean {
  return event.source === "annotation" && event.review_state !== "confirmed";
}

/** Time range drawn on the timeline: forecasts use their predicted window, observed events start..end. */
export function eventSpan(event: ObjectEvent): { from: number; to: number } {
  if (event.source === "alert" && event.predicted_window) {
    return { from: event.predicted_window.from_s, to: event.predicted_window.to_s };
  }
  const from = event.start_s ?? event.time_s;
  const to = event.end_s ?? event.time_s;
  return { from: Math.min(from, event.time_s), to: Math.max(to, event.time_s) };
}

/** Participants by tracker ID with a display role, for highlighting boxes. */
export function participantHighlights(event: ObjectEvent): Map<number, string> {
  const map = new Map<number, string>([[event.object.object_id, event.object.object_class]]);
  for (const participant of event.participants) map.set(participant.person_id, participant.role ?? "person");
  return map;
}

export function lanes(events: readonly ObjectEvent[]): Record<ObjectEventSource, ObjectEvent[]> {
  const result: Record<ObjectEventSource, ObjectEvent[]> = { annotation: [], alert: [], contact: [] };
  for (const event of events) result[event.source].push(event);
  return result;
}
