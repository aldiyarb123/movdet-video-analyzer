// Records follow runtime-forecast.schema.json; no model output is simulated in the app.
import { beforeEach, describe, expect, it } from "vitest";
import { AlertTracker, alertEpisodes, alertsAt, listAlerts, saveAlerts } from "./alerts";
import { isValidRuntimeRecord, type ForecastRecord } from "./forecasts";

let seq = 0;
function record(overrides: Partial<ForecastRecord>): ForecastRecord {
  seq++;
  const observation = overrides.observation_time_s ?? 1;
  const horizon = overrides.horizon_s ?? 1;
  return {
    source_id: "job1",
    frame_id: Math.round(observation * 10),
    model_version: "v1",
    device: "cpu",
    artifact_purpose: "trained",
    data_quality: [],
    latency_ms: { forward_ms: 1, inference_ms: 2, total_processing_ms: 30, capture_to_issue_ms: null },
    forecast_id: `f${seq}`,
    object_id: 7,
    person_ids: [3],
    object_class: "laptop",
    observation_time_s: observation,
    timestamp_source: "pts",
    issued_at: `2026-12-10T10:00:${String(seq % 60).padStart(2, "0")}+00:00`,
    horizon_s: horizon,
    horizon_end_time_s: observation + horizon,
    remaining_horizon_s: null,
    state: "forecast",
    action: "pickup",
    score: 0.9,
    threshold: 0.7,
    score_kind: "softmax_score_not_verified_probability",
    weights_sha256: "ab".repeat(32),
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

describe("AlertTracker", () => {
  it("creates one alert for a pickup forecast with IDs, frame and issue time", () => {
    const tracker = new AlertTracker();
    const [alert] = tracker.ingest([record({ observation_time_s: 2.4 })]);
    expect(alert).toMatchObject({
      action: "pickup", object_id: 7, person_ids: [3], first_frame_id: 24, first_observation_time_s: 2.4,
      horizon_end_time_s: 3.4, status: "active", repeats: 0,
    });
  });

  it("keeps both participants of a handover", () => {
    const tracker = new AlertTracker();
    const [alert] = tracker.ingest([record({ action: "handover", person_ids: [5, 3] })]);
    expect(alert.person_ids).toEqual([3, 5]);
  });

  it("refreshes one card for repeated forecasts instead of adding new ones", () => {
    const tracker = new AlertTracker();
    tracker.ingest([record({ observation_time_s: 1 })]);
    tracker.ingest([record({ observation_time_s: 1.1 }), record({ observation_time_s: 1.1, horizon_s: 2 })]);
    tracker.ingest([record({ observation_time_s: 1.2, score: 0.95 })]);
    const alerts = tracker.list();
    expect(alerts).toHaveLength(1);
    expect(alerts[0]).toMatchObject({ repeats: 2, horizons_s: [1, 2], score: 0.95, horizon_end_time_s: 3.1, first_observation_time_s: 1 });
  });

  it("never alerts on below_threshold, no_event, insufficient_data or expired records", () => {
    const tracker = new AlertTracker();
    const changed = tracker.ingest([
      record({ state: "below_threshold", score: 0.5 }),
      record({ state: "no_event", action: "none", score: 0.8, threshold: null }),
      record({ state: "insufficient_data", action: null, score: null, threshold: null, data_quality: ["inactive_candidate"] }),
      record({ state: "expired", remaining_horizon_s: 0, data_quality: ["latency_exceeds_horizon"] }),
    ]);
    expect(changed).toEqual([]);
    expect(tracker.list()).toEqual([]);
  });

  it("cancelled action: the alert expires at its horizon and is not turned into an event", () => {
    const tracker = new AlertTracker();
    tracker.ingest([record({ observation_time_s: 1 })]);
    tracker.ingest([record({ observation_time_s: 1.5, state: "no_event", action: "none", score: 0.8, threshold: null })]);
    expect(tracker.expire(1.9)).toEqual([]);
    const ended = tracker.expire(2.05);
    expect(ended).toHaveLength(1);
    expect(ended[0].status).toBe("expired");
    expect(ended[0].action).toBe("pickup");
    expect(tracker.list()).toEqual([]);
  });

  it("visibility loss: insufficient data after a forecast refreshes nothing and the alert runs out", () => {
    const tracker = new AlertTracker();
    tracker.ingest([record({ observation_time_s: 1 })]);
    tracker.ingest([record({ observation_time_s: 1.3, state: "insufficient_data", action: null, score: null, threshold: null, data_quality: ["inactive_candidate", "missing_detection"] })]);
    expect(tracker.list()[0].repeats).toBe(0);
    expect(tracker.expire(2.1)).toHaveLength(1);
  });

  it("starts a new alert after a gap and separates sources (connections)", () => {
    const tracker = new AlertTracker();
    tracker.ingest([record({ observation_time_s: 1 })]);
    tracker.expire(2.5);
    tracker.ingest([record({ observation_time_s: 2.5 })]);
    tracker.ingest([record({ observation_time_s: 2.5, source_id: "cam/connection-2" })]);
    expect(tracker.list()).toHaveLength(2);
    expect(tracker.clear()).toHaveLength(2);
    expect(tracker.list()).toEqual([]);
  });

  it("live: removes an alert when its remaining horizon elapses locally", () => {
    const tracker = new AlertTracker();
    tracker.ingest([record({ observation_time_s: 10, remaining_horizon_s: 0.4 })], 1000);
    expect(tracker.expire(10.1, 1300)).toEqual([]);
    expect(tracker.expire(10.1, 1450)).toHaveLength(1);
  });
});

describe("replay", () => {
  const records = [
    record({ observation_time_s: 1 }),
    record({ observation_time_s: 1.2 }),
    record({ observation_time_s: 5, action: "handover", person_ids: [3, 5], object_id: 9, object_class: "backpack" }),
  ];

  it("shows only forecasts observed up to the current time, in both seek directions", () => {
    expect(alertsAt(records, 0.5)).toEqual([]);
    expect(alertsAt(records, 1.1)).toHaveLength(1);
    expect(alertsAt(records, 1.1)[0].repeats).toBe(0); // the 1.2 s repeat is still in the future
    expect(alertsAt(records, 1.5)[0].repeats).toBe(1);
    expect(alertsAt(records, 3)).toEqual([]);
    expect(alertsAt(records, 5.5).map((a) => a.action)).toEqual(["handover"]);
    expect(alertsAt(records, 1.1)).toHaveLength(1); // seeking back
  });

  it("lists every episode of a finished recording as expired", () => {
    const episodes = alertEpisodes(records);
    expect(episodes.map((e) => [e.action, e.repeats, e.status])).toEqual([["pickup", 1, "expired"], ["handover", 0, "expired"]]);
  });
});

describe("mock storage", () => {
  beforeEach(() => {
    const data = new Map<string, string>();
    globalThis.localStorage = {
      getItem: (k: string) => data.get(k) ?? null,
      setItem: (k: string, v: string) => void data.set(k, v),
      removeItem: (k: string) => void data.delete(k),
      clear: () => data.clear(),
      key: () => null,
      length: 0,
    } as Storage;
  });

  it("upserts by alert_id and filters by source and action", async () => {
    const tracker = new AlertTracker();
    const [first] = tracker.ingest([record({ observation_time_s: 1 })]);
    await saveAlerts([first]);
    const [refreshed] = tracker.ingest([record({ observation_time_s: 1.1 })]);
    await saveAlerts([refreshed]);
    await saveAlerts(new AlertTracker().ingest([record({ source_id: "cam/connection-1", action: "handover", person_ids: [1, 2] })]));
    expect(await listAlerts()).toHaveLength(2);
    expect((await listAlerts({ source: "job1" }))[0].repeats).toBe(1);
    expect(await listAlerts({ action: "handover" })).toHaveLength(1);
  });
});
