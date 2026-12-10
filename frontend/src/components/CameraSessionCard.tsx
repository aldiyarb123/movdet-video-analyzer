// DIP-55: status of a started camera session and the settings stored with it.
// The live frame view (WebSocket) is DIP-59.

import { useEffect, useState } from "react";
import { describeCode } from "../api/aa/forecastSettings";
import { TERMINAL_CAMERA_STATES, getCamera, stopCamera, type CameraStatus } from "../api/cameras";
import { ApiError } from "../api/http";

interface CameraSessionCardProps {
  cameraId: string;
  onClose: () => void;
  /** DIP-59: open the live view of this session. */
  onOpenLive: () => void;
}

const POLL_MS = 1000;

export default function CameraSessionCard({ cameraId, onClose, onOpenLive }: CameraSessionCardProps) {
  const [status, setStatus] = useState<CameraStatus | null>(null);
  const [error, setError] = useState("");
  const [stopping, setStopping] = useState(false);
  const terminal = status !== null && TERMINAL_CAMERA_STATES.includes(status.status);

  useEffect(() => {
    if (terminal) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const poll = async () => {
      try {
        const next = await getCamera(cameraId);
        if (!active) return;
        setStatus(next);
        setError("");
        if (!TERMINAL_CAMERA_STATES.includes(next.status)) timer = setTimeout(poll, POLL_MS);
      } catch (err) {
        if (!active) return;
        const notFound = err instanceof ApiError && err.status === 404;
        setError(notFound ? "The camera session no longer exists (the backend may have restarted)." : err instanceof Error ? err.message : "Status unavailable.");
        if (!notFound) timer = setTimeout(poll, POLL_MS * 3);
      }
    };
    void poll();
    return () => {
      active = false;
      if (timer !== null) clearTimeout(timer);
    };
  }, [cameraId, terminal]);

  async function stop() {
    setStopping(true);
    try {
      setStatus(await stopCamera(cameraId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Stop failed.");
    } finally {
      setStopping(false);
    }
  }

  const settings = status?.settings.settings;
  const features = settings?.features;
  const anticipation = settings?.anticipation;

  return (
    <section className="card cameraCard" aria-live="polite">
      <div className="historyHeading">
        <h2>Camera session</h2>
        {terminal ? (
          <button type="button" className="linkButton" onClick={onClose}>
            Close
          </button>
        ) : (
          <div className="rowActions">
            <button type="button" className="secondaryButton" onClick={onOpenLive} disabled={!status}>
              Open live view
            </button>
            <button type="button" className="secondaryButton" onClick={() => void stop()} disabled={stopping || !status}>
              {stopping ? "Stopping…" : "Stop camera"}
            </button>
          </div>
        )}
      </div>

      {error && <p className="errorText">{error}</p>}
      {!status && !error && <p className="hint">Loading camera status…</p>}

      {status && (
        <>
          <p>
            <code>{status.id}</code> · source <strong>{status.source_id}</strong> · status{" "}
            <strong className={`cameraState state-${status.status}`}>{status.status}</strong>
            {status.stale && status.status === "streaming" ? " · stale frames" : ""}
          </p>
          {status.error_code && (
            <p className="errorText">
              {describeCode(status.error_code)} (<code>{status.error_code}</code>)
            </p>
          )}
          <p className="hint">
            Captured {status.metrics.captured_frames} · processed {status.metrics.processed_frames} · GRU{" "}
            {status.metrics.inferred_frames} frames · {status.metrics.processing_fps.toFixed(1)} FPS
          </p>

          <h3>Settings stored with this camera</h3>
          <ul className="settingsEcho">
            <li>Classes: {settings?.classes.join(", ")}</li>
            <li>Vision device: {status.settings.device}</li>
            <li>
              Features:{" "}
              {features?.enabled ? `on · targets ${features.target_classes.join(", ")}` : "off"}
            </li>
            <li>
              Forecast:{" "}
              {anticipation?.enabled
                ? `on · ${anticipation.model_id} · ${anticipation.device} · horizons ${anticipation.horizons_s.join(", ")} s`
                : "off"}
            </li>
            <li>
              Alerts:{" "}
              {settings?.alerts?.enabled
                ? `on · ${settings.alerts.actions.join(", ")} · ${settings.alerts.object_classes.join(", ")} · ${settings.alerts.save_clips ? "clips" : "no clips"}`
                : "off"}
            </li>
          </ul>
          <p className="hint">
            Open the live view to see frames and boxes. Camera sessions are kept in backend memory only.
          </p>
        </>
      )}
    </section>
  );
}
