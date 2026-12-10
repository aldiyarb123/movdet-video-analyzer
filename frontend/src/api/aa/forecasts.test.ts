// Records follow runtime-forecast.schema.json (DIP-58 forecast-v1).
import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  describeScore,
  isValidRuntimeRecord,
  parseForecastNdjson,
  summarizeForecasts,
  type ForecastRecord,
} from "./forecasts";
import schemaCopy from "./runtime-forecast.schema.json";
import { parseErrorDetail } from "../http";

// Added to docs/schemas by DIP-58-team-integration; this check runs once it is merged.
const DOCS_SCHEMA = new URL("../../../../docs/schemas/action-anticipation/runtime-forecast.schema.json", import.meta.url);

describe("runtime-forecast schema copy", () => {
  it.skipIf(!existsSync(DOCS_SCHEMA))("is identical to docs/schemas/action-anticipation/runtime-forecast.schema.json", () => {
    expect(schemaCopy).toEqual(JSON.parse(readFileSync(DOCS_SCHEMA, "utf8")));
  });
});

function record(overrides: Partial<ForecastRecord>): ForecastRecord {
  return {
    forecast_id: "job/30/3/1/1/v1/abcdef012345",
    source_id: "job",
    frame_id: 30,
    object_id: 3,
    person_ids: [1],
    object_class: "laptop",
    observation_time_s: 1.2,
    timestamp_source: "pts",
    issued_at: "2026-12-10T10:00:00+00:00",
    horizon_s: 1,
    horizon_end_time_s: 2.2,
    remaining_horizon_s: null,
    state: "insufficient_data",
    action: null,
    score: null,
    threshold: null,
    score_kind: "softmax_score_not_verified_probability",
    model_version: "v1",
    weights_sha256: "ab".repeat(32),
    schema_version: "interaction-v1",
    device: "cpu",
    artifact_purpose: "trained",
    data_quality: [],
    latency_ms: { forward_ms: 1, inference_ms: 2, total_processing_ms: 30, capture_to_issue_ms: null },
    ...overrides,
  };
}

function frame(frameId: number, forecasts: ForecastRecord[], state: "processed" | "no_candidates" = "processed") {
  return {
    record_type: "forecast_frame", source_id: "job", frame_id: frameId, timestamp_s: frameId / 25, state,
    model_version: "v1", device: "cpu", artifact_purpose: "trained", forecasts, data_quality: [],
    latency_ms: { forward_ms: 1, inference_ms: 2, total_processing_ms: 30, capture_to_issue_ms: null },
  };
}

const header = { record_type: "schema", format_version: "forecast-v1", settings: { enabled: true }, score_kind: "softmax_score_not_verified_probability" };

function ndjson(lines: unknown[]): string {
  return lines.map((line) => JSON.stringify(line)).join("\n") + "\n";
}

const frames = [
  frame(0, [], "no_candidates"),
  frame(3, [record({ data_quality: ["warmup"] })]),
  frame(30, [
    record({ state: "no_event", action: "none", score: 0.8, data_quality: [] }),
    record({ object_id: 5, data_quality: ["inactive_candidate", "missing_detection"] }),
    record({ person_ids: [2], data_quality: ["identity_history", "possible_id_switch"] }),
  ]),
  frame(60, [
    record({ state: "forecast", action: "pickup", score: 0.91, threshold: 0.7, observation_time_s: 2.4 }),
    record({ state: "below_threshold", action: "handover", score: 0.42, threshold: 0.6, person_ids: [1, 2], observation_time_s: 2.4 }),
  ]),
];

describe("parseForecastNdjson", () => {
  it("reads header, frames and the end record", () => {
    const output = parseForecastNdjson(ndjson([header, ...frames, { record_type: "end", complete: true, forecast_frames: 4 }]));
    expect(output.frames).toHaveLength(4);
    expect(output.complete).toBe(true);
  });

  it("marks output without an end record as incomplete", () => {
    expect(parseForecastNdjson(ndjson([header, ...frames])).complete).toBe(false);
  });

  it("rejects other formats", () => {
    expect(() => parseForecastNdjson(ndjson([{ ...header, format_version: "forecast-v2" }]))).toThrow(/Unsupported/);
    expect(() => parseForecastNdjson("{bad\n")).toThrow(/not valid JSON/);
  });
});

describe("schema validation", () => {
  it("accepts every fixture frame and record", () => {
    for (const item of frames) {
      expect(isValidRuntimeRecord(item)).toBe(true);
      for (const forecast of item.forecasts) expect(isValidRuntimeRecord(forecast)).toBe(true);
    }
  });

  it("rejects records that break the runtime contract", () => {
    const percent = frame(90, [record({ state: "forecast", action: "pickup", score: 91, threshold: 0.7 })]);
    expect(() => parseForecastNdjson(ndjson([header, percent]))).toThrow(/runtime-forecast.schema.json/);
    expect(isValidRuntimeRecord(record({ state: "insufficient_data", score: 0.5 }))).toBe(false);
    expect(isValidRuntimeRecord(record({ state: "no_event", action: null, score: 0.5 }))).toBe(false);
    expect(isValidRuntimeRecord({ ...record({}), probability: 0.5 })).toBe(false);
  });
});

describe("summarizeForecasts", () => {
  const output = parseForecastNdjson(ndjson([header, ...frames, { record_type: "end", complete: true, forecast_frames: 4 }]));

  it("keeps no_event and insufficient_data as different states", () => {
    const summary = summarizeForecasts(output, new Set(["pickup", "handover"]));
    expect(summary.counts).toEqual({ forecast: 1, below_threshold: 1, no_event: 1, insufficient_data: 3, expired: 0 });
    expect(summary.framesWithoutCandidates).toBe(1);
  });

  it("reports warm-up, disappeared objects and ID changes as insufficient-data reasons", () => {
    const flags = summarizeForecasts(output, new Set(["pickup", "handover"])).insufficientReasons.map((r) => r.flag);
    expect(flags).toEqual(expect.arrayContaining(["warmup", "inactive_candidate", "missing_detection", "possible_id_switch", "identity_history"]));
  });

  it("applies the action display filter only to pickup/handover outcomes", () => {
    const summary = summarizeForecasts(output, new Set(["pickup"]));
    expect(summary.events.map((e) => e.action)).toEqual(["pickup"]);
    expect(summary.counts.below_threshold).toBe(0);
    expect(summary.counts.insufficient_data).toBe(3);
    expect(summary.counts.no_event).toBe(1);
  });
});

describe("describeScore", () => {
  it("never formats the score as a percentage", () => {
    const text = describeScore({ score: 0.91, threshold: 0.7 });
    expect(text).toBe("score 0.91 (threshold 0.70)");
    expect(text).not.toContain("%");
    expect(describeScore({ score: null, threshold: null })).toBe("no score");
  });
});

describe("parseErrorDetail", () => {
  it("reads string, structured 503 and validation-list details", () => {
    expect(parseErrorDetail("Job not found.")).toEqual({ message: "Job not found.", code: null });
    expect(parseErrorDetail({ code: "model_not_found", message: "GRU model is not installed." })).toEqual({
      message: "GRU model is not installed.",
      code: "model_not_found",
    });
    expect(parseErrorDetail([{ loc: ["body", "source_id"], msg: "String should match pattern" }]).message).toBe(
      "Invalid request: source_id: String should match pattern"
    );
  });
});
