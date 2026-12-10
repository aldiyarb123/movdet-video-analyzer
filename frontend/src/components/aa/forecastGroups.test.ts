// Records follow runtime-forecast.schema.json; no model output is simulated in the app.
import { describe, expect, it } from "vitest";
import { isValidRuntimeRecord, type ForecastRecord } from "../../api/aa/forecasts";
import { ForecastGroups, groupKey, groupsAt, savedAlertFor } from "./forecastGroups";

let seq = 0;
function record(overrides: Partial<ForecastRecord>): ForecastRecord {
  seq++;
  const observation = overrides.observation_time_s ?? 1;
  const horizon = overrides.horizon_s ?? 1;
  return {
    source_id: "job1", frame_id: Math.round(observation * 10), model_version: "v1", device: "cpu",
    artifact_purpose: "trained", data_quality: [],
    latency_ms: { forward_ms: 1, inference_ms: 2, total_processing_ms: 30, capture_to_issue_ms: null },
    forecast_id: `f${seq}`, object_id: 7, person_ids: [3], object_class: "laptop", observation_time_s: observation,
    timestamp_source: "pts", issued_at: `2026-12-10T10:00:${String(seq % 60).padStart(2, "0")}+00:00`, horizon_s: horizon,
    horizon_end_time_s: observation + horizon, remaining_horizon_s: null, state: "forecast", action: "pickup",
    score: 0.8, threshold: 0.7, score_kind: "softmax_score_not_verified_probability", weights_sha256: "ab".repeat(32),
    schema_version: "interaction-v1",
    ...overrides,
  };
}

describe("fixtures", () => {
  it("are valid runtime forecast records", () => {
    expect(isValidRuntimeRecord(record({}))).toBe(true);
    expect(isValidRuntimeRecord(record({ action: "handover", person_ids: [3, 5] }))).toBe(true);
  });
});

describe("ForecastGroups", () => {
  it("pickup: one card with the immutable first forecast", () => {
    const groups = new ForecastGroups();
    groups.ingest([record({ observation_time_s: 2.4, score: 0.8, issued_at: "2026-12-10T10:00:00+00:00" })]);
    groups.ingest([record({ observation_time_s: 2.6, score: 0.95 })]);
    const [group] = groups.list();
    expect(group.first).toMatchObject({ observation_time_s: 2.4, score: 0.8, issued_at: "2026-12-10T10:00:00+00:00", frame_id: 24 });
    expect(group).toMatchObject({ count: 2, peak_score: 0.95 });
    expect(group.last.observation_time_s).toBe(2.6);
  });

  it("handover: keeps both participants in one key regardless of order", () => {
    expect(groupKey(record({ action: "handover", person_ids: [5, 3] }))).toBe(groupKey(record({ action: "handover", person_ids: [3, 5] })));
  });

  it("groups within grouping_window_s inclusive and starts a new group after a longer gap", () => {
    const groups = new ForecastGroups(1.0);
    groups.ingest([record({ observation_time_s: 1, horizon_s: 2 })]);
    groups.ingest([record({ observation_time_s: 2, horizon_s: 2 })]); // gap 1.0 s: same group
    groups.ingest([record({ observation_time_s: 3.5, horizon_s: 2 })]); // gap 1.5 s: new group
    expect(groups.list().map((g) => g.count)).toEqual([2, 1]);
  });

  it("keeps separate cards per horizon, model and threshold", () => {
    const groups = new ForecastGroups();
    groups.ingest([
      record({ horizon_s: 1 }),
      record({ horizon_s: 2 }),
      record({ model_version: "v2" }),
      record({ threshold: 0.5 }),
    ]);
    expect(groups.list()).toHaveLength(4);
    expect(groups.list().map((g) => g.first.horizon_s).sort()).toEqual([1, 1, 1, 2]);
  });

  it("never groups below_threshold, no_event, insufficient_data or expired records", () => {
    const groups = new ForecastGroups();
    groups.ingest([
      record({ state: "below_threshold", score: 0.5 }),
      record({ state: "no_event", action: "none", score: 0.8, threshold: null }),
      record({ state: "insufficient_data", action: null, score: null, threshold: null, data_quality: ["inactive_candidate"] }),
      record({ state: "expired", remaining_horizon_s: 0, data_quality: ["latency_exceeds_horizon"] }),
    ]);
    expect(groups.list()).toEqual([]);
  });

  it("cancellation: the card ends at its horizon and is not turned into an event", () => {
    const groups = new ForecastGroups();
    groups.ingest([record({ observation_time_s: 1 })]);
    groups.ingest([record({ observation_time_s: 1.5, state: "no_event", action: "none", score: 0.8, threshold: null })]);
    expect(groups.expire(1.9)).toBe(false);
    expect(groups.expire(2.05)).toBe(true);
    expect(groups.list()).toEqual([]);
  });

  it("visibility loss: insufficient data adds nothing and the card runs out", () => {
    const groups = new ForecastGroups();
    groups.ingest([record({ observation_time_s: 1 })]);
    groups.ingest([record({ observation_time_s: 1.3, state: "insufficient_data", action: null, score: null, threshold: null, data_quality: ["inactive_candidate", "missing_detection"] })]);
    expect(groups.list()[0].count).toBe(1);
    groups.expire(2.1);
    expect(groups.list()).toEqual([]);
  });

  it("separates connections and clears everything on demand", () => {
    const groups = new ForecastGroups();
    groups.ingest([record({ source_id: "cam/connection-1" }), record({ source_id: "cam/connection-2" })]);
    expect(groups.list()).toHaveLength(2);
    groups.clear();
    expect(groups.list()).toEqual([]);
  });

  it("live: ends a card when its remaining horizon elapses locally", () => {
    const groups = new ForecastGroups();
    groups.ingest([record({ observation_time_s: 10, remaining_horizon_s: 0.4 })], 1000);
    expect(groups.expire(10.1, 1300)).toBe(false);
    expect(groups.expire(10.1, 1450)).toBe(true);
  });
});

describe("replay seeking", () => {
  const records = [
    record({ observation_time_s: 1 }),
    record({ observation_time_s: 1.2, score: 0.9 }),
    record({ observation_time_s: 5, action: "handover", person_ids: [3, 5], object_id: 9, object_class: "backpack" }),
  ];

  it("uses only forecasts observed up to the current time, in both directions", () => {
    expect(groupsAt(records, 0.5)).toEqual([]);
    expect(groupsAt(records, 1.1)[0]).toMatchObject({ count: 1, peak_score: 0.8 });
    expect(groupsAt(records, 1.5)[0]).toMatchObject({ count: 2, peak_score: 0.9 });
    expect(groupsAt(records, 1.5)[0].first.score).toBe(0.8);
    expect(groupsAt(records, 3)).toEqual([]);
    expect(groupsAt(records, 5.5).map((g) => g.first.action)).toEqual(["handover"]);
    expect(groupsAt(records, 1.1)[0].count).toBe(1);
  });
});

describe("saved alert references", () => {
  it("links a history alert to the on-screen group with the same key and span", () => {
    const groups = new ForecastGroups();
    groups.ingest([record({ observation_time_s: 4 }), record({ observation_time_s: 4.3 })]);
    const [group] = groups.list();
    // The server may start its group later (min_score, quality flags).
    const saved = { id: "a1", forecast: record({ observation_time_s: 4.3 }) };
    const otherHorizon = { id: "a2", forecast: record({ observation_time_s: 4, horizon_s: 2 }) };
    const later = { id: "a3", forecast: record({ observation_time_s: 9 }) };
    expect(savedAlertFor(group, [otherHorizon, later, saved])?.id).toBe("a1");
    expect(savedAlertFor(group, [otherHorizon, later])).toBeNull();
  });
});
