import { describe, expect, it } from "vitest";
import type { CameraStatusMessage } from "../../api/cameraStream";
import { acceptFrame, deriveView, initialLiveState, liveReducer, type LiveFrame, type LiveState } from "./liveState";

function status(overrides: Partial<CameraStatusMessage> = {}): CameraStatusMessage {
  return {
    type: "status", id: "cam1", source_id: "webcam-0", status: "streaming", connection_id: 1, error_code: null,
    stale: false, has_frame: true, forced_stop: false,
    settings: {} as CameraStatusMessage["settings"], metrics: {} as CameraStatusMessage["metrics"],
    ...overrides,
  };
}

function frame(overrides: Partial<LiveFrame> = {}): LiveFrame {
  return {
    type: "frame", camera_id: "cam1", camera_source_id: "webcam-0", source_id: "cam1/connection-1",
    connection_id: 1, sequence: 1, frame_id: 3, timestamp_s: 0.3, timestamp_source: "capture_monotonic",
    captured_at: "", published_at: "", width: 1280, height: 720, preview_width: 960, preview_height: 540,
    image_format: "jpeg", detections: [], poses: [], interactions: [], data_quality: [], feature_sampled: false,
    forecasts: [], anticipation: { state: "disabled" }, delivery_skipped: 0, fresh_for_ms: 500, metrics: {},
    latency_origin: "opencv_read_return", sensor_timestamp_available: false,
    ...overrides,
  };
}

function run(events: Parameters<typeof liveReducer>[1][], start = 0): LiveState {
  return events.reduce(liveReducer, initialLiveState(start));
}

const open = { type: "socket", state: "open", reason: null, now: 0 } as const;

describe("live view state", () => {
  it("waits while the worker starts, then shows a fresh frame as live", () => {
    const waiting = run([open, { type: "status", status: status({ status: "starting", connection_id: 0, has_frame: false }), now: 10 }]);
    expect(deriveView(waiting)).toMatchObject({ phase: "waiting", image: "none" });
    const live = liveReducer(liveReducer(waiting, { type: "status", status: status(), now: 100 }), { type: "frame", frame: frame(), now: 120, renderMs: 4 });
    expect(deriveView(live)).toMatchObject({ phase: "live", image: "live" });
  });

  it("expires a displayed frame locally after fresh_for_ms", () => {
    const state = run([open, { type: "status", status: status(), now: 0 }, { type: "frame", frame: frame({ fresh_for_ms: 300 }), now: 10, renderMs: 1 }, { type: "status", status: status(), now: 250 }, { type: "tick", now: 320 }]);
    expect(deriveView(state)).toMatchObject({ phase: "stale", image: "dim" });
  });

  it("shows server-side stale frames as not live", () => {
    const state = run([open, { type: "status", status: status(), now: 0 }, { type: "frame", frame: frame(), now: 5, renderMs: 1 }, { type: "status", status: status({ stale: true }), now: 50 }]);
    expect(deriveView(state)).toMatchObject({ phase: "stale", image: "dim" });
  });

  it("clears the frame while reconnecting and ignores frames of the lost connection", () => {
    let state = run([open, { type: "status", status: status(), now: 0 }, { type: "frame", frame: frame(), now: 5, renderMs: 1 }]);
    state = liveReducer(state, { type: "status", status: status({ status: "reconnecting", error_code: "source_unavailable" }), now: 100 });
    expect(state.frame).toBeNull();
    expect(deriveView(state)).toMatchObject({ phase: "reconnecting", image: "none" });
    expect(acceptFrame(state, { connection_id: 1 })).toBe(false);
    expect(acceptFrame(state, { connection_id: 2 })).toBe(true);
  });

  it("clears overlays and counts a change of connection_id; older frames are rejected", () => {
    let state = run([open, { type: "status", status: status(), now: 0 }, { type: "frame", frame: frame(), now: 5, renderMs: 1 }]);
    state = liveReducer(state, { type: "status", status: status({ connection_id: 2, has_frame: false }), now: 50 });
    expect(state.frame).toBeNull();
    expect(state.stats.connectionChanges).toBe(1);
    expect(acceptFrame(state, { connection_id: 1 })).toBe(false);
    expect(deriveView(state).phase).toBe("waiting");
  });

  it("reports heartbeat loss as no signal", () => {
    const state = run([open, { type: "status", status: status(), now: 0 }, { type: "frame", frame: frame({ fresh_for_ms: 10_000 }), now: 5, renderMs: 1 }, { type: "tick", now: 2600 }]);
    expect(deriveView(state)).toMatchObject({ phase: "no_signal", image: "none" });
  });

  it("clears the frame when the viewer socket drops and reports retries", () => {
    const state = run([open, { type: "status", status: status(), now: 0 }, { type: "frame", frame: frame(), now: 5, renderMs: 1 }, { type: "socket", state: "retrying", reason: "lost", now: 10 }]);
    expect(state.frame).toBeNull();
    expect(state.stats.socketRetries).toBe(1);
    expect(deriveView(state)).toMatchObject({ phase: "disconnected", image: "none" });
  });

  it("shows stop and failure with the error code, never a frame", () => {
    const stopped = run([open, { type: "status", status: status(), now: 0 }, { type: "frame", frame: frame(), now: 5, renderMs: 1 }, { type: "status", status: status({ status: "stopped" }), now: 9 }]);
    expect(deriveView(stopped)).toMatchObject({ phase: "stopped", image: "none" });
    expect(acceptFrame(stopped, { connection_id: 1 })).toBe(false);
    const failed = run([open, { type: "status", status: status({ status: "failed", error_code: "worker_start_failed" }), now: 0 }]);
    expect(deriveView(failed)).toMatchObject({ phase: "failed", detail: "worker_start_failed" });
  });

  it("accumulates delivery skips and render time for the session panel", () => {
    const state = run([open, { type: "status", status: status(), now: 0 }, { type: "frame", frame: frame({ delivery_skipped: 2 }), now: 1, renderMs: 3 }, { type: "frame", frame: frame({ sequence: 4, delivery_skipped: 1 }), now: 2, renderMs: 7 }]);
    expect(state.stats).toMatchObject({ frames: 2, skipped: 3, maxRenderMs: 7 });
  });
});
