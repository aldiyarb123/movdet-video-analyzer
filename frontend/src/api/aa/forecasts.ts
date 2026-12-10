// Read-only file-job forecasts: GET /api/jobs/{id}/forecasts (DIP-58).
//
// Forecast and frame records are typed and validated strictly against
// runtime-forecast.schema.json (forecast-v1), copied from
// docs/schemas/action-anticipation/ on the DIP-58-team-integration branch.
// The older docs/schemas/action-anticipation/forecast.schema.json (DIP-47)
// differs from the runtime output and is not used here.
// The schema does not cover the JSONL header/end lines; only their
// record_type, format_version and complete/forecast_frames are read.

import Ajv2020 from "ajv/dist/2020";
import { ApiError, request } from "../http";
import type { HorizonS, InferenceDevice } from "../jobs";
import { SCORE_KIND } from "./models";
import runtimeForecastSchema from "./runtime-forecast.schema.json";

export type ForecastState = "forecast" | "below_threshold" | "no_event" | "insufficient_data" | "expired";
export type ForecastAction = "pickup" | "handover";

export const FORECAST_STATES: readonly ForecastState[] = [
  "forecast",
  "below_threshold",
  "no_event",
  "insufficient_data",
  "expired",
];

export interface ForecastLatency {
  forward_ms: number;
  inference_ms: number;
  total_processing_ms: number;
  /** Live cameras only; null for files. */
  capture_to_issue_ms: number | null;
}

/** $defs/forecast: one candidate (object + one or two people) and horizon. */
export interface ForecastRecord {
  source_id: string;
  frame_id: number;
  model_version: string;
  device: InferenceDevice;
  artifact_purpose: "trained" | "test_fixture";
  data_quality: string[];
  latency_ms: ForecastLatency;
  forecast_id: string;
  object_id: number;
  person_ids: number[];
  object_class: string;
  observation_time_s: number;
  timestamp_source: string;
  /** UTC date-time after inference; never source-video seconds or a contact time. */
  issued_at: string;
  horizon_s: HorizonS;
  horizon_end_time_s: number;
  remaining_horizon_s: number | null;
  state: ForecastState;
  /** pickup/handover for forecast/below_threshold, "none" for no_event, null for insufficient_data. */
  action: ForecastAction | "none" | null;
  score: number | null;
  threshold: number | null;
  score_kind: typeof SCORE_KIND;
  weights_sha256: string;
  schema_version: "interaction-v1";
}

/** $defs/frame */
export interface ForecastFrame {
  source_id: string;
  frame_id: number;
  model_version: string;
  device: InferenceDevice;
  artifact_purpose: "trained" | "test_fixture";
  data_quality: string[];
  latency_ms: ForecastLatency;
  record_type: "forecast_frame";
  timestamp_s: number;
  /** "no_candidates" is not a no-event decision. */
  state: "processed" | "no_candidates";
  forecasts: ForecastRecord[];
}

export interface ForecastOutput {
  frames: ForecastFrame[];
  /** False when the end record is missing (cancelled/failed/truncated output). */
  complete: boolean;
}

// validateFormats: false — "date-time" is informational; no ajv-formats dependency.
const ajv = new Ajv2020({ allErrors: false, strict: false, validateFormats: false });
const validateRuntimeRecord = ajv.compile(runtimeForecastSchema);

/** True when the record matches runtime-forecast.schema.json (forecast or forecast_frame). */
export function isValidRuntimeRecord(record: unknown): boolean {
  return validateRuntimeRecord(record) === true;
}

export function parseForecastNdjson(text: string): ForecastOutput {
  const lines = text.split(/\r?\n/).filter((line) => line.trim() !== "");
  const records = lines.map((line, index) => {
    try {
      return JSON.parse(line) as Record<string, unknown>;
    } catch {
      throw new ApiError("invalid_response", `Forecast line ${index + 1} is not valid JSON.`);
    }
  });
  const header = records[0];
  if (!header || header.record_type !== "schema") {
    throw new ApiError("invalid_response", "Forecast output does not start with a schema record.");
  }
  if (header.format_version !== "forecast-v1") {
    throw new ApiError("invalid_response", `Unsupported forecast format ${String(header.format_version)}.`);
  }
  const frames: ForecastFrame[] = [];
  records.forEach((record, index) => {
    if (record.record_type !== "forecast_frame") return;
    if (!isValidRuntimeRecord(record)) {
      const error = validateRuntimeRecord.errors?.[0];
      const where = error ? ` (${error.instancePath || "/"} ${error.message ?? ""})` : "";
      throw new ApiError("invalid_response", `Forecast line ${index + 1} does not match runtime-forecast.schema.json${where}.`);
    }
    frames.push(record as unknown as ForecastFrame);
  });
  const end = records.find((record) => record.record_type === "end");
  return { frames, complete: end?.complete === true && end.forecast_frames === frames.length };
}

/** 404 when anticipation was not enabled or no output exists; 409 while the job is not done. */
export async function getJobForecasts(jobId: string): Promise<ForecastOutput> {
  const response = await request(`/jobs/${encodeURIComponent(jobId)}/forecasts`);
  let text: string;
  try {
    text = await response.text();
  } catch {
    throw new ApiError("network", "The forecast output could not be downloaded.");
  }
  return parseForecastNdjson(text);
}

/** Human-readable reasons from DIP-52/58 data_quality flags. */
export const QUALITY_LABELS: Record<string, string> = {
  warmup: "warm-up: less than the feature history (3 s by default) observed",
  sparse_history: "too few good observations in the history window",
  identity_history: "a possible ID switch is inside the history window",
  possible_id_switch: "possible tracker ID switch (ID change)",
  inactive_candidate: "object or person not detected in this frame (disappeared)",
  missing_detection: "missing detection",
  missing_pose: "person pose not available",
  ambiguous_pose_match: "pose cannot be matched to one person",
  poor_visibility: "poor visibility of keypoints",
  time_gap: "time gap between samples",
  resolution_change: "frame resolution changed",
  invalid_feature: "invalid feature value",
  track_limit: "too many tracks",
  candidate_limit: "too many object/person candidates",
  unassociated_detection: "detection not associated with a track",
  missing_second_participant: "handover needs two people",
  latency_exceeds_horizon: "processing delay used up the horizon",
};

export function describeQuality(flag: string): string {
  return QUALITY_LABELS[flag] ?? flag;
}

/** The score is a softmax output, never a calibrated probability: no percent sign. */
export function describeScore(record: Pick<ForecastRecord, "score" | "threshold">): string {
  if (record.score === null) return "no score";
  const threshold = record.threshold === null ? "" : ` (threshold ${record.threshold.toFixed(2)})`;
  return `score ${record.score.toFixed(2)}${threshold}`;
}

export interface ForecastSummary {
  frames: number;
  framesWithoutCandidates: number;
  counts: Record<ForecastState, number>;
  /** Flags behind insufficient_data records, most frequent first. */
  insufficientReasons: Array<{ flag: string; count: number }>;
  /** forecast / below_threshold records of the shown actions, in time order. */
  events: ForecastRecord[];
  modelVersions: string[];
  artifactPurposes: string[];
  scoreKinds: string[];
}

/**
 * Summarise forecasts. `actions` is a display filter only (pickup/handover);
 * the backend always scores both and the filter is never sent to it.
 */
export function summarizeForecasts(output: ForecastOutput, actions: ReadonlySet<ForecastAction>): ForecastSummary {
  const counts = Object.fromEntries(FORECAST_STATES.map((state) => [state, 0])) as Record<ForecastState, number>;
  const reasons = new Map<string, number>();
  const events: ForecastRecord[] = [];
  const versions = new Set<string>();
  const purposes = new Set<string>();
  const kinds = new Set<string>();
  let withoutCandidates = 0;

  for (const frame of output.frames) {
    if (frame.state === "no_candidates") withoutCandidates++;
    versions.add(frame.model_version);
    purposes.add(frame.artifact_purpose);
    for (const record of frame.forecasts) {
      kinds.add(record.score_kind);
      const isEvent = record.action === "pickup" || record.action === "handover";
      if (isEvent && !actions.has(record.action as ForecastAction)) continue;
      counts[record.state] = (counts[record.state] ?? 0) + 1;
      if (record.state === "insufficient_data") {
        for (const flag of record.data_quality) reasons.set(flag, (reasons.get(flag) ?? 0) + 1);
      }
      if ((record.state === "forecast" || record.state === "below_threshold") && isEvent) events.push(record);
    }
  }

  return {
    frames: output.frames.length,
    framesWithoutCandidates: withoutCandidates,
    counts,
    insufficientReasons: [...reasons].map(([flag, count]) => ({ flag, count })).sort((a, b) => b.count - a.count),
    events: events.sort((a, b) => a.observation_time_s - b.observation_time_s || a.horizon_s - b.horizon_s),
    modelVersions: [...versions],
    artifactPurposes: [...purposes],
    scoreKinds: [...kinds],
  };
}
