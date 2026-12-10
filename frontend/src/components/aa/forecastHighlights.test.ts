import { describe, expect, it } from "vitest";
import type { ForecastFrame, ForecastRecord } from "../../api/aa/forecasts";
import { ForecastGroups } from "./forecastGroups";
import { expectationText, highlightsByFrame, highlightsFromGroups } from "./forecastHighlights";

function record(overrides: Partial<ForecastRecord>): ForecastRecord {
  return {
    source_id: "cam/connection-1", frame_id: 40, model_version: "v1", device: "cpu", artifact_purpose: "trained",
    data_quality: [], latency_ms: { forward_ms: 1, inference_ms: 1, total_processing_ms: 1, capture_to_issue_ms: 20 },
    forecast_id: "f1", object_id: 7, person_ids: [3, 5], object_class: "backpack", observation_time_s: 4,
    timestamp_source: "capture_monotonic", issued_at: "2026-12-10T10:00:00+00:00", horizon_s: 1,
    horizon_end_time_s: 5, remaining_horizon_s: 0.98, state: "forecast", action: "handover", score: 0.8,
    threshold: 0.6, score_kind: "softmax_score_not_verified_probability", weights_sha256: "ab".repeat(32),
    schema_version: "interaction-v1",
    ...overrides,
  };
}

const both = new Set(["pickup", "handover"] as const);

describe("live highlights", () => {
  const groups = new ForecastGroups();
  groups.ingest([record({})], 0);
  const active = groups.list();

  it("highlights object and participants present in the current frame, with the issue frame", () => {
    const map = highlightsFromGroups(active, "cam/connection-1", new Set([3, 5, 7, 9]), both);
    expect([...map.keys()].sort()).toEqual([3, 5, 7]);
    expect(map.get(7)).toMatchObject({ role: "object", label: "Handover expected in 1 s · issued at frame 40" });
    expect(map.get(3)?.role).toBe("person");
  });

  it("does not highlight IDs missing from the current frame", () => {
    expect([...highlightsFromGroups(active, "cam/connection-1", new Set([3]), both).keys()]).toEqual([3]);
    expect(highlightsFromGroups(active, "cam/connection-1", new Set(), both).size).toBe(0);
  });

  it("ignores alerts of another connection and actions hidden by the display filter", () => {
    expect(highlightsFromGroups(active, "cam/connection-2", new Set([3, 5, 7]), both).size).toBe(0);
    expect(highlightsFromGroups(active, "cam/connection-1", new Set([3, 5, 7]), new Set(["pickup"] as const)).size).toBe(0);
  });
});

describe("recording highlights", () => {
  it("are attached only to the frame of a forecast-state record", () => {
    const frame = (frameId: number, forecasts: ForecastRecord[]) =>
      ({ record_type: "forecast_frame", frame_id: frameId, forecasts } as unknown as ForecastFrame);
    const map = highlightsByFrame(
      [
        frame(40, [record({ action: "pickup", person_ids: [3] })]),
        frame(43, [record({ frame_id: 43, state: "below_threshold", score: 0.4 })]),
        frame(46, [record({ frame_id: 46, state: "insufficient_data", action: null, score: null, threshold: null })]),
      ],
      both
    );
    expect([...map.keys()]).toEqual([40]);
    expect(map.get(40)?.get(7)?.label).toBe("Pickup expected in 1 s · issued at frame 40");
  });
});

describe("texts", () => {
  it("state the horizon explicitly and use no percentages", () => {
    expect(expectationText("pickup", 2)).toBe("Pickup expected in 2 s");
    expect(expectationText("handover", 0.5)).toBe("Handover expected in 0.5 s");
  });
});
