// DIP-62 usability fix (D6): when the selected track has no box in the current frame,
// say so under the player instead of letting the box seem to vanish. The tracker
// reports a box only in frames where it detected the object.

import type { Track } from "../api/jobs";

const seconds = (frame: number, fps: number) => (fps > 0 ? `${(frame / fps).toFixed(2)} s` : `frame ${frame}`);

/** null when the track has a box in this frame. */
export function trackAbsenceNote(track: Track, frame: number, fps: number): string | null {
  const frames = track.boxes.map(([f]) => f);
  if (frames.includes(frame)) return null;
  const name = `Track #${track.id} (${track.class}) not detected in this frame`;
  const before = frames.filter((f) => f < frame);
  const after = frames.filter((f) => f > frame);
  if (before.length === 0 && after.length > 0) return `${name} — it first appears at ${seconds(Math.min(...after), fps)}.`;
  if (after.length === 0 && before.length > 0) return `${name} — it was last seen at ${seconds(Math.max(...before), fps)}.`;
  if (before.length > 0 && after.length > 0) {
    return (
      `${name} — the detector missed it here (for example, hidden or blurred). ` +
      `Last seen at ${seconds(Math.max(...before), fps)}, seen again at ${seconds(Math.min(...after), fps)}.`
    );
  }
  return `${name}.`;
}
