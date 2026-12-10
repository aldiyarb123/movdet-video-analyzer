// On-screen grouping of forecasts (DIP-61). Display only: persisted alerts and
// their history come from the DIP-60 backend (src/api/aa/alerts.ts).
//
// The rule mirrors DIP-60 so cards match history groups: only state=forecast
// records; the key contains source (connection) namespace, object, sorted
// people, action, horizon, model version, weights, feature schema, artifact
// purpose and model threshold; a record joins a group when its observation time
// is at most grouping_window_s after the group's last observation (inclusive).
// The first forecast is immutable (time, issue time, score); later records only
// update last/count/peak, which are context. A card ends when source time passes
// the group's horizon_end_time_s (live: also when remaining_horizon_s elapses
// locally); it never turns into "the action happened".

import type { ForecastAction, ForecastRecord } from "../../api/aa/forecasts";

export const DEFAULT_GROUPING_WINDOW_S = 1.0;

export type GroupedForecast = ForecastRecord & { action: ForecastAction; score: number; threshold: number };

export interface ForecastGroup {
  /** Group key + first forecast_id. */
  id: string;
  key: string;
  /** Immutable first forecast. */
  first: GroupedForecast;
  last: GroupedForecast;
  count: number;
  /** Context only; the first score is the forecast's score. */
  peak_score: number;
  /** Max horizon end over the group's records, in source time. */
  horizon_end_time_s: number;
}

export function groupKey(record: ForecastRecord): string {
  const persons = [...record.person_ids].sort((a, b) => a - b).join("-");
  return [
    record.source_id,
    record.object_id,
    persons,
    record.action,
    record.horizon_s,
    record.model_version,
    record.weights_sha256,
    record.schema_version,
    record.artifact_purpose,
    record.threshold,
  ].join("|");
}

function isGrouped(record: ForecastRecord): record is GroupedForecast {
  return (
    record.state === "forecast" &&
    (record.action === "pickup" || record.action === "handover") &&
    record.score !== null &&
    record.threshold !== null
  );
}

/** Active forecast groups of one live session or one replay position. */
export class ForecastGroups {
  private window: number;
  private groups: ForecastGroup[] = [];
  /** Live only: local performance.now() deadline from remaining_horizon_s. */
  private deadlines = new Map<string, number>();

  constructor(groupingWindowS: number = DEFAULT_GROUPING_WINDOW_S) {
    this.window = groupingWindowS;
  }

  /** Use the session's alerts.grouping_window_s once it is known. */
  setGroupingWindow(seconds: number): void {
    this.window = seconds;
  }

  get groupingWindow(): number {
    return this.window;
  }

  /** Feed records in observation order (call expire() for that time first). */
  ingest(records: readonly ForecastRecord[], now: number | null = null): void {
    for (const record of records) {
      if (!isGrouped(record)) continue;
      const key = groupKey(record);
      const index = this.findOpen(key, record.observation_time_s);
      let group: ForecastGroup;
      if (index === -1) {
        group = {
          id: `${key}|${record.forecast_id}`,
          key,
          first: record,
          last: record,
          count: 1,
          peak_score: record.score,
          horizon_end_time_s: record.horizon_end_time_s,
        };
        this.groups.push(group);
      } else {
        const current = this.groups[index];
        group = {
          ...current,
          last: record,
          count: current.count + 1,
          peak_score: Math.max(current.peak_score, record.score),
          horizon_end_time_s: Math.max(current.horizon_end_time_s, record.horizon_end_time_s),
        };
        this.groups[index] = group;
      }
      if (now !== null && record.remaining_horizon_s !== null) {
        const deadline = now + record.remaining_horizon_s * 1000;
        this.deadlines.set(group.id, Math.max(deadline, this.deadlines.get(group.id) ?? 0));
      }
    }
  }

  private findOpen(key: string, observation: number): number {
    for (let i = this.groups.length - 1; i >= 0; i--) {
      const group = this.groups[i];
      if (group.key === key && observation - group.last.observation_time_s <= this.window + 1e-9) return i;
    }
    return -1;
  }

  /** Remove groups whose window has closed by source time or live local deadline. */
  expire(sourceTime: number, now: number | null = null): boolean {
    const before = this.groups.length;
    this.groups = this.groups.filter((group) => {
      const deadline = this.deadlines.get(group.id);
      const late = now !== null && deadline !== undefined && now > deadline;
      const ended = sourceTime > group.horizon_end_time_s || late;
      if (ended) this.deadlines.delete(group.id);
      return !ended;
    });
    return this.groups.length !== before;
  }

  /** Drop everything (connection change, stop, failure). */
  clear(): void {
    this.groups = [];
    this.deadlines.clear();
  }

  list(): ForecastGroup[] {
    return [...this.groups].sort(
      (a, b) => a.first.observation_time_s - b.first.observation_time_s || a.first.horizon_s - b.first.horizon_s
    );
  }
}

/**
 * The saved DIP-60 alert that corresponds to an on-screen group: same group key
 * and a first forecast observed within the group's observation span (the server
 * may start a group later, e.g. because of min_score or quality filters).
 */
export function savedAlertFor<T extends { id: string; forecast: ForecastRecord }>(
  group: ForecastGroup,
  alerts: Iterable<T>,
  groupingWindowS: number = DEFAULT_GROUPING_WINDOW_S
): T | null {
  for (const alert of alerts) {
    const first = alert.forecast;
    if (groupKey(first) !== group.key) continue;
    const t = first.observation_time_s;
    if (t >= group.first.observation_time_s - 1e-9 && t <= group.last.observation_time_s + groupingWindowS + 1e-9) return alert;
  }
  return null;
}

/**
 * Groups active at source time `t` of a recording, built only from records
 * observed at or before `t` (seeking never reveals later forecasts).
 */
export function groupsAt(
  records: readonly ForecastRecord[],
  t: number,
  groupingWindowS: number = DEFAULT_GROUPING_WINDOW_S
): ForecastGroup[] {
  const groups = new ForecastGroups(groupingWindowS);
  for (const record of records) {
    if (record.observation_time_s > t) break;
    groups.expire(record.observation_time_s);
    groups.ingest([record]);
  }
  groups.expire(t);
  return groups.list();
}
