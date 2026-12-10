// Which tracked boxes to highlight for forecasts (DIP-61).
//
// Live camera: while a forecast group is active, highlight the boxes whose
// track IDs (object_id, person_ids) are present in the current frame of the
// same connection, labelled with the original issue frame. A missing ID is not
// highlighted; a new connection drops all groups.
// Recording: highlight only on the frame where the forecast was issued.

import type { ForecastAction, ForecastFrame } from "../../api/aa/forecasts";
import type { ForecastGroup } from "./forecastGroups";

export interface Highlight {
  role: "object" | "person";
  action: ForecastAction;
  label: string;
}

const ACTION_TEXT: Record<ForecastAction, string> = { pickup: "Pickup", handover: "Handover" };

/** UTC clock time of an ISO timestamp, e.g. "10:42:07 UTC". */
export function utcTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : `${date.toISOString().slice(11, 19)} UTC`;
}

/** "Pickup expected in 1 s" — the horizon is always explicit. */
export function expectationText(action: ForecastAction, horizonS: number): string {
  return `${ACTION_TEXT[action]} expected in ${horizonS} s`;
}

function add(map: Map<number, Highlight>, id: number, highlight: Highlight) {
  const existing = map.get(id);
  // An object box keeps its object role; otherwise the first label wins.
  if (!existing || (existing.role === "person" && highlight.role === "object")) map.set(id, highlight);
}

/** Live: active groups of this connection mapped to track IDs present in the current frame. */
export function highlightsFromGroups(
  groups: readonly ForecastGroup[],
  sourceId: string,
  presentTrackIds: ReadonlySet<number>,
  actions: ReadonlySet<ForecastAction>
): Map<number, Highlight> {
  const map = new Map<number, Highlight>();
  for (const { first } of groups) {
    if (first.source_id !== sourceId || !actions.has(first.action)) continue;
    const label = `${expectationText(first.action, first.horizon_s)} · issued at frame ${first.frame_id}`;
    if (presentTrackIds.has(first.object_id)) add(map, first.object_id, { role: "object", action: first.action, label });
    for (const person of first.person_ids) {
      if (presentTrackIds.has(person)) add(map, person, { role: "person", action: first.action, label });
    }
  }
  return map;
}

/** Recording: frame_id -> track ID -> highlight, only for state=forecast records on their own frame. */
export function highlightsByFrame(
  frames: readonly ForecastFrame[],
  actions: ReadonlySet<ForecastAction>
): Map<number, Map<number, Highlight>> {
  const result = new Map<number, Map<number, Highlight>>();
  for (const frame of frames) {
    for (const record of frame.forecasts) {
      if (record.state !== "forecast" || (record.action !== "pickup" && record.action !== "handover")) continue;
      if (!actions.has(record.action)) continue;
      const map = result.get(frame.frame_id) ?? new Map<number, Highlight>();
      const label = `${expectationText(record.action, record.horizon_s)} · issued at frame ${record.frame_id}`;
      add(map, record.object_id, { role: "object", action: record.action, label });
      for (const person of record.person_ids) add(map, person, { role: "person", action: record.action, label });
      result.set(frame.frame_id, map);
    }
  }
  return result;
}
