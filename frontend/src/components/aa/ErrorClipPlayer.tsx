// DIP-77: supporting clip of one reviewed error. The clip URL points at the
// untrimmed job video with a "#t=start,end" fragment (aa_evidence.link_cases);
// the player opens it at the interval start, stops at its end and marks the
// event time. Missing evidence is stated with its reason, never hidden.

import { useEffect, useRef, useState } from "react";
import { clipState, probeClip, type ClipProbe, type ErrorCase } from "../../api/aa/modelErrors";

const MEDIA_ERRORS: Record<number, string> = {
  1: "playback was aborted.",
  2: "a network error interrupted the download.",
  3: "the browser could not decode the video.",
  4: "the video format or URL is not supported by this browser.",
};

export default function ErrorClipPlayer({ item }: { item: ErrorCase }) {
  const [probe, setProbe] = useState<{ src: string; result: ClipProbe } | null>(null);
  const [mediaError, setMediaError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [position, setPosition] = useState<number | null>(null);
  const videoRef = useRef<HTMLVideoElement>(null);

  const initial = clipState(item, null, null);
  const src = initial.kind === "checking" ? (item.clip_url ?? "").split("#")[0] : null;

  useEffect(() => {
    if (!src) return;
    const abort = new AbortController();
    probeClip(src, abort.signal).then(
      (result) => setProbe({ src, result }),
      () => undefined
    );
    return () => abort.abort();
  }, [src, attempt]);

  const current = probe && probe.src === src ? probe.result : null;
  const state = clipState(item, current, mediaError);

  if (state.kind === "missing") {
    return (
      <div className="errorEvidence missing" role="status">
        <strong>Evidence missing</strong>
        <p>{state.reason}</p>
      </div>
    );
  }
  if (state.kind === "checking") return <p className="emptyText">Checking the clip…</p>;
  if (state.kind === "error") {
    return (
      <div className="errorEvidence missing" role="status">
        <strong>Cannot check the clip</strong>
        <p>{state.reason}</p>
        <button
          type="button"
          className="secondaryButton"
          onClick={() => {
            setProbe(null);
            setAttempt((n) => n + 1);
          }}
        >
          Retry
        </button>
      </div>
    );
  }

  const { clip } = state;
  const length = clip.endS - clip.startS;
  const percent = (t: number) => `${Math.max(0, Math.min(100, ((t - clip.startS) / length) * 100))}%`;

  function seek(time: number) {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = time;
  }

  function replay() {
    const video = videoRef.current;
    if (!video) return;
    video.currentTime = clip.startS;
    void video.play().catch(() => undefined);
  }

  return (
    <div className="clipBox">
      <video
        ref={videoRef}
        className="clipVideo"
        src={clip.src}
        controls
        preload="metadata"
        playsInline
        onLoadedMetadata={() => seek(clip.startS)}
        onError={(event) => {
          const code = event.currentTarget.error?.code ?? 0;
          setMediaError(MEDIA_ERRORS[code] ?? "the browser reported an unknown media error.");
        }}
        onTimeUpdate={(event) => {
          const video = event.currentTarget;
          setPosition(video.currentTime);
          if (!video.paused && video.currentTime >= clip.endS) video.pause();
        }}
        onSeeked={(event) => setPosition(event.currentTarget.currentTime)}
      />
      <div className="clipTimeline" aria-label="Clip interval">
        <div className="clipMarker" style={{ left: percent(item.time_s) }} title={`Event time ${item.time_s.toFixed(2)} s`} />
        {position !== null && <div className="clipCursor" style={{ left: percent(position) }} />}
      </div>
      <div className="clipLegend">
        <span>{clip.startS.toFixed(2)} s</span>
        <span className="errorClipButtons">
          <button
            type="button"
            className="linkButton"
            onClick={() => {
              videoRef.current?.pause();
              seek(item.time_s);
            }}
            title="Pause at the event time"
          >
            Go to event time ({item.time_s.toFixed(2)} s)
          </button>
          <button type="button" className="linkButton" onClick={replay} title="Play the interval from its start">
            Replay interval
          </button>
        </span>
        <span>{clip.endS.toFixed(2)} s</span>
      </div>
      <p className="hint">
        Source interval {clip.startS.toFixed(2)}–{clip.endS.toFixed(2)} s of the job video; playback stops at the
        interval end. {position !== null && `Now at ${position.toFixed(2)} s.`}
      </p>
    </div>
  );
}
