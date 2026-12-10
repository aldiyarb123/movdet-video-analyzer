// Draw one live JPEG together with the detections and poses of the same frame.
// Coordinates are original-frame pixels (frame.width/height); the JPEG is a
// proportional preview (preview_width/height) letterboxed into the stage.

import type { DecodedImage, LiveDetection, LivePose } from "../../api/cameraStream";
import { containRect, sourcePointToDisplay, sourceXyxyToDisplay } from "../overlayGeometry";
import type { Highlight } from "../aa/forecastHighlights";
import type { LiveFrame } from "./liveState";

export type DrawMode = "live" | "dim" | "none";

export interface DrawOptions {
  showBoxes: boolean;
  showPoses: boolean;
  /** Keypoints below this confidence are not drawn (DIP-52 default 0.5). */
  keypointConfidence: number;
  /** DIP-61: boxes of active forecasts by track ID (present in this frame only). */
  highlights?: ReadonlyMap<number, Highlight>;
}

export const HIGHLIGHT_COLORS = { pickup: "#f97316", handover: "#e11d48" } as const;

// COCO-17 keypoint order used by YOLO pose models.
const SKELETON: ReadonlyArray<[number, number]> = [
  [5, 6], [5, 7], [7, 9], [6, 8], [8, 10], [5, 11], [6, 12], [11, 12],
  [11, 13], [13, 15], [12, 14], [14, 16], [0, 1], [0, 2], [1, 3], [2, 4],
];

const PERSON = "#22c55e";
const OBJECT = "#38bdf8";
const UNTRACKED = "#94a3b8";

function colorFor(detection: LiveDetection): string {
  if (detection.track_id === null) return UNTRACKED;
  return detection.class === "person" ? PERSON : OBJECT;
}

/** CanvasImageSource for a decoded image (ImageBitmap in the browser). */
type Drawable = DecodedImage & CanvasImageSource;

export function drawLiveFrame(
  canvas: HTMLCanvasElement,
  cssWidth: number,
  cssHeight: number,
  image: DecodedImage | null,
  frame: LiveFrame | null,
  mode: DrawMode,
  options: DrawOptions
): void {
  const context = canvas.getContext("2d");
  if (!context) return;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.round(cssWidth * ratio));
  canvas.height = Math.max(1, Math.round(cssHeight * ratio));
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, cssWidth, cssHeight);
  if (mode === "none" || !image || !frame) return;

  const content = containRect(cssWidth, cssHeight, frame.preview_width || image.width, frame.preview_height || image.height);
  context.globalAlpha = mode === "dim" ? 0.35 : 1;
  context.drawImage(image as Drawable, content.x, content.y, content.width, content.height);
  context.globalAlpha = 1;
  if (mode !== "live") return;

  const sw = frame.width || frame.preview_width;
  const sh = frame.height || frame.preview_height;

  if (options.showPoses) drawPoses(context, frame.poses, sw, sh, content, options.keypointConfidence);
  if (options.showBoxes) {
    const fontSize = Math.max(11, Math.min(15, content.width / 60));
    context.font = `600 ${fontSize}px sans-serif`;
    context.textBaseline = "middle";
    for (const detection of frame.detections) {
      const rect = sourceXyxyToDisplay(detection.box_xyxy, sw, sh, content);
      const highlight = detection.track_id === null ? undefined : options.highlights?.get(detection.track_id);
      const color = highlight ? HIGHLIGHT_COLORS[highlight.action] : colorFor(detection);
      context.strokeStyle = color;
      context.lineWidth = highlight ? 4 : 2;
      context.strokeRect(rect.x, rect.y, rect.width, rect.height);
      if (highlight) drawHighlightLabel(context, highlight, rect, content, fontSize, color);
      const id = detection.track_id === null ? "untracked" : `#${detection.track_id}`;
      const label = `${id} ${detection.class} ${detection.confidence.toFixed(2)}`;
      const labelWidth = context.measureText(label).width + 10;
      const labelHeight = fontSize + 8;
      const labelY = rect.y - labelHeight >= content.y ? rect.y - labelHeight : rect.y;
      context.fillStyle = color;
      context.fillRect(rect.x, labelY, labelWidth, labelHeight);
      context.fillStyle = "#0f172a";
      context.fillText(label, rect.x + 5, labelY + labelHeight / 2);
    }
  }
}

function drawHighlightLabel(
  context: CanvasRenderingContext2D,
  highlight: Highlight,
  rect: { x: number; y: number; width: number; height: number },
  content: { y: number; height: number },
  fontSize: number,
  color: string
) {
  const text = highlight.label;
  const width = context.measureText(text).width + 10;
  const height = fontSize + 8;
  const below = rect.y + rect.height;
  const y = below + height <= content.y + content.height ? below : rect.y + rect.height - height;
  context.fillStyle = color;
  context.fillRect(rect.x, y, width, height);
  context.fillStyle = "#ffffff";
  context.fillText(text, rect.x + 5, y + height / 2);
}

function drawPoses(
  context: CanvasRenderingContext2D,
  poses: LivePose[],
  sw: number,
  sh: number,
  content: ReturnType<typeof containRect>,
  threshold: number
) {
  context.lineWidth = 2;
  for (const pose of poses) {
    const points = pose.keypoints.map((k) =>
      k.confidence >= threshold ? sourcePointToDisplay(k.x, k.y, sw, sh, content) : null
    );
    context.strokeStyle = "#facc15";
    for (const [a, b] of SKELETON) {
      const p = points[a];
      const q = points[b];
      if (!p || !q) continue;
      context.beginPath();
      context.moveTo(p.x, p.y);
      context.lineTo(q.x, q.y);
      context.stroke();
    }
    context.fillStyle = "#fde047";
    for (const point of points) {
      if (!point) continue;
      context.beginPath();
      context.arc(point.x, point.y, 3, 0, Math.PI * 2);
      context.fill();
    }
  }
}
