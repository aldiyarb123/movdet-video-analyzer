// DIP-59: live camera view. Each JPEG is drawn with the detections and poses of
// the same frame message, then acknowledged; connection loss, stale frames and
// stops are shown explicitly and old data is never presented as current.
// DIP-61: active forecast groups highlight their object/participant track IDs
// in the current frame of the same connection; a new connection drops them.
// Packet alert_ids (DIP-60) are references to saved history, not new notifications.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getAlert, type AlertResource } from "../../api/aa/alerts";
import { describeCode, describeForecastError, loadForecastForm } from "../../api/aa/forecastSettings";
import type { ForecastAction, ForecastRecord } from "../../api/aa/forecasts";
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
import ForecastGroupCard from "../aa/ForecastGroupCard";
import { DEFAULT_GROUPING_WINDOW_S, ForecastGroups, savedAlertFor, type ForecastGroup } from "../aa/forecastGroups";
import CandidatesPanel from "../aa/CandidatesPanel";
import { highlightsFromGroups } from "../aa/forecastHighlights";
import "./LiveCameraView.css";

interface LiveCameraViewProps {
  cameraId: string;
  onBack: () => void;
  onOpenCamera: (cameraId: string) => void;
}

const TICK_MS = 250;
const KEYPOINT_CONFIDENCE = 0.5;
const WARMUP_FLAGS = new Set(["warmup", "sparse_history"]);

interface SampledForecasts {
  state: string;
  frame_id: number;
  timestamp_s: number;
  forecasts: ForecastRecord[];
}

function presentTrackIds(frame: { detections: { track_id: number | null }[] }): Set<number> {
  const ids = new Set<number>();
  for (const detection of frame.detections) if (detection.track_id !== null) ids.add(detection.track_id);
  return ids;
}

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

  // DIP-61 forecasts: on-screen groups for the current connection (timing and
  // expiry by forecast), plus saved DIP-60 alerts referenced by packet alert_ids.
  const [tracker] = useState(() => new ForecastGroups(DEFAULT_GROUPING_WINDOW_S));
  const trackerConnection = useRef<number | null>(null);
  const lastSourceTime = useRef(0);
  const [groups, setGroups] = useState<ForecastGroup[]>([]);
  const groupsRef = useRef<ForecastGroup[]>([]);
  const [sampled, setSampled] = useState<SampledForecasts | null>(null);
  const [actions] = useState<ReadonlySet<ForecastAction>>(() => new Set(loadForecastForm("camera").displayActions));
  const [savedAlerts, setSavedAlerts] = useState<AlertResource[]>([]);
  const requestedAlerts = useRef(new Set<string>());
  const [groupingWindow, setGroupingWindow] = useState(DEFAULT_GROUPING_WINDOW_S);

  const publishGroups = useCallback(() => {
    groupsRef.current = tracker.list();
    setGroups(groupsRef.current);
  }, [tracker]);

  const dropGroups = useCallback(() => {
    tracker.clear();
    requestedAlerts.current.clear();
    setSavedAlerts([]);
    publishGroups();
    setSampled(null);
  }, [publishGroups, tracker]);

  /** Read each referenced history alert once; references never create new cards. */
  const resolveAlertIds = useCallback((ids: readonly string[], connectionId: number) => {
    for (const id of ids) {
      if (requestedAlerts.current.has(id)) continue;
      requestedAlerts.current.add(id);
      getAlert(id).then(
        (alert) => {
          if (trackerConnection.current !== connectionId) return;
          setSavedAlerts((current) => [...current, alert]);
        },
        () => undefined // the card simply stays "not saved"; the log (DIP-62) shows history
      );
    }
  }, []);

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
      onStatus: (status) => {
        const ended = ["stopping", "stopped", "failed"].includes(status.status);
        const newConnection = trackerConnection.current !== null && status.connection_id > trackerConnection.current;
        if (ended || newConnection) {
          dropGroups();
          trackerConnection.current = ended ? null : status.connection_id;
        }
        const windowS = status.settings.settings.alerts?.grouping_window_s;
        if (typeof windowS === "number" && windowS !== tracker.groupingWindow) {
          tracker.setGroupingWindow(windowS);
          setGroupingWindow(windowS);
        }
        send({ type: "status", status, now: performance.now() });
      },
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

        // Forecast groups never cross connections.
        if (trackerConnection.current !== frame.connection_id) {
          if (trackerConnection.current !== null) dropGroups();
          trackerConnection.current = frame.connection_id;
        }
        const now = performance.now();
        lastSourceTime.current = frame.timestamp_s;
        tracker.expire(frame.timestamp_s, now);
        tracker.ingest(frame.forecasts, now);
        publishGroups();
        if (frame.alert_ids?.length) resolveAlertIds(frame.alert_ids, frame.connection_id);
        if (frame.anticipation.state !== "not_sampled") {
          setSampled({ state: frame.anticipation.state, frame_id: frame.frame_id, timestamp_s: frame.timestamp_s, forecasts: frame.forecasts });
        }

        const canvas = canvasRef.current;
        if (canvas) {
          const mode = shadow.current.status?.stale ? "dim" : "live";
          const highlights = highlightsFromGroups(groupsRef.current, frame.source_id, presentTrackIds(frame), actions);
          drawLiveFrame(canvas, sizeRef.current.width, sizeRef.current.height, image, meta, mode, {
            ...optionsRef.current,
            highlights,
          });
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
  }, [actions, cameraId, dropGroups, publishGroups, resolveAlertIds, send, tracker]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      const now = performance.now();
      if (tracker.expire(lastSourceTime.current, now)) publishGroups();
      send({ type: "tick", now });
    }, TICK_MS);
    return () => window.clearInterval(timer);
  }, [publishGroups, send, tracker]);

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
  const highlights = useMemo(
    () => (state.frame ? highlightsFromGroups(groups, state.frame.source_id, presentTrackIds(state.frame), actions) : new Map()),
    [groups, state.frame, actions]
  );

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
      highlights,
    });
  }, [state.frame, view.image, stageSize, showBoxes, showPoses, highlights]);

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
  const shownGroups = groups.filter((group) => actions.has(group.first.action));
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
            <h2>Forecasts</h2>
            {status?.settings.settings.anticipation?.enabled !== true ? (
              <p className="hint">Forecasting is off for this camera (enable it in Forecast mode before starting).</p>
            ) : (
              <>
                <p className="hint">
                  Showing {[...actions].join(" and ") || "no actions"} (display filter). Cards end when their horizon
                  passes; they never mean the action happened.{" "}
                  {status?.settings.settings.alerts?.enabled
                    ? "Alerts are saved to history (DIP-60); a saved card shows its alert ID."
                    : "Alerts are not saved for this camera."}
                </p>
                {shownGroups.length === 0 && <p className="emptyText">No active forecasts.</p>}
                {shownGroups.map((group) => (
                  <ForecastGroupCard
                    key={group.id}
                    group={group}
                    savedAlertId={savedAlertFor(group, savedAlerts, groupingWindow)?.id ?? null}
                  />
                ))}
                <h3 className="subheading">Latest sampled candidates</h3>
                <CandidatesPanel
                  frameState={sampled?.state ?? null}
                  frameId={sampled?.frame_id ?? null}
                  observationTime={sampled?.timestamp_s ?? null}
                  forecasts={sampled?.forecasts ?? []}
                  actions={actions}
                />
              </>
            )}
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
