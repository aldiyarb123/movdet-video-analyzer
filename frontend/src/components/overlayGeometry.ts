// Geometry helpers for drawing API boxes over a <video> element.
// API boxes are [frame, x, y, width, height] in original-frame pixels
// (GET /api/jobs/{id}/tracks); they are not the internal DIP-49 box_xyxy.

import type { Track } from "../api/jobs";

export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * Area occupied by media of size mediaWidth x mediaHeight inside a container
 * when rendered with `object-fit: contain` (centred, letterboxed).
 */
export function containRect(
  containerWidth: number,
  containerHeight: number,
  mediaWidth: number,
  mediaHeight: number
): Rect {
  if (containerWidth <= 0 || containerHeight <= 0 || mediaWidth <= 0 || mediaHeight <= 0) {
    return { x: 0, y: 0, width: 0, height: 0 };
  }
  const scale = Math.min(containerWidth / mediaWidth, containerHeight / mediaHeight);
  const width = mediaWidth * scale;
  const height = mediaHeight * scale;
  return {
    x: (containerWidth - width) / 2,
    y: (containerHeight - height) / 2,
    width,
    height,
  };
}

/** Map a box in source pixels (sourceWidth x sourceHeight) into the displayed content rect. */
export function sourceBoxToDisplay(
  box: { x: number; y: number; width: number; height: number },
  sourceWidth: number,
  sourceHeight: number,
  content: Rect
): Rect {
  const sx = content.width / sourceWidth;
  const sy = content.height / sourceHeight;
  return {
    x: content.x + box.x * sx,
    y: content.y + box.y * sy,
    width: box.width * sx,
    height: box.height * sy,
  };
}

// Media times are often k/fps minus a rounding error (e.g. 0.033333 * 30 = 0.99999).
// Containers with a millisecond timebase (MKV/WebM, many phone MP4s) store frame k
// at round(k / fps, 3) s, up to 0.5 ms before k / fps; stored annotation times use
// the same 1 ms rounding (api/aa/time.ts). Half a millisecond plus a margin covers
// both and stays far below half a frame for any realistic frame rate (< 800 FPS).
const TIME_EPSILON_S = 0.0006;

/** Zero-based frame index shown at media time `time` (seconds), clamped to [0, frames-1]. */
export function frameAtTime(time: number, fps: number, frames: number): number {
  if (!(fps > 0) || !Number.isFinite(time) || time <= 0) return 0;
  const frame = Math.floor((time + TIME_EPSILON_S) * fps);
  return frames > 0 ? Math.min(frame, frames - 1) : frame;
}

/** Seek target for a frame: the middle of its display interval, robust to rounding. */
export function timeForFrame(frame: number, fps: number): number {
  if (!(fps > 0)) return 0;
  return (Math.max(0, frame) + 0.5) / fps;
}

export interface FrameBox {
  track: Track;
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * Index observed boxes by frame number. Tracks only have boxes on frames where
 * the object was detected, so lookup is by frame, never by array position.
 */
export function buildFrameIndex(tracks: Track[]): Map<number, FrameBox[]> {
  const index = new Map<number, FrameBox[]>();
  for (const track of tracks) {
    for (const [frame, x, y, width, height] of track.boxes) {
      let list = index.get(frame);
      if (!list) {
        list = [];
        index.set(frame, list);
      }
      list.push({ track, x, y, width, height });
    }
  }
  return index;
}

/**
 * DIP-74: the box under a point of the player (display pixels), among the
 * boxes of the shown frame that `accept` allows. When boxes overlap, the
 * smallest one wins, so an item held in front of a person can be picked.
 */
export function hitTestBox(
  boxes: readonly FrameBox[],
  x: number,
  y: number,
  sourceWidth: number,
  sourceHeight: number,
  content: Rect,
  accept: (box: FrameBox) => boolean = () => true
): FrameBox | null {
  if (!(sourceWidth > 0) || !(sourceHeight > 0) || content.width <= 0 || content.height <= 0) return null;
  let best: FrameBox | null = null;
  let bestArea = Infinity;
  for (const box of boxes) {
    if (!accept(box)) continue;
    const rect = sourceBoxToDisplay(box, sourceWidth, sourceHeight, content);
    if (x < rect.x || x > rect.x + rect.width || y < rect.y || y > rect.y + rect.height) continue;
    const area = rect.width * rect.height;
    if (area < bestArea) {
      best = box;
      bestArea = area;
    }
  }
  return best;
}

/**
 * Map a live-camera box [x1, y1, x2, y2] in original-frame pixels (width x height)
 * into the displayed content rect of the preview JPEG. The preview is a
 * proportional downscale, so the content rect already has the source aspect.
 */
export function sourceXyxyToDisplay(
  box: readonly [number, number, number, number],
  sourceWidth: number,
  sourceHeight: number,
  content: Rect
): Rect {
  const [x1, y1, x2, y2] = box;
  return sourceBoxToDisplay({ x: x1, y: y1, width: x2 - x1, height: y2 - y1 }, sourceWidth, sourceHeight, content);
}

/** Map a point in original-frame pixels into the displayed content rect. */
export function sourcePointToDisplay(
  x: number,
  y: number,
  sourceWidth: number,
  sourceHeight: number,
  content: Rect
): { x: number; y: number } {
  return {
    x: content.x + (x * content.width) / sourceWidth,
    y: content.y + (y * content.height) / sourceHeight,
  };
}
