// Map source time to the evidence clip (DIP-60, src/vision/alert_evidence.py).
// Output frame k shows the latest observed sample at or before
// start_s + k / fps; sample_timestamps_s are the observed source samples.
// The forecast moment is the first output frame showing the sample that the
// forecast was issued on (or the latest sample before it).

import type { ClipInfo } from "../../api/aa/alerts";

export interface ClipMoment {
  /** Seek target inside the clip, or null when the moment is outside the coverage. */
  clipTimeS: number | null;
  /** Clip duration in seconds (frames / fps). */
  durationS: number;
  /** Seconds of evidence before / after the forecast moment that the clip covers. */
  beforeS: number;
  afterS: number;
  inCoverage: boolean;
}

export function forecastMomentInClip(clip: ClipInfo, observationTimeS: number): ClipMoment {
  const fps = clip.fps && clip.fps > 0 ? clip.fps : 0;
  const durationS = fps > 0 ? clip.frames / fps : 0;
  const start = clip.start_s;
  const end = clip.end_s;
  if (fps === 0 || start === null || end === null || clip.frames <= 0) {
    return { clipTimeS: null, durationS, beforeS: 0, afterS: 0, inCoverage: false };
  }
  const inCoverage = observationTimeS >= start - 1e-9 && observationTimeS <= end + 1e-9;
  const beforeS = Math.max(0, Math.min(observationTimeS, end) - start);
  const afterS = Math.max(0, end - Math.max(observationTimeS, start));
  if (!inCoverage) return { clipTimeS: null, durationS, beforeS, afterS, inCoverage };

  // Latest observed sample at or before the forecast observation.
  let sample = observationTimeS;
  const samples = clip.sample_timestamps_s;
  if (samples.length > 0) {
    let found: number | null = null;
    for (const t of samples) {
      if (t <= observationTimeS + 1e-9) found = t;
      else break;
    }
    sample = found ?? samples[0];
  }
  const frame = Math.min(clip.frames - 1, Math.max(0, Math.ceil((sample - start) * fps - 1e-6)));
  // A quarter frame in, so rounding in the decoder still shows that frame.
  return { clipTimeS: (frame + 0.25) / fps, durationS, beforeS, afterS, inCoverage };
}

/** Source time shown at a clip position (for the "now at" label). */
export function sourceTimeAt(clip: ClipInfo, clipTimeS: number): number | null {
  if (!clip.fps || clip.start_s === null) return null;
  const frame = Math.max(0, Math.floor(clipTimeS * clip.fps + 1e-6));
  return clip.start_s + frame / clip.fps;
}
