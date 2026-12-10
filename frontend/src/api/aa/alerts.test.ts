// Fixtures follow alert.schema.json and runtime-forecast.schema.json.
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import schemaCopy from "./alert.schema.json";
import {
  DEFAULT_ALERT_SETTINGS,
  alertQuery,
  asAlertPage,
  getAlert,
  isValidAlert,
  listAlerts,
  type AlertResource,
} from "./alerts";
import type { ForecastRecord } from "./forecasts";

const DOCS_SCHEMA = new URL("../../../../docs/schemas/action-anticipation/alert.schema.json", import.meta.url);

function forecastFixture(overrides: Partial<ForecastRecord> = {}): ForecastRecord {
  return {
    source_id: "job1", frame_id: 24, model_version: "v1", device: "cpu", artifact_purpose: "trained", data_quality: [],
    latency_ms: { forward_ms: 1, inference_ms: 2, total_processing_ms: 30, capture_to_issue_ms: null },
    forecast_id: "job1/24/7/3/1/v1/abababababab", object_id: 7, person_ids: [3], object_class: "laptop",
    observation_time_s: 2.4, timestamp_source: "pts", issued_at: "2026-12-10T10:00:00+00:00", horizon_s: 1,
    horizon_end_time_s: 3.4, remaining_horizon_s: null, state: "forecast", action: "pickup", score: 0.81, threshold: 0.7,
    score_kind: "softmax_score_not_verified_probability", weights_sha256: "ab".repeat(32), schema_version: "interaction-v1",
    ...overrides,
  };
}

function alertFixture(overrides: Partial<AlertResource> = {}): AlertResource {
  const first = forecastFixture();
  return {
    id: "a1", source_kind: "file", run_id: "job1", source_id: "job1", forecast: first,
    last_forecast: forecastFixture({ forecast_id: "job1/30/7/3/1/v1/abababababab", frame_id: 30, observation_time_s: 3, horizon_end_time_s: 4, score: 0.93 }),
    forecast_count: 3, peak_score: 0.93, policy_version: "alert-group-v1:abc", policy: { ...DEFAULT_ALERT_SETTINGS, enabled: true },
    confirmation: { status: "unreviewed", revision: 0, reviewed_at: null, reviewer: null, note: null }, review_history: [],
    clip: {
      state: "ready", url: "/api/alerts/a1/clip", error_code: null, requested_start_s: -0.6, requested_end_s: 6.4, start_s: 0,
      end_s: 6.4, pre_roll_complete: false, post_roll_complete: true, fps: 10, frames: 65, width: 960, height: 540,
      sample_timestamps_s: [0, 0.1], gaps_s: [], codec: "h264",
    },
    created_at: "2026-12-10T10:00:01+00:00", updated_at: "2026-12-10T10:00:09+00:00",
    ...overrides,
  };
}

describe("alert schema copy", () => {
  it("is identical to docs/schemas/action-anticipation/alert.schema.json", () => {
    expect(schemaCopy).toEqual(JSON.parse(readFileSync(DOCS_SCHEMA, "utf8")));
  });
});

describe("alert validation", () => {
  it("accepts a schema-conformant alert", () => {
    expect(isValidAlert(alertFixture())).toBe(true);
  });

  it("rejects unknown enums, missing fields and invalid first forecasts", () => {
    expect(isValidAlert({ ...alertFixture(), source_kind: "stream" })).toBe(false);
    const { clip: _clip, ...withoutClip } = alertFixture();
    void _clip;
    expect(isValidAlert(withoutClip)).toBe(false);
    expect(isValidAlert(alertFixture({ forecast: { ...forecastFixture(), score: 81 } }))).toBe(false);
    expect(isValidAlert(alertFixture({ policy: { ...DEFAULT_ALERT_SETTINGS, max_clip_s: 99 } }))).toBe(false);
  });

  it("reads a page and its cursor", () => {
    const page = asAlertPage({ schema_version: "alerts-v1", alerts: [alertFixture()], next_cursor: "c2" });
    expect(page.alerts[0].forecast.score).toBe(0.81);
    expect(page.next_cursor).toBe("c2");
    expect(() => asAlertPage({ schema_version: "alerts-v2", alerts: [], next_cursor: null })).toThrow();
  });
});

describe("requests", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("builds query strings and omits empty filters", () => {
    expect(alertQuery({ source_kind: "file", run_id: "job1", action: undefined, model_version: "" }, 50, "abc")).toBe(
      "?source_kind=file&run_id=job1&limit=50&cursor=abc"
    );
    expect(alertQuery({ since: "2026-12-10T00:00:00+05:00" })).toBe("?since=2026-12-10T00%3A00%3A00%2B05%3A00");
    expect(alertQuery({})).toBe("");
  });

  it("lists alerts of a run and reports 404/422 details", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ schema_version: "alerts-v1", alerts: [alertFixture()], next_cursor: null })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Alert not found." }), { status: 404 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Timestamp must include a timezone" }), { status: 422 }));
    vi.stubGlobal("fetch", fetchMock);
    const page = await listAlerts({ source_kind: "file", run_id: "job1" });
    expect(fetchMock.mock.calls[0][0]).toBe("/api/alerts?source_kind=file&run_id=job1&limit=50");
    expect(page.alerts).toHaveLength(1);
    await expect(getAlert("missing")).rejects.toMatchObject({ status: 404, message: "Alert not found." });
    await expect(listAlerts({ since: "2026-12-10T00:00:00" })).rejects.toMatchObject({ status: 422 });
  });
});
