// DIP-74: layout of the object-event timeline (pure functions, tested).
// One lane per source; positions are percentages of the video duration.

import {
  eventSpan,
  isUnconfirmedAnnotation,
  type ObjectEvent,
  type ObjectEventResponse,
  type ObjectEventSearch,
  type ObjectEventSource,
} from "../../api/aa/objectEvents";
import { frameAtTime } from "../overlayGeometry";

export const LANE_ORDER: readonly ObjectEventSource[] = ["annotation", "contact", "alert"];

export const LANE_LABELS: Record<ObjectEventSource, { title: string; hint: string }> = {
  annotation: { title: "Annotations", hint: "human labels; ground truth only when confirmed" },
  contact: { title: "Detected touches", hint: "wrist-distance rule, not reviewed" },
  alert: { title: "Forecasts", hint: "model predictions, not observed events" },
};

/** Narrowest drawn width so a zero-length event stays clickable. */
const MIN_WIDTH_PCT = 0.8;

export interface TimelineItem {
  event: ObjectEvent;
  /** Left edge and width in percent of the duration. */
  leftPct: number;
  widthPct: number;
  /** Contact marker (annotation/touch contact_s) in percent, or null (forecasts have none). */
  contactPct: number | null;
  /** Drawn as a prediction window, never as an observed span. */
  prediction: boolean;
  unconfirmed: boolean;
}

function pct(seconds: number, durationS: number): number {
  return Math.min(100, Math.max(0, (seconds / durationS) * 100));
}

export function timelineItem(event: ObjectEvent, durationS: number): TimelineItem {
  const duration = durationS > 0 ? durationS : Math.max(1, eventSpan(event).to);
  const span = eventSpan(event);
  const left = pct(span.from, duration);
  const width = Math.max(MIN_WIDTH_PCT, pct(span.to, duration) - left);
  return {
    event,
    leftPct: Math.min(left, 100 - MIN_WIDTH_PCT),
    widthPct: width,
    contactPct: event.source !== "alert" && event.contact_s !== null ? pct(event.contact_s, duration) : null,
    prediction: event.source === "alert",
    unconfirmed: isUnconfirmedAnnotation(event),
  };
}

export function timelineLanes(events: readonly ObjectEvent[], durationS: number): Record<ObjectEventSource, TimelineItem[]> {
  const result: Record<ObjectEventSource, TimelineItem[]> = { annotation: [], alert: [], contact: [] };
  for (const event of events) result[event.source].push(timelineItem(event, durationS));
  return result;
}

/**
 * Frame of the original video to show for an event: the frame at `time_s`
 * (annotation: contact, for a handover the receiver's first contact; touch:
 * first contact sample; forecast: the moment the forecast was issued).
 */
export function eventSeekFrame(event: Pick<ObjectEvent, "time_s">, fps: number, frames: number): number {
  return frameAtTime(event.time_s, fps, frames);
}

export function formatSeconds(seconds: number | null): string {
  return seconds === null ? "—" : `${seconds.toFixed(2)} s`;
}

// ---- search state ---------------------------------------------------------------------

export type SearchRequest = { id: number; search: ObjectEventSearch };
export type SearchResult = { id: number; response: ObjectEventResponse } | { id: number; error: string };
export type SearchState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "done"; response: ObjectEventResponse }
  | { kind: "error"; text: string };

/** Loading is derived: a request without a result for the same request ID (older results are ignored). */
export function searchState(request: SearchRequest | null, result: SearchResult | null): SearchState {
  if (!request) return { kind: "idle" };
  if (!result || result.id !== request.id) return { kind: "loading" };
  return "response" in result ? { kind: "done", response: result.response } : { kind: "error", text: result.error };
}

/** DIP-62 usability fix (D3): what to tell someone who clicked a person instead of an item. */
export function personSelectionHint(personId: number, itemsInFrame: readonly { id: number; class: string }[]): string {
  const start = `#${personId} is a person. Events are searched per item: to see who touched an item and when, `;
  return itemsInFrame.length > 0
    ? `${start}click the item's box on the video or pick it here:`
    : `${start}choose the item under “Item” below (no laptop, backpack or suitcase is visible in this frame).`;
}

/**
 * DIP-62 usability fix (D2, D4, D5): one plain sentence saying who did what to which item.
 * Forecasts stay worded as predictions, never as observed events.
 */
export function eventSentence(event: Pick<ObjectEvent, "kind" | "source" | "participants" | "object">, displayName?: string): string {
  const item = displayName ?? `${event.object.object_class} #${event.object.object_id}`;
  const people = event.participants.map((p) => `#${p.person_id}`);
  const who = people.length > 0 ? `Person ${people.join(", ")}` : "Unknown person";
  if (event.source === "alert") return `Forecast: ${event.kind} of ${item} by ${who.toLowerCase()} (prediction, not observed)`;
  if (event.source === "contact") return `${who} touched ${item} (detected)`;
  if (event.kind === "handover") {
    const giver = event.participants.find((p) => p.role === "giver");
    const receiver = event.participants.find((p) => p.role === "receiver");
    return giver && receiver
      ? `Person #${giver.person_id} handed ${item} to person #${receiver.person_id}`
      : `${who} handed over ${item}`;
  }
  return event.kind === "pickup" ? `${who} picked up ${item}` : `${who} touched ${item}`;
}
