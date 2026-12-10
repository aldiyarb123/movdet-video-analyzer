// Live camera WebSocket (DIP-56): GET ws /api/cameras/{id}/stream.
//
// Message types follow the actual backend (src/backend/camera_api.py,
// src/backend/cameras.py, src/vision/live_capture.py, src/vision/frame_processing.py);
// forecasts follow docs/schemas/action-anticipation/runtime-forecast.schema.json.
//
// Protocol: the server sends at most one unacknowledged frame per client. The client
// decodes and draws that frame, then sends {"type":"ack", sequence, frame_id,
// connection_id} with the exact integers of that frame. Status heartbeats arrive on
// every change and every 0.5 s. Terminal statuses are followed by close 1000.

import type { ForecastFrame, ForecastRecord } from "./aa/forecasts";
import type { CameraMetrics, CameraStatus } from "./cameras";
import { API_BASE_URL } from "./http";

export type CameraStatusMessage = CameraStatus & { type: "status" };

/** Current DIP-49 detection; box in original-frame pixels, xyxy (file API uses xywh). */
export interface LiveDetection {
  track_id: number | null;
  class: string;
  confidence: number;
  box_xyxy: [number, number, number, number];
}

export interface LiveKeypoint {
  x: number;
  y: number;
  confidence: number;
}

/** Current sampled DIP-52 pose; keypoints in original-frame pixels. */
export interface LivePose {
  track_id: number;
  keypoints: LiveKeypoint[];
  match_iou: number;
  data_quality: string[];
}

export interface LiveInteraction {
  object_id: number;
  person_ids: number[];
  object_class: string;
  data_quality: string[];
  ready: boolean;
  history_count: number;
}

/** Same-frame anticipation metadata: disabled/not_sampled, or the forecast frame without its forecasts. */
export type LiveAnticipation =
  | { state: "disabled" | "not_sampled" }
  | Omit<ForecastFrame, "forecasts">;

export interface CameraFrameMessage {
  type: "frame";
  camera_id: string;
  camera_source_id: string;
  /** "SESSION/connection-N": observation namespace and tracker/history boundary. */
  source_id: string;
  connection_id: number;
  sequence: number;
  frame_id: number;
  timestamp_s: number;
  timestamp_source: string;
  captured_at: string;
  published_at: string;
  /** Original processed image size (coordinates of boxes and keypoints). */
  width: number;
  height: number;
  /** JPEG size after proportional downscaling. */
  preview_width: number;
  preview_height: number;
  jpeg_base64: string;
  image_format: "jpeg";
  detections: LiveDetection[];
  poses: LivePose[];
  interactions: LiveInteraction[];
  data_quality: string[];
  feature_sampled: boolean;
  forecasts: ForecastRecord[];
  anticipation: LiveAnticipation;
  /** DIP-60, present when alerts are enabled: history references, not new notifications. */
  alert_ids?: string[];
  delivery_skipped: number;
  /** Remaining server freshness budget at serialization, before network transit. */
  fresh_for_ms: number;
  metrics: Partial<CameraMetrics>;
  latency_origin: string;
  sensor_timestamp_available: boolean;
}

export interface AckMessage {
  type: "ack";
  sequence: number;
  frame_id: number;
  connection_id: number;
}

export function ackFor(frame: Pick<CameraFrameMessage, "sequence" | "frame_id" | "connection_id">): AckMessage {
  return { type: "ack", sequence: frame.sequence, frame_id: frame.frame_id, connection_id: frame.connection_id };
}

/** Decoded JPEG; the frame handler owns it and must close() it. */
export interface DecodedImage {
  width: number;
  height: number;
  close(): void;
}

export type SocketState = "connecting" | "open" | "retrying" | "ended";

export interface StreamHandlers {
  onStatus: (status: CameraStatusMessage) => void;
  /** Draw the frame; the ACK is sent after this returns (or its promise resolves). */
  onFrame: (frame: CameraFrameMessage, image: DecodedImage) => void | Promise<void>;
  onSocket: (state: SocketState, reason: string | null) => void;
}

/** Minimal WebSocket surface, so tests can inject a fake. */
export interface WebSocketLike {
  readonly readyState: number;
  onopen: ((event: unknown) => void) | null;
  onmessage: ((event: { data: unknown }) => void) | null;
  onclose: ((event: { code: number; reason: string }) => void) | null;
  onerror: ((event: unknown) => void) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export interface StreamDeps {
  createSocket: (url: string) => WebSocketLike;
  decode: (frame: CameraFrameMessage) => Promise<DecodedImage>;
  schedule: (callback: () => void, ms: number) => unknown;
  cancel: (handle: unknown) => void;
}

const OPEN = 1;
const RETRY_DELAYS_MS = [500, 1000, 2000, 4000, 5000];

export function streamUrl(cameraId: string, location: Pick<Location, "protocol" | "host"> = window.location): string {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  return `${scheme}://${location.host}${API_BASE_URL}/cameras/${encodeURIComponent(cameraId)}/stream`;
}

function decodeBase64Jpeg(frame: CameraFrameMessage): Promise<DecodedImage> {
  const binary = atob(frame.jpeg_base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return createImageBitmap(new Blob([bytes], { type: "image/jpeg" }));
}

const browserDeps = (): StreamDeps => ({
  createSocket: (url) => new WebSocket(url) as unknown as WebSocketLike,
  decode: decodeBase64Jpeg,
  schedule: (callback, ms) => window.setTimeout(callback, ms),
  cancel: (handle) => window.clearTimeout(handle as number),
});

/** One viewer connection per camera; reconnects the WebSocket until the camera ends. */
export class CameraStreamClient {
  readonly cameraId: string;
  private readonly handlers: StreamHandlers;
  private readonly deps: StreamDeps;
  private socket: WebSocketLike | null = null;
  private closed = false;
  private retries = 0;
  private retryHandle: unknown = null;
  private busy = false;
  private queued: CameraFrameMessage | null = null;

  constructor(cameraId: string, handlers: StreamHandlers, deps: StreamDeps) {
    this.cameraId = cameraId;
    this.handlers = handlers;
    this.deps = deps;
    this.connect();
  }

  private connect() {
    if (this.closed) return;
    this.handlers.onSocket("connecting", null);
    const socket = this.deps.createSocket(streamUrl(this.cameraId, this.location()));
    this.socket = socket;
    socket.onopen = () => {
      if (socket !== this.socket) return;
      this.retries = 0;
      this.handlers.onSocket("open", null);
    };
    socket.onmessage = (event) => {
      if (socket !== this.socket || typeof event.data !== "string") return;
      let message: { type?: unknown };
      try {
        message = JSON.parse(event.data) as { type?: unknown };
      } catch {
        return;
      }
      if (message.type === "status") this.handlers.onStatus(message as CameraStatusMessage);
      else if (message.type === "frame") this.enqueue(message as CameraFrameMessage, socket);
    };
    socket.onerror = () => undefined; // onclose follows and decides what to do
    socket.onclose = (event) => {
      if (socket !== this.socket) return;
      this.socket = null;
      this.queued = null;
      if (this.closed) return;
      if (event.code === 1000) {
        this.handlers.onSocket("ended", "The camera session ended.");
      } else if (event.code === 1008) {
        // Policy errors (unknown session, client limit, origin, protocol) are not retried.
        this.handlers.onSocket("ended", event.reason || "The server refused the viewer connection.");
      } else {
        this.scheduleRetry();
      }
    };
  }

  private location(): Pick<Location, "protocol" | "host"> {
    return typeof window === "undefined" ? { protocol: "http:", host: "localhost" } : window.location;
  }

  private scheduleRetry() {
    const delay = RETRY_DELAYS_MS[Math.min(this.retries, RETRY_DELAYS_MS.length - 1)];
    this.retries++;
    this.handlers.onSocket("retrying", `Viewer connection lost; retrying in ${(delay / 1000).toFixed(1)} s.`);
    this.retryHandle = this.deps.schedule(() => {
      this.retryHandle = null;
      this.connect();
    }, delay);
  }

  /** Frames are handled one at a time; the server never sends a second one before the ACK. */
  private enqueue(frame: CameraFrameMessage, socket: WebSocketLike) {
    if (this.busy) {
      this.queued = frame;
      return;
    }
    void this.process(frame, socket);
  }

  private async process(frame: CameraFrameMessage, socket: WebSocketLike) {
    this.busy = true;
    try {
      let image: DecodedImage | null = null;
      try {
        image = await this.deps.decode(frame);
      } catch {
        image = null;
      }
      if (image) {
        if (this.closed || socket !== this.socket) {
          image.close();
        } else {
          try {
            await this.handlers.onFrame(frame, image);
          } catch {
            image.close();
          }
        }
      }
      // ACK after drawing (or after discarding an undecodable frame) so the
      // server can send the next one; never for a socket that is gone.
      if (!this.closed && socket === this.socket && socket.readyState === OPEN) {
        socket.send(JSON.stringify(ackFor(frame)));
      }
    } finally {
      this.busy = false;
      const next = this.queued;
      this.queued = null;
      if (next && this.socket) void this.process(next, this.socket);
    }
  }

  close() {
    this.closed = true;
    if (this.retryHandle !== null) this.deps.cancel(this.retryHandle);
    const socket = this.socket;
    this.socket = null;
    this.queued = null;
    if (socket) {
      socket.onmessage = null;
      socket.onclose = null;
      socket.close(1000, "Viewer closed");
    }
  }
}

const activeStreams = new Map<string, CameraStreamClient>();

/**
 * Open the viewer stream of a camera. An existing stream for the same camera in
 * this tab is closed first, so reopening the screen never duplicates connections.
 */
export function openCameraStream(
  cameraId: string,
  handlers: StreamHandlers,
  deps: StreamDeps = browserDeps()
): () => void {
  activeStreams.get(cameraId)?.close();
  const client = new CameraStreamClient(cameraId, handlers, deps);
  activeStreams.set(cameraId, client);
  return () => {
    client.close();
    if (activeStreams.get(cameraId) === client) activeStreams.delete(cameraId);
  };
}

/** Number of open viewer streams in this tab (for diagnostics and tests). */
export function activeStreamCount(): number {
  return activeStreams.size;
}
