// Which tracked boxes to highlight for forecasts (DIP-61).
//
// Live camera: while an alert is active, highlight the boxes whose track IDs
// (object_id, person_ids) are present in the current frame of the same
// connection, labelled with the original issue frame. A missing ID is not
// highlighted; a new connection drops all alerts.
// Recording: highlight only on the frame where the forecast was issued.

import type { ForecastAlert } from "../../api/aa/alerts";
import type { ForecastAction, ForecastFrame } from "../../api/aa/forecasts";

type HorizonsLike = readonly number[];

export interface Highlight {
  role: "object" | "person";
  action: ForecastAction;
  label: string;
}

const ACTION_TEXT: Record<ForecastAction, string> = { pickup: "Pickup", handover: "Handover" };

export function expectationText(action: ForecastAction, horizons: HorizonsLike): string {
  const shortest = Math.min(...horizons);
  return `${ACTION_TEXT[action]} expected within ${shortest} s`;
}

function add(map: Map<number, Highlight>, id: number, highlight: Highlight) {
  const existing = map.get(id);
  // An object box keeps its object role; otherwise the first label wins.
  if (!existing || (existing.role === "person" && highlight.role === "object")) map.set(id, highlight);
}

/** Live: active alerts of this connection mapped to track IDs present in the current frame. */
export function highlightsFromAlerts(
  alerts: readonly ForecastAlert[],
  sourceId: string,
  presentTrackIds: ReadonlySet<number>,
  actions: ReadonlySet<ForecastAction>
): Map<number, Highlight> {
  const map = new Map<number, Highlight>();
  for (const alert of alerts) {
    if (alert.source_id !== sourceId || alert.status !== "active" || !actions.has(alert.action)) continue;
    const label = `${expectationText(alert.action, alert.horizons_s)} · issued at frame ${alert.first_frame_id}`;
    if (presentTrackIds.has(alert.object_id)) add(map, alert.object_id, { role: "object", action: alert.action, label });
    for (const person of alert.person_ids) {
      if (presentTrackIds.has(person)) add(map, person, { role: "person", action: alert.action, label });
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
      const label = `${expectationText(record.action, [record.horizon_s])} · issued at frame ${record.frame_id}`;
      add(map, record.object_id, { role: "object", action: record.action, label });
      for (const person of record.person_ids) add(map, person, { role: "person", action: record.action, label });
      result.set(frame.frame_id, map);
    }
  }
  return result;
}
