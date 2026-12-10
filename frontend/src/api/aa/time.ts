// Annotation times are seconds from the start of the original recording.
// A marked frame is stored as its start time (frame / fps), rounded to 1 ms.

export function frameToSeconds(frame: number, fps: number): number {
  if (!(fps > 0)) return 0;
  return Math.round((Math.max(0, frame) / fps) * 1000) / 1000;
}

/** Nearest frame for a stored time (tolerates the 1 ms rounding). */
export function secondsToFrame(seconds: number, fps: number): number {
  if (!(fps > 0) || !Number.isFinite(seconds)) return 0;
  return Math.max(0, Math.round(seconds * fps));
}
