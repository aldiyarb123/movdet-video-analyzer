// Camera sessions (DIP-56): types mirror src/backend/camera_models.py.
// Live frames over WebSocket belong to DIP-59; this module covers sources,
// start with settings, status and stop.

import { ApiError, isRecord, postJson, readJson, request } from "./http";
import type { AnalysisSettings, AnalysisSettingsInput, InferenceDevice } from "./jobs";

export interface CameraSourceInfo {
  id: string;
  kind: "webcam" | "rtsp";
  label: string;
}

export type CameraState = "starting" | "connecting" | "streaming" | "reconnecting" | "stopping" | "stopped" | "failed";

export const TERMINAL_CAMERA_STATES: readonly CameraState[] = ["stopped", "failed"];

/** Request body of POST /api/cameras; omitted fields get backend defaults. */
export interface CameraStartInput {
  source_id: string;
  settings?: AnalysisSettingsInput;
  /** Device for vision processing; the GRU device is settings.anticipation.device. */
  device?: InferenceDevice;
}

export interface CameraStart {
  source_id: string;
  settings: AnalysisSettings;
  device: InferenceDevice;
  capture_width: number;
  capture_height: number;
  preview_max_edge: number;
  jpeg_quality: number;
  max_frame_age_s: number;
  open_timeout_s: number;
  read_timeout_s: number;
  reconnect_min_s: number;
  reconnect_max_s: number;
}

export interface CameraMetrics {
  captured_frames: number;
  processed_frames: number;
  inferred_frames: number;
  dropped_capture_frames: number;
  dropped_stale_frames: number;
  dropped_output_frames: number;
  read_failures: number;
  reconnects: number;
  capture_fps: number;
  processing_fps: number;
  pipeline_latency_ms: number | null;
  pipeline_p95_ms: number | null;
  last_frame_age_ms: number | null;
  ack_samples: number;
  ack_latency_ms: number | null;
  ack_p95_ms: number | null;
}

export interface CameraStatus {
  id: string;
  source_id: string;
  status: CameraState;
  connection_id: number;
  error_code: string | null;
  stale: boolean;
  has_frame: boolean;
  forced_stop: boolean;
  settings: CameraStart;
  metrics: CameraMetrics;
}

function asStatus(data: unknown): CameraStatus {
  if (!isRecord(data) || typeof data.id !== "string" || typeof data.status !== "string" || !isRecord(data.settings)) {
    throw new ApiError("invalid_response", "API returned an invalid camera status.");
  }
  return data as unknown as CameraStatus;
}

export async function listCameraSources(): Promise<CameraSourceInfo[]> {
  const data = await readJson(await request("/cameras/sources"));
  if (!isRecord(data) || !Array.isArray(data.sources)) {
    throw new ApiError("invalid_response", "API returned an invalid camera source list.");
  }
  return data.sources as CameraSourceInfo[];
}

/**
 * 404 unknown source, 409 another camera is active, 422 invalid settings, 503 model/device.
 * A full CameraStart (from a previous session's status) restarts with the same settings.
 */
export async function startCamera(body: CameraStartInput | CameraStart): Promise<CameraStatus> {
  return asStatus(await readJson(await postJson("/cameras", body)));
}

export async function getCamera(cameraId: string): Promise<CameraStatus> {
  return asStatus(await readJson(await request(`/cameras/${encodeURIComponent(cameraId)}`)));
}

export async function listCameras(): Promise<CameraStatus[]> {
  const data = await readJson(await request("/cameras"));
  if (!isRecord(data) || !Array.isArray(data.cameras)) {
    throw new ApiError("invalid_response", "API returned an invalid camera list.");
  }
  return data.cameras.map(asStatus);
}

export async function stopCamera(cameraId: string): Promise<CameraStatus> {
  return asStatus(await readJson(await request(`/cameras/${encodeURIComponent(cameraId)}/stop`, { method: "POST" })));
}
