// Video player that draws API track boxes on the frame that is actually shown.
// Boxes are in original-frame pixels (TracksResponse.width/height); the video is
// rendered with object-fit: contain, so the overlay follows the letterboxed area.

import { useEffect, useImperativeHandle, useMemo, useRef, useState, type Ref } from "react";
import type { TracksResponse } from "../api/jobs";
import type { Highlight } from "./aa/forecastHighlights";
import {
  buildFrameIndex,
  containRect,
  frameAtTime,
  hitTestBox,
  sourceBoxToDisplay,
  timeForFrame,
  type FrameBox,
} from "./overlayGeometry";

export interface TrackOverlayPlayerHandle {
  seekToFrame: (frame: number) => void;
}

interface TrackOverlayPlayerProps {
  ref?: Ref<TrackOverlayPlayerHandle>;
  videoUrl: string;
  data: TracksResponse;
  visibleTrackIds: ReadonlySet<number>;
  selectedTrackId: number | null;
  showOverlay: boolean;
  onFrameChange?: (frame: number) => void;
  onVideoError?: () => void;
  /** ArrowLeft/ArrowRight step one frame (Shift: ten) while focus is not in a form field. */
  keyboardShortcuts?: boolean;
  /** DIP-61: forecast highlights by frame_id and track ID, shown only on the issuing frame. */
  forecastHighlights?: ReadonlyMap<number, ReadonlyMap<number, Highlight>>;
  /** DIP-62: seek once to this frame when the video is ready (e.g. a forecast moment). */
  startFrame?: number | null;
  /**
   * DIP-74: boxes of these classes can be clicked; the click selects the track
   * and does not play or pause the video.
   */
  clickableClasses?: readonly string[];
  onBoxClick?: (trackId: number) => void;
  /** DIP-74: tracks drawn with a thick outline and a role label (e.g. "giver"). */
  emphasizedTracks?: ReadonlyMap<number, string>;
}

const EMPHASIS_COLOR = "#38bdf8";

const HIGHLIGHT_COLORS = { pickup: "#f97316", handover: "#e11d48" } as const;

const BIG_STEP = 10;

function isEditable(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
  );
}

const COLORS = { moving: "#22c55e", stationary: "#f59e0b", unknown: "#94a3b8" };

function trackColor(moving: boolean | null): string {
  if (moving === true) return COLORS.moving;
  if (moving === false) return COLORS.stationary;
  return COLORS.unknown;
}

export default function TrackOverlayPlayer({
  ref,
  videoUrl,
  data,
  visibleTrackIds,
  selectedTrackId,
  showOverlay,
  onFrameChange,
  onVideoError,
  keyboardShortcuts = false,
  forecastHighlights,
  startFrame = null,
  clickableClasses,
  onBoxClick,
  emphasizedTracks,
}: TrackOverlayPlayerProps) {
  const stageRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  const [frame, setFrame] = useState(0);
  const [stageSize, setStageSize] = useState({ width: 0, height: 0 });
  const [videoSize, setVideoSize] = useState({ width: 0, height: 0 });
  const [hoverTrackId, setHoverTrackId] = useState<number | null>(null);

  const { fps, frames } = data;
  const lastFrame = Math.max(0, frames - 1);
  const frameIndex = useMemo(() => buildFrameIndex(data.tracks), [data.tracks]);

  function seekToFrame(target: number) {
    const video = videoRef.current;
    if (!video || !(fps > 0)) return;
    const clamped = Math.min(Math.max(0, Math.round(target)), lastFrame);
    video.pause();
    video.currentTime = timeForFrame(clamped, fps);
    setFrame(clamped);
  }

  useImperativeHandle(ref, () => ({ seekToFrame }));

  const stepRef = useRef<(delta: number) => void>(() => {});
  useEffect(() => {
    stepRef.current = (delta: number) => seekToFrame(frame + delta);
  });

  useEffect(() => {
    if (!keyboardShortcuts) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (isEditable(event.target) || event.altKey || event.ctrlKey || event.metaKey) return;
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      const size = event.shiftKey ? BIG_STEP : 1;
      stepRef.current(event.key === "ArrowLeft" ? -size : size);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [keyboardShortcuts]);

  useEffect(() => {
    onFrameChange?.(frame);
  }, [frame, onFrameChange]);

  // Follow the presented frame: requestVideoFrameCallback gives the exact media
  // time of each composited frame; seeked/timeupdate cover other browsers.
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;

    let callbackId: number | null = null;
    const fromTime = (time: number) => setFrame(frameAtTime(time, fps, frames));
    const onFrame: VideoFrameRequestCallback = (_now, metadata) => {
      fromTime(metadata.mediaTime);
      callbackId = video.requestVideoFrameCallback(onFrame);
    };
    const onTime = () => fromTime(video.currentTime);

    if ("requestVideoFrameCallback" in video) {
      callbackId = video.requestVideoFrameCallback(onFrame);
    }
    video.addEventListener("seeked", onTime);
    video.addEventListener("pause", onTime);
    video.addEventListener("timeupdate", onTime);
    return () => {
      if (callbackId !== null) video.cancelVideoFrameCallback(callbackId);
      video.removeEventListener("seeked", onTime);
      video.removeEventListener("pause", onTime);
      video.removeEventListener("timeupdate", onTime);
    };
  }, [fps, frames, videoUrl]);

  // Redraw when the player is resized (window, zoom, fullscreen).
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setStageSize({ width, height });
    });
    observer.observe(stage);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context) return;

    const ratio = window.devicePixelRatio || 1;
    const cssWidth = stageSize.width;
    const cssHeight = stageSize.height;
    canvas.width = Math.round(cssWidth * ratio);
    canvas.height = Math.round(cssHeight * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, cssWidth, cssHeight);

    if (!showOverlay || !videoSize.width || !videoSize.height) return;

    // The browser letterboxes using the decoded video size; boxes use the
    // analysed frame size reported by the API.
    const content = containRect(cssWidth, cssHeight, videoSize.width, videoSize.height);
    const sourceWidth = data.width || videoSize.width;
    const sourceHeight = data.height || videoSize.height;
    const fontSize = Math.max(11, Math.min(15, content.width / 60));
    context.font = `600 ${fontSize}px sans-serif`;
    context.textBaseline = "middle";

    for (const box of frameIndex.get(frame) ?? []) {
      if (!visibleTrackIds.has(box.track.id)) continue;
      const rect = sourceBoxToDisplay(box, sourceWidth, sourceHeight, content);
      const selected = box.track.id === selectedTrackId || box.track.id === hoverTrackId;
      const highlight = forecastHighlights?.get(frame)?.get(box.track.id);
      const emphasis = emphasizedTracks?.get(box.track.id);
      const color = highlight
        ? HIGHLIGHT_COLORS[highlight.action]
        : emphasis
          ? EMPHASIS_COLOR
          : trackColor(box.track.moving);

      context.strokeStyle = color;
      context.lineWidth = selected || highlight || emphasis ? 4 : 2;
      context.strokeRect(rect.x, rect.y, rect.width, rect.height);
      if (highlight) {
        const text = highlight.label;
        const width = context.measureText(text).width + 10;
        const height = fontSize + 8;
        const below = rect.y + rect.height;
        const y = below + height <= content.y + content.height ? below : below - height;
        context.fillStyle = color;
        context.fillRect(rect.x, y, width, height);
        context.fillStyle = "#ffffff";
        context.fillText(text, rect.x + 5, y + height / 2);
      }

      const label = emphasis ? `#${box.track.id} ${box.track.class} · ${emphasis}` : `#${box.track.id} ${box.track.class}`;
      const labelWidth = context.measureText(label).width + 10;
      const labelHeight = fontSize + 8;
      const labelY = rect.y - labelHeight >= content.y ? rect.y - labelHeight : rect.y;
      context.fillStyle = color;
      context.fillRect(rect.x, labelY, labelWidth, labelHeight);
      context.fillStyle = "#0f172a";
      context.fillText(label, rect.x + 5, labelY + labelHeight / 2);
    }
  }, [data.width, data.height, frame, frameIndex, selectedTrackId, hoverTrackId, showOverlay, stageSize, videoSize, visibleTrackIds, forecastHighlights, emphasizedTracks]);

  // DIP-74: the clickable box under the pointer, in stage (CSS) pixels.
  function boxAt(clientX: number, clientY: number): FrameBox | null {
    const stage = stageRef.current;
    if (!onBoxClick || !clickableClasses?.length || !showOverlay || !stage || !videoSize.width) return null;
    const bounds = stage.getBoundingClientRect();
    const content = containRect(bounds.width, bounds.height, videoSize.width, videoSize.height);
    return hitTestBox(
      frameIndex.get(frame) ?? [],
      clientX - bounds.left,
      clientY - bounds.top,
      data.width || videoSize.width,
      data.height || videoSize.height,
      content,
      (box) => visibleTrackIds.has(box.track.id) && clickableClasses.includes(box.track.class)
    );
  }

  function toggleFullscreen() {
    const stage = stageRef.current;
    if (!stage) return;
    if (document.fullscreenElement) void document.exitFullscreen();
    else void stage.requestFullscreen?.();
  }

  const time = fps > 0 ? frame / fps : 0;

  return (
    <div className="player">
      <div
        className="playerStage"
        ref={stageRef}
        onPointerMove={onBoxClick ? (event) => setHoverTrackId(boxAt(event.clientX, event.clientY)?.track.id ?? null) : undefined}
      >
        <video
          ref={videoRef}
          src={videoUrl}
          controls
          controlsList="nofullscreen"
          disablePictureInPicture
          playsInline
          preload="auto"
          onLoadedMetadata={(event) => {
            setVideoSize({
              width: event.currentTarget.videoWidth,
              height: event.currentTarget.videoHeight,
            });
            if (startFrame !== null) seekToFrame(startFrame);
          }}
          onError={onVideoError}
        />
        {/* The canvas only takes pointer events over a clickable box, so the
            video and its controls keep working everywhere else. */}
        <canvas
          ref={canvasRef}
          className="overlayCanvas"
          style={hoverTrackId !== null ? { pointerEvents: "auto", cursor: "pointer" } : undefined}
          onClick={(event) => {
            const box = boxAt(event.clientX, event.clientY);
            if (box) onBoxClick?.(box.track.id);
          }}
          onPointerLeave={() => setHoverTrackId(null)}
        />
      </div>

      <div className="frameControls">
        <button type="button" onClick={() => seekToFrame(frame - BIG_STEP)} disabled={frame <= 0} title="Back 10 frames">
          ◀◀ 10
        </button>
        <button type="button" onClick={() => seekToFrame(frame - 1)} disabled={frame <= 0}>
          ◀ Frame
        </button>
        <button type="button" onClick={() => seekToFrame(frame + 1)} disabled={frame >= lastFrame}>
          Frame ▶
        </button>
        <button type="button" onClick={() => seekToFrame(frame + BIG_STEP)} disabled={frame >= lastFrame} title="Forward 10 frames">
          10 ▶▶
        </button>
        <span className="frameCounter">
          Frame {frame} / {lastFrame} · {time.toFixed(3)} s
        </span>
        <button type="button" onClick={toggleFullscreen}>
          Fullscreen
        </button>
      </div>

      <input
        className="videoSeek"
        type="range"
        min={0}
        max={lastFrame}
        step={1}
        value={frame}
        onChange={(event) => seekToFrame(Number(event.target.value))}
        aria-label="Frame timeline"
      />
    </div>
  );
}
