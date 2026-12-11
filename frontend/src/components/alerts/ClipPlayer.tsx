// Evidence clip of one alert (DIP-60 GET /api/alerts/{id}/clip).
// 202 pending/encoding: retry every second until ready or stopped;
// 200/206 ready/partial: play, opened at the forecast moment with a timeline
// marker and the covered "before"/"after"; 409/404: explain the state.

import { useEffect, useRef, useState } from "react";
import { alertClipUrl, describeAlertError, probeClip, type AlertResource, type ClipProbe } from "../../api/aa/alerts";
import { forecastMomentInClip, sourceTimeAt } from "./clipTiming";

interface ClipPlayerProps {
  alert: AlertResource;
  /** Called when polling sees a terminal state, so the parent can refresh clip metadata. */
  onClipSettled?: () => void;
}

const UNAVAILABLE_TEXT: Record<string, string> = {
  disabled: "Recording was off for this alert (save_clips=false), so there is no clip.",
  failed: "The clip could not be recorded or encoded.",
  interrupted: "Recording was interrupted (stop, restart or reconnect) before the clip was finished.",
  missing: "The clip file is missing on the server; the alert itself is kept.",
};

export default function ClipPlayer({ alert, onClipSettled }: ClipPlayerProps) {
  const [probe, setProbe] = useState<ClipProbe | null>(null);
  const [error, setError] = useState("");
  const [polling, setPolling] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const [position, setPosition] = useState(0);
  const videoRef = useRef<HTMLVideoElement>(null);
  const settledRef = useRef(onClipSettled);

  useEffect(() => {
    settledRef.current = onClipSettled;
  }, [onClipSettled]);

  useEffect(() => {
    if (!polling) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | null = null;
    let wasPending = false;
    const run = async () => {
      try {
        const result = await probeClip(alert.id, abort.signal);
        if (abort.signal.aborted) return;
        setProbe(result);
        setError("");
        if (result.kind === "pending") {
          wasPending = true;
          timer = setTimeout(run, result.retryAfterS * 1000);
        } else if (wasPending) {
          settledRef.current?.();
        }
      } catch (err) {
        if (!abort.signal.aborted) setError(describeAlertError(err));
      }
    };
    void run();
    return () => {
      abort.abort();
      if (timer !== null) clearTimeout(timer);
    };
  }, [alert.id, polling, attempt]);

  const clip = alert.clip;
  const moment = forecastMomentInClip(clip, alert.forecast.observation_time_s);

  function goToMoment() {
    const video = videoRef.current;
    if (!video || moment.clipTimeS === null) return;
    video.pause();
    video.currentTime = moment.clipTimeS;
  }

  if (error) {
    return (
      <div className="clipBox">
        <p className="errorText">Cannot check the clip: {error}</p>
        <button type="button" className="secondaryButton" onClick={() => setAttempt((n) => n + 1)}>
          Retry
        </button>
      </div>
    );
  }
  if (!probe) return <p className="emptyText">Checking the clip…</p>;

  if (probe.kind === "pending") {
    return (
      <div className="clipBox">
        <p>
          <strong>{probe.state === "encoding" ? "Encoding the clip…" : "Collecting post-roll…"}</strong>{" "}
          {polling ? "Checking again every second." : "Stopped waiting."}
        </p>
        {polling ? (
          <button type="button" className="secondaryButton" onClick={() => setPolling(false)}>
            Stop waiting
          </button>
        ) : (
          <button type="button" className="secondaryButton" onClick={() => setPolling(true)}>
            Check again
          </button>
        )}
      </div>
    );
  }

  if (probe.kind === "unavailable") {
    return (
      <div className="clipBox">
        <p className="warningText">
          {UNAVAILABLE_TEXT[probe.state]} {probe.code && <code>{probe.code}</code>}
          {clip.error_code && clip.error_code !== probe.code && (
            <>
              {" "}
              (<code>{clip.error_code}</code>)
            </>
          )}
        </p>
      </div>
    );
  }

  const duration = moment.durationS || 1;
  const percent = (value: number) => `${Math.max(0, Math.min(100, (value / duration) * 100))}%`;
  const start = clip.start_s ?? 0;
  const now = sourceTimeAt(clip, position);

  return (
    <div className="clipBox">
      <video
        ref={videoRef}
        className="clipVideo"
        src={alertClipUrl(alert.id)}
        controls
        preload="auto"
        playsInline
        onLoadedMetadata={goToMoment}
        onTimeUpdate={(event) => setPosition(event.currentTarget.currentTime)}
        onSeeked={(event) => setPosition(event.currentTarget.currentTime)}
      />
      <div className="clipTimeline" aria-label="Clip timeline">
        {moment.clipTimeS !== null && (
          <>
            <div className="clipBefore" style={{ width: percent(moment.clipTimeS) }} />
            <div className="clipMarker" style={{ left: percent(moment.clipTimeS) }} title="Forecast issued" />
          </>
        )}
        {clip.gaps_s.map(([a, b]) => (
          <div
            key={`${a}-${b}`}
            className="clipGap"
            style={{ left: percent(a - start), width: percent(b - a) }}
            title={`No frames ${a.toFixed(2)}–${b.toFixed(2)} s`}
          />
        ))}
        <div className="clipCursor" style={{ left: percent(position) }} />
      </div>
      <div className="clipLegend">
        <span>
          before: {moment.beforeS.toFixed(1)} s {clip.pre_roll_complete ? "" : "(pre-roll incomplete)"}
        </span>
        <button type="button" className="linkButton" onClick={goToMoment} disabled={moment.clipTimeS === null}>
          Go to forecast moment
        </button>
        <span>
          after: {moment.afterS.toFixed(1)} s {clip.post_roll_complete ? "" : "(post-roll incomplete)"}
        </span>
      </div>
      <p className="hint">
        {probe.completeness === "partial" ? "Partial clip: " : "Complete clip: "}
        source {clip.start_s?.toFixed(2)}–{clip.end_s?.toFixed(2)} s (requested {clip.requested_start_s.toFixed(2)}–
        {clip.requested_end_s.toFixed(2)} s) · {clip.fps} FPS preview frames · {clip.width}×{clip.height}
        {clip.gaps_s.length > 0 && ` · ${clip.gaps_s.length} gap(s) over 0.5 s`}
        {now !== null && ` · now at source ${now.toFixed(2)} s`}
      </p>
      {!moment.inCoverage && (
        <p className="warningText">The forecast moment is outside this clip&apos;s coverage.</p>
      )}
    </div>
  );
}
