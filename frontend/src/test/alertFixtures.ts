// Test fixtures that validate against alert.schema.json and runtime-forecast.schema.json.
// Test-only: excluded from the application build (tsconfig.app.json).
import { DEFAULT_ALERT_SETTINGS, type AlertResource } from "../api/aa/alerts";
import type { ForecastRecord } from "../api/aa/forecasts";

export function forecastFixture(overrides: Partial<ForecastRecord> = {}): ForecastRecord {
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

export function alertFixture(overrides: Partial<AlertResource> = {}): AlertResource {
  return {
    id: "a1", source_kind: "file", run_id: "job1", source_id: "job1", forecast: forecastFixture(),
    last_forecast: forecastFixture({ forecast_id: "job1/30/7/3/1/v1/abababababab", frame_id: 30, observation_time_s: 3, horizon_end_time_s: 4, score: 0.93 }),
    forecast_count: 3, peak_score: 0.93, policy_version: "alert-group-v1:abc", policy: { ...DEFAULT_ALERT_SETTINGS, enabled: true },
    confirmation: { status: "unreviewed", revision: 0, reviewed_at: null, reviewer: null, note: null }, review_history: [],
    clip: {
      state: "ready", url: "/api/alerts/a1/clip", error_code: null, requested_start_s: -0.6, requested_end_s: 6.4, start_s: 0,
      end_s: 6.4, pre_roll_complete: false, post_roll_complete: true, fps: 10, frames: 65, width: 960, height: 540,
      sample_timestamps_s: [], gaps_s: [], codec: "h264",
    },
    created_at: "2026-12-10T10:00:01+00:00", updated_at: "2026-12-10T10:00:09+00:00",
    ...overrides,
  };
}

/** A fetch Response with JSON body and optional headers. */
export function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });
}
