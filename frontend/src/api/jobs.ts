// API client for analysis jobs. Types mirror src/backend/schemas.py
// (docs/api/openapi.json); screens use only this module to talk to the backend.

export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";

export const TERMINAL_STATUSES: readonly JobStatus[] = ["done", "failed", "cancelled"];

export function isTerminal(status: JobStatus): boolean {
  return TERMINAL_STATUSES.includes(status);
}

export interface MotionSettings {
  min_displacement_px: number;
  window_frames: number;
}

export interface AnalysisSettings {
  classes: string[];
  confidence: number;
  tracker: "bytetrack" | "botsort";
  backend?: "yolo" | "mog2";
  motion: MotionSettings;
}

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

export type ApiErrorKind = "network" | "http" | "invalid_response";

/** Error raised by every function of this module. */
export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number | null;

  constructor(kind: ApiErrorKind, message: string, status: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.status = status;
  }
}

const API_BASE_URL = "/api";
const POLL_INTERVAL_MS = 1000;

async function request(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, init);
  } catch {
    throw new ApiError(
      "network",
      "Cannot connect to the API server. Check that the backend is running."
    );
  }

  if (!response.ok) {
    let message = `Request failed (HTTP ${response.status}).`;
    try {
      const data: unknown = await response.json();
      if (typeof data === "object" && data !== null && "detail" in data) {
        const detail = (data as { detail: unknown }).detail;
        if (typeof detail === "string") message = detail;
      }
    } catch {
      // Keep the HTTP status message if the body is not JSON.
    }
    throw new ApiError("http", message, response.status);
  }
  return response;
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new ApiError("invalid_response", "API returned a response that is not JSON.");
  }
}

const STATUSES: readonly string[] = ["queued", "running", "done", "failed", "cancelled"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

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

export async function createJob(video: File, settings: AnalysisSettings): Promise<Job> {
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
