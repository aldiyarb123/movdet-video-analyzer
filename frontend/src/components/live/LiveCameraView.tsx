// DIP-59: live camera view. Each JPEG is drawn with the detections and poses of
// the same frame message, then acknowledged; connection loss, stale frames and
// stops are shown explicitly and old data is never presented as current.

import { useCallback, useEffect, useRef, useState } from "react";
import { describeCode, describeForecastError } from "../../api/aa/forecastSettings";
import { openCameraStream, type DecodedImage } from "../../api/cameraStream";
import { startCamera, stopCamera } from "../../api/cameras";
import {
  acceptFrame,
  deriveView,
  initialLiveState,
  liveReducer,
  withoutJpeg,
  type LiveEvent,
  type LiveState,
} from "./liveState";
import { drawLiveFrame, type DrawOptions } from "./drawLiveFrame";
import "./LiveCameraView.css";

interface LiveCameraViewProps {
  cameraId: string;
  onBack: () => void;
  onOpenCamera: (cameraId: string) => void;
}

const TICK_MS = 250;
const KEYPOINT_CONFIDENCE = 0.5;
const WARMUP_FLAGS = new Set(["warmup", "sparse_history"]);

function formatDuration(ms: number): string {
  const total = Math.floor(ms / 1000);
  const minutes = Math.floor(total / 60);
  return `${minutes}:${String(total % 60).padStart(2, "0")}`;
}

function formatMs(value: number | null | undefined): string {
  return typeof value === "number" ? `${Math.round(value)} ms` : "—";
}

export default function LiveCameraView({ cameraId, onBack, onOpenCamera }: LiveCameraViewProps) {
  const [state, setState] = useState<LiveState>(() => initialLiveState(performance.now()));
  // Synchronous copy so frame acceptance always sees the latest status.
  const shadow = useRef<LiveState>(state);
  const imageRef = useRef<DecodedImage | null>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const [stageSize, setStageSize] = useState({ width: 0, height: 0 });
  const [showBoxes, setShowBoxes] = useState(true);
  const [showPoses, setShowPoses] = useState(true);
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const optionsRef = useRef<DrawOptions>({ showBoxes, showPoses, keypointConfidence: KEYPOINT_CONFIDENCE });
  const sizeRef = useRef(stageSize);

  const send = useCallback((event: LiveEvent) => {
    shadow.current = liveReducer(shadow.current, event);
    setState(shadow.current);
  }, []);

  useEffect(() => {
    optionsRef.current = { showBoxes, showPoses, keypointConfidence: KEYPOINT_CONFIDENCE };
    sizeRef.current = stageSize;
  }, [showBoxes, showPoses, stageSize]);

  useEffect(() => {
    const close = openCameraStream(cameraId, {
      onStatus: (status) => send({ type: "status", status, now: performance.now() }),
      onSocket: (socketState, reason) => send({ type: "socket", state: socketState, reason, now: performance.now() }),
      onFrame: (frame, image) => {
        const started = performance.now();
        if (!acceptFrame(shadow.current, frame)) {
          image.close();
          send({ type: "discard", now: started });
          return;
        }
        const meta = withoutJpeg(frame);
        imageRef.current?.close();
        imageRef.current = image;
        const canvas = canvasRef.current;
        if (canvas) {
          const mode = shadow.current.status?.stale ? "dim" : "live";
          drawLiveFrame(canvas, sizeRef.current.width, sizeRef.current.height, image, meta, mode, optionsRef.current);
        }
        // The stream client sends the ACK after this handler returns.
        send({ type: "frame", frame: meta, now: performance.now(), renderMs: performance.now() - started });
      },
    });
    return () => {
      close();
      imageRef.current?.close();
      imageRef.current = null;
    };
  }, [cameraId, send]);

  useEffect(() => {
    const timer = window.setInterval(() => send({ type: "tick", now: performance.now() }), TICK_MS);
    return () => window.clearInterval(timer);
  }, [send]);

  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const observer = new ResizeObserver(([entry]) => {
      setStageSize({ width: entry.contentRect.width, height: entry.contentRect.height });
    });
    observer.observe(stage);
    return () => observer.disconnect();
  }, []);

  const view = deriveView(state);

  // Redraw on state changes (stale, reconnect, stop…), resize and overlay toggles.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    if (view.image === "none") {
      imageRef.current?.close();
      imageRef.current = null;
    }
    drawLiveFrame(canvas, stageSize.width, stageSize.height, imageRef.current, state.frame, view.image, {
      showBoxes,
      showPoses,
      keypointConfidence: KEYPOINT_CONFIDENCE,
    });
  }, [state.frame, view.image, stageSize, showBoxes, showPoses]);

  const status = state.status;
  const terminal = status?.status === "stopped" || status?.status === "failed";

  async function stop() {
    setBusy(true);
    setActionError("");
    try {
      await stopCamera(cameraId);
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Stop failed.");
    } finally {
      setBusy(false);
    }
  }

  async function startAgain() {
    if (!status) return;
    setBusy(true);
    setActionError("");
    try {
      const next = await startCamera(status.settings);
      onOpenCamera(next.id);
    } catch (error) {
      setActionError(describeForecastError(error, "camera"));
    } finally {
      setBusy(false);
    }
  }

  function toggleFullscreen() {
    const stage = stageRef.current;
    if (!stage) return;
    if (document.fullscreenElement) void document.exitFullscreen();
    else void stage.requestFullscreen?.();
  }

  const frame = state.frame;
  const metrics = { ...status?.metrics, ...frame?.metrics };
  const warmup = (frame?.interactions ?? []).some((i) => i.data_quality.some((flag) => WARMUP_FLAGS.has(flag)));
  const featuresOn = status?.settings.settings.features?.enabled === true;
  const frameAge = state.receivedAt !== null ? state.now - state.receivedAt : null;

  return (
    <div className="livePage">
      <div className="resultsHeading">
        <div>
          <h1>Live Camera</h1>
          <p>
            Session <code>{cameraId}</code>
            {status && (
              <>
                {" "}· source <strong>{status.source_id}</strong> · status <strong>{status.status}</strong>
              </>
            )}
          </p>
        </div>
        <div className="headingActions">
          {terminal ? (
            <button className="backButton" onClick={() => void startAgain()} disabled={busy || !status}>
              Start again with the same settings
            </button>
          ) : (
            <button className="backButton" onClick={() => void stop()} disabled={busy || !status}>
              {status?.status === "stopping" ? "Stopping…" : "Stop camera"}
            </button>
          )}
          <button className="backButton" onClick={onBack}>
            ← Back
          </button>
        </div>
      </div>
      {actionError && <p className="errorText">{actionError}</p>}

      <div className="liveLayout">
        <section className="resultsCard">
          <div className={`liveStage phase-${view.phase}`} ref={stageRef}>
            <canvas ref={canvasRef} className="liveCanvas" />
            {view.phase !== "live" && (
              <div className={view.image === "dim" ? "liveBanner corner" : "liveBanner"} role="status">
                <strong>{view.title}</strong>
                {view.detail && <span>{view.phase === "failed" ? describeCode(view.detail) : view.detail}</span>}
              </div>
            )}
            {view.phase === "live" && <span className="liveBadge">● LIVE</span>}
            {view.phase === "live" && warmup && <span className="warmupBadge">Warm-up: collecting feature history</span>}
          </div>

          <div className="frameControls">
            <label className="overlayToggle">
              <input type="checkbox" checked={showBoxes} onChange={(event) => setShowBoxes(event.target.checked)} />
              Boxes
            </label>
            <label className="overlayToggle">
              <input type="checkbox" checked={showPoses} onChange={(event) => setShowPoses(event.target.checked)} />
              Poses
            </label>
            <span className="frameCounter">
              {frame ? `frame ${frame.frame_id} · seq ${frame.sequence} · connection ${frame.connection_id}` : "no frame"}
            </span>
            <button type="button" onClick={toggleFullscreen}>
              Fullscreen
            </button>
          </div>
          <p className="hint">
            Each image is drawn only with the boxes and poses of the same frame message.{" "}
            {featuresOn
              ? "Poses are sampled (10 Hz by default); frames without a sample show no pose."
              : "Pose/interaction features are off for this camera."}
          </p>
        </section>

        <aside className="liveSide">
          <section className="resultsCard">
            <h2>Frame</h2>
            <dl className="liveFacts">
              <dt>Image</dt>
              <dd>{frame ? `${frame.width}×${frame.height} (preview ${frame.preview_width}×${frame.preview_height})` : "—"}</dd>
              <dt>Local frame age</dt>
              <dd>{frameAge !== null ? `${Math.round(frameAge)} ms of ${Math.round(frame?.fresh_for_ms ?? 0)} ms budget` : "—"}</dd>
              <dt>Skipped since last</dt>
              <dd>{frame ? frame.delivery_skipped : "—"}</dd>
              <dt>Processing FPS</dt>
              <dd>{typeof metrics.processing_fps === "number" ? metrics.processing_fps.toFixed(1) : "—"}</dd>
              <dt>Pipeline p95</dt>
              <dd>{formatMs(metrics.pipeline_p95_ms)}</dd>
              <dt>Read → ACK p95</dt>
              <dd>{formatMs(metrics.ack_p95_ms)}</dd>
              <dt>Reconnects (source)</dt>
              <dd>{metrics.reconnects ?? "—"}</dd>
              <dt>Forecast</dt>
              <dd>{frame ? frame.anticipation.state : "—"}</dd>
            </dl>
            <p className="hint">Latency is measured from OpenCV read-return on the server clock, not from the sensor.</p>
          </section>

          <section className="resultsCard">
            <h2>Objects in this frame</h2>
            {!frame && <p className="emptyText">No current frame.</p>}
            {frame && frame.detections.length === 0 && <p className="emptyText">No detections in this frame.</p>}
            <ul className="liveObjects">
              {(view.image === "live" ? frame?.detections ?? [] : []).map((d, index) => (
                <li key={`${d.track_id ?? "u"}-${index}`}>
                  <strong>{d.track_id === null ? "untracked" : `#${d.track_id}`}</strong> {d.class} · {d.confidence.toFixed(2)}
                </li>
              ))}
            </ul>
          </section>

          <section className="resultsCard">
            <h2>Session</h2>
            <dl className="liveFacts">
              <dt>Viewer time</dt>
              <dd>{formatDuration(state.now - state.stats.startedAt)}</dd>
              <dt>Frames drawn</dt>
              <dd>{state.stats.frames}</dd>
              <dt>Frames discarded</dt>
              <dd>{state.stats.discarded}</dd>
              <dt>Skipped by server</dt>
              <dd>{state.stats.skipped}</dd>
              <dt>Viewer reconnects</dt>
              <dd>{state.stats.socketRetries}</dd>
              <dt>Connection changes</dt>
              <dd>{state.stats.connectionChanges}</dd>
              <dt>Max draw time</dt>
              <dd>{state.stats.maxRenderMs.toFixed(1)} ms</dd>
              <dt>Viewer socket</dt>
              <dd>{state.socket}</dd>
            </dl>
          </section>
        </aside>
      </div>
    </div>
  );
}
