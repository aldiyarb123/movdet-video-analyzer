// API client for analysis jobs. Types mirror src/backend/schemas.py
// (docs/api/openapi.json); screens use only the src/api modules to talk to the backend.

import type { AlertSettings } from "./aa/alerts";
import { API_BASE_URL, ApiError, isRecord, readJson, request } from "./http";

export { ApiError, type ApiErrorKind } from "./http";

export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";

export const TERMINAL_STATUSES: readonly JobStatus[] = ["done", "failed", "cancelled"];

export function isTerminal(status: JobStatus): boolean {
  return TERMINAL_STATUSES.includes(status);
}

export interface MotionSettings {
  min_displacement_px: number;
  window_frames: number;
}

export type TargetClass = "laptop" | "backpack" | "suitcase";
export type InferenceDevice = "cpu" | "mps" | "cuda:0";
export type HorizonS = 0.5 | 1 | 2;

/** DIP-52 pose/interaction features (opt-in). */
export interface FeatureSettings {
  enabled: boolean;
  pose_model: "yolo11n-pose.pt";
  pose_confidence: number;
  keypoint_confidence: number;
  sample_hz: number;
  history_s: number;
  max_gap_s: number;
  target_classes: TargetClass[];
}

/** DIP-58 GRU anticipation (opt-in; requires features). */
export interface AnticipationSettings {
  enabled: boolean;
  model_id: string;
  device: InferenceDevice;
  /** Unique subset of 0.5, 1 and 2 seconds. */
  horizons_s: HorizonS[];
}

/** Settings as stored with a job. features/anticipation are absent on a backend without DIP-52/58. */
export interface AnalysisSettings {
  classes: string[];
  confidence: number;
  tracker: "bytetrack" | "botsort";
  backend?: "yolo" | "mog2";
  single_object_class?: TargetClass | null;
  motion: MotionSettings;
  features?: FeatureSettings;
  anticipation?: AnticipationSettings;
  /** DIP-60 persistent alerts (opt-in); absent on a backend without DIP-60. */
  alerts?: AlertSettings;
}

/** Settings sent with a new job or camera; omitted fields get backend defaults. */
export type AnalysisSettingsInput = Omit<AnalysisSettings, "features" | "anticipation" | "alerts"> & {
  features?: Partial<FeatureSettings>;
  anticipation?: Partial<AnticipationSettings>;
  alerts?: Partial<AlertSettings>;
};

export interface JobSummary {
  frames: number;
  fps: number;
  tracks_total: number;
  tracks_moving: number;
}

export interface Job {
  id: string;
  status: JobStatus;
  /** 0..1, never decreases. */
  progress: number;
  error: string | null;
  filename: string;
  size_bytes: number;
  created_at: string;
  updated_at: string;
  settings: AnalysisSettings;
  summary: JobSummary | null;
}

/** One observation: [frame, x, y, width, height] in original-frame pixels. */
export type TrackBox = [number, number, number, number, number];

export interface Track {
  id: number;
  class: string;
  first_frame: number;
  last_frame: number;
  moving: boolean | null;
  displacement_px: number | null;
  boxes: TrackBox[];
  display_label?: string | null;
}

export function trackName(track: Pick<Track, "id" | "class" | "display_label">): string {
  return track.display_label ?? `#${track.id} ${track.class}`;
}

export interface TracksResponse {
  job_id: string;
  fps: number;
  frames: number;
  width: number;
  height: number;
  tracks: Track[];
}

export interface Health {
  status: "ok";
  processor: string;
}

const POLL_INTERVAL_MS = 1000;

const STATUSES: readonly string[] = ["queued", "running", "done", "failed", "cancelled"];

function asJob(data: unknown): Job {
  if (
    !isRecord(data) ||
    typeof data.id !== "string" ||
    typeof data.status !== "string" ||
    !STATUSES.includes(data.status) ||
    typeof data.progress !== "number"
  ) {
    throw new ApiError("invalid_response", "API returned an invalid job.");
  }
  return data as unknown as Job;
}

function asTracks(data: unknown): TracksResponse {
  if (
    !isRecord(data) ||
    typeof data.fps !== "number" ||
    typeof data.width !== "number" ||
    typeof data.height !== "number" ||
    typeof data.frames !== "number" ||
    !Array.isArray(data.tracks)
  ) {
    throw new ApiError("invalid_response", "API returned invalid tracks.");
  }
  return data as unknown as TracksResponse;
}

export async function createJob(video: File, settings: AnalysisSettingsInput): Promise<Job> {
  const formData = new FormData();
  formData.append("video", video);
  formData.append("settings", JSON.stringify(settings));
  const response = await request("/jobs", { method: "POST", body: formData });
  return asJob(await readJson(response));
}

export async function getJob(jobId: string, signal?: AbortSignal): Promise<Job> {
  const response = await request(`/jobs/${encodeURIComponent(jobId)}`, { signal });
  return asJob(await readJson(response));
}

/** History, newest first. */
export async function listJobs(): Promise<Job[]> {
  const data = await readJson(await request("/jobs"));
  if (!isRecord(data) || !Array.isArray(data.jobs)) {
    throw new ApiError("invalid_response", "API returned an invalid job list.");
  }
  return data.jobs.map(asJob);
}

export async function cancelJob(jobId: string): Promise<Job> {
  const response = await request(`/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
  return asJob(await readJson(response));
}

/** Tracks of a finished job (HTTP 409 while the job is not done). */
export async function getTracks(jobId: string, signal?: AbortSignal): Promise<TracksResponse> {
  const response = await request(`/jobs/${encodeURIComponent(jobId)}/tracks`, { signal });
  return asTracks(await readJson(response));
}

export async function getHealth(): Promise<Health> {
  const data = await readJson(await request("/health"));
  if (!isRecord(data) || typeof data.processor !== "string") {
    throw new ApiError("invalid_response", "API returned an invalid health response.");
  }
  return data as unknown as Health;
}

/** URL of the uploaded video, used directly as <video src>. */
export function jobVideoUrl(jobId: string): string {
  return `${API_BASE_URL}/jobs/${encodeURIComponent(jobId)}/video`;
}

export interface JobWatchHandlers {
  onUpdate: (job: Job) => void;
  /** Called once when the job cannot be followed any more (network/HTTP error). */
  onError: (error: ApiError) => void;
}

/**
 * Follow a job until it reaches done/failed/cancelled.
 * Uses Server-Sent Events (/events) and falls back to polling GET /jobs/{id}
 * if the stream breaks before a terminal status. Returns a stop function.
 */
export function watchJob(jobId: string, handlers: JobWatchHandlers): () => void {
  let stopped = false;
  let source: EventSource | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const abort = new AbortController();

  const stop = () => {
    stopped = true;
    source?.close();
    source = null;
    if (timer !== null) clearTimeout(timer);
    abort.abort();
  };

  const deliver = (job: Job): boolean => {
    if (stopped) return true;
    handlers.onUpdate(job);
    if (isTerminal(job.status)) {
      stop();
      return true;
    }
    return false;
  };

  const fail = (error: unknown) => {
    if (stopped) return;
    stop();
    handlers.onError(
      error instanceof ApiError
        ? error
        : new ApiError("network", "Lost connection to the API server.")
    );
  };

  const poll = async () => {
    if (stopped) return;
    try {
      const job = await getJob(jobId, abort.signal);
      if (!deliver(job)) timer = setTimeout(poll, POLL_INTERVAL_MS);
    } catch (error) {
      fail(error);
    }
  };

  if (typeof EventSource === "undefined") {
    void poll();
    return stop;
  }

  source = new EventSource(`${API_BASE_URL}/jobs/${encodeURIComponent(jobId)}/events`);
  source.addEventListener("job", (event) => {
    try {
      deliver(asJob(JSON.parse((event as MessageEvent<string>).data)));
    } catch (error) {
      fail(error);
    }
  });
  source.onerror = () => {
    // The server closes the stream after a terminal status; any other break
    // (proxy, network, unknown job) is resolved by polling the job resource.
    source?.close();
    source = null;
    void poll();
  };

  return stop;
}
