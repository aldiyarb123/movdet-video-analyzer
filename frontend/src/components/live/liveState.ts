// View state of the live camera screen (DIP-59), as a pure reducer.
// Rules from docs/action-anticipation/dip-56.md: clear overlays on connection
// change, stop, failure, stale status, WebSocket close or heartbeat loss, and
// expire a displayed frame locally within its fresh_for_ms budget.

import type { CameraFrameMessage, CameraStatusMessage, SocketState } from "../../api/cameraStream";
import type { CameraStatus } from "../../api/cameras";

/** A received frame without its JPEG payload (the image is kept separately). */
export type LiveFrame = Omit<CameraFrameMessage, "jpeg_base64">;

export function withoutJpeg(frame: CameraFrameMessage): LiveFrame {
  const copy: Partial<CameraFrameMessage> = { ...frame };
  delete copy.jpeg_base64;
  return copy as LiveFrame;
}

export interface LiveStats {
  startedAt: number;
  frames: number;
  discarded: number;
  skipped: number;
  socketRetries: number;
  connectionChanges: number;
  maxRenderMs: number;
}

export interface LiveState {
  status: CameraStatus | null;
  socket: SocketState;
  socketReason: string | null;
  frame: LiveFrame | null;
  receivedAt: number | null;
  lastMessageAt: number | null;
  /** Highest connection_id seen; older frames are never shown again. */
  connectionId: number | null;
  now: number;
  stats: LiveStats;
}

export type LiveEvent =
  | { type: "status"; status: CameraStatusMessage; now: number }
  | { type: "frame"; frame: LiveFrame; now: number; renderMs: number }
  | { type: "discard"; now: number }
  | { type: "socket"; state: SocketState; reason: string | null; now: number }
  | { type: "tick"; now: number };

/** No status heartbeat (sent every 0.5 s) for this long means the signal is lost. */
export const HEARTBEAT_TIMEOUT_MS = 2000;

export function initialLiveState(now: number): LiveState {
  return {
    status: null,
    socket: "connecting",
    socketReason: null,
    frame: null,
    receivedAt: null,
    lastMessageAt: null,
    connectionId: null,
    now,
    stats: { startedAt: now, frames: 0, discarded: 0, skipped: 0, socketRetries: 0, connectionChanges: 0, maxRenderMs: 0 },
  };
}

const CLOSED_STATES = new Set(["stopping", "stopped", "failed"]);

/** Whether a newly received frame may be drawn as current. */
export function acceptFrame(state: LiveState, frame: Pick<CameraFrameMessage, "connection_id">): boolean {
  if (state.connectionId !== null && frame.connection_id < state.connectionId) return false;
  const status = state.status;
  if (!status) return true;
  if (CLOSED_STATES.has(status.status)) return false;
  // After a disconnect, frames of that connection are no longer current.
  if (status.status === "reconnecting" && frame.connection_id <= status.connection_id) return false;
  return true;
}

function stripType(message: CameraStatusMessage): CameraStatus {
  const copy: Partial<CameraStatusMessage> = { ...message };
  delete copy.type;
  return copy as CameraStatus;
}

function withConnection(state: LiveState, connectionId: number): LiveState {
  if (state.connectionId === null) return { ...state, connectionId };
  if (connectionId <= state.connectionId) return state;
  return {
    ...state,
    connectionId,
    frame: null,
    receivedAt: null,
    stats: { ...state.stats, connectionChanges: state.stats.connectionChanges + 1 },
  };
}

export function liveReducer(state: LiveState, event: LiveEvent): LiveState {
  switch (event.type) {
    case "status": {
      const status = stripType(event.status);
      let next: LiveState = { ...state, status, lastMessageAt: event.now, now: event.now };
      if (status.connection_id > 0) next = withConnection(next, status.connection_id);
      if (CLOSED_STATES.has(status.status) || status.status === "reconnecting") {
        next = { ...next, frame: null, receivedAt: null };
      }
      return next;
    }
    case "frame": {
      const next = withConnection(state, event.frame.connection_id);
      return {
        ...next,
        frame: event.frame,
        receivedAt: event.now,
        lastMessageAt: event.now,
        now: event.now,
        stats: {
          ...next.stats,
          frames: next.stats.frames + 1,
          skipped: next.stats.skipped + event.frame.delivery_skipped,
          maxRenderMs: Math.max(next.stats.maxRenderMs, event.renderMs),
        },
      };
    }
    case "discard":
      return { ...state, lastMessageAt: event.now, now: event.now, stats: { ...state.stats, discarded: state.stats.discarded + 1 } };
    case "socket": {
      const retry = event.state === "retrying";
      const lostViewer = event.state !== "open";
      return {
        ...state,
        socket: event.state,
        socketReason: event.reason,
        now: event.now,
        frame: lostViewer ? null : state.frame,
        receivedAt: lostViewer ? null : state.receivedAt,
        lastMessageAt: event.state === "open" ? event.now : state.lastMessageAt,
        stats: retry ? { ...state.stats, socketRetries: state.stats.socketRetries + 1 } : state.stats,
      };
    }
    case "tick":
      return { ...state, now: event.now };
  }
}

export type LivePhase = "waiting" | "live" | "stale" | "reconnecting" | "no_signal" | "disconnected" | "stopped" | "failed";

export interface LiveView {
  phase: LivePhase;
  title: string;
  detail: string;
  /** live: image + overlays; dim: last image greyed, no overlays; none: nothing drawn. */
  image: "live" | "dim" | "none";
}

export function deriveView(state: LiveState): LiveView {
  const status = state.status;
  if (status?.status === "failed") {
    return { phase: "failed", title: "Camera failed", detail: status.error_code ?? "No error code.", image: "none" };
  }
  if (status && (status.status === "stopped" || status.status === "stopping")) {
    return { phase: "stopped", title: status.status === "stopping" ? "Stopping…" : "Camera stopped", detail: "", image: "none" };
  }
  if (state.socket === "ended") {
    return { phase: "disconnected", title: "Viewer disconnected", detail: state.socketReason ?? "", image: "none" };
  }
  if (state.socket === "retrying" || (state.socket === "connecting" && state.lastMessageAt !== null)) {
    return { phase: "disconnected", title: "Viewer connection lost", detail: state.socketReason ?? "Reconnecting…", image: "none" };
  }
  if (state.lastMessageAt !== null && state.now - state.lastMessageAt > HEARTBEAT_TIMEOUT_MS) {
    const seconds = ((state.now - state.lastMessageAt) / 1000).toFixed(1);
    return { phase: "no_signal", title: "No signal", detail: `No message from the server for ${seconds} s.`, image: "none" };
  }
  if (status?.status === "reconnecting") {
    return {
      phase: "reconnecting",
      title: "Signal lost — reconnecting",
      detail: status.error_code ? `Source error: ${status.error_code}` : "The source stopped delivering frames.",
      image: "none",
    };
  }
  const frame = state.frame;
  if (!frame || !status || (status.connection_id > 0 && frame.connection_id !== status.connection_id)) {
    const loading = !status || status.status === "starting";
    return {
      phase: "waiting",
      title: loading ? "Starting camera…" : status.status === "connecting" ? "Opening source…" : "Waiting for a frame…",
      detail: loading ? "Models initialise in the worker on the first start; this may take several seconds." : "",
      image: "none",
    };
  }
  if (status.stale) {
    return { phase: "stale", title: "Not live", detail: "The server marks the latest frame as stale.", image: "dim" };
  }
  if (state.receivedAt !== null && state.now - state.receivedAt > frame.fresh_for_ms) {
    return {
      phase: "stale",
      title: "Not live",
      detail: `Frame expired locally after its ${Math.round(frame.fresh_for_ms)} ms freshness budget.`,
      image: "dim",
    };
  }
  return { phase: "live", title: "Live", detail: "", image: "live" };
}
