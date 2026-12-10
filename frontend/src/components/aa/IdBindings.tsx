// Annotation ID <-> tracker ID bindings (the label file's track_ids).

import { useState } from "react";
import type { Track } from "../../api/jobs";

interface IdBindingsProps {
  trackIds: Record<string, number>;
  tracks: Track[];
  fps: number;
  /** IDs used by at least one annotation; they cannot be removed. */
  usedIds: ReadonlySet<string>;
  selectedTrackId: number | null;
  onAdd: (id: string, trackId: number) => void;
  onRebind: (id: string, trackId: number) => void;
  onRemove: (id: string) => void;
  onShowTrack: (track: Track) => void;
}

const PRIORITY_CLASSES = ["person", "laptop", "backpack", "suitcase"];

function sortTracks(tracks: Track[]): Track[] {
  const rank = (track: Track) => {
    const index = PRIORITY_CLASSES.indexOf(track.class);
    return index === -1 ? PRIORITY_CLASSES.length : index;
  };
  return [...tracks].sort((a, b) => rank(a) - rank(b) || a.id - b.id);
}

function trackLabel(track: Track, fps: number): string {
  const span = fps > 0
    ? `${(track.first_frame / fps).toFixed(1)}–${(track.last_frame / fps).toFixed(1)} s`
    : `frames ${track.first_frame}–${track.last_frame}`;
  return `#${track.id} ${track.class} · ${span}`;
}

function suggestId(className: string, existing: Record<string, number>): string {
  const prefix = className.replace(/[^a-z0-9]+/gi, "_").toLowerCase() || "object";
  for (let n = 1; ; n++) {
    const id = `${prefix}_${String(n).padStart(2, "0")}`;
    if (!(id in existing)) return id;
  }
}

export default function IdBindings({
  trackIds,
  tracks,
  fps,
  usedIds,
  selectedTrackId,
  onAdd,
  onRebind,
  onRemove,
  onShowTrack,
}: IdBindingsProps) {
  const [newId, setNewId] = useState("");
  const [newTrack, setNewTrack] = useState("");
  const sorted = sortTracks(tracks);
  const byId = new Map(tracks.map((track) => [track.id, track]));
  const entries = Object.entries(trackIds);

  const trimmed = newId.trim();
  const duplicate = trimmed in trackIds;
  const canAdd = trimmed !== "" && newTrack !== "" && !duplicate;

  function chooseTrack(value: string) {
    setNewTrack(value);
    const track = byId.get(Number(value));
    if (track && !newId.trim()) setNewId(suggestId(track.class, trackIds));
  }

  function add() {
    if (!canAdd) return;
    onAdd(trimmed, Number(newTrack));
    setNewId("");
    setNewTrack("");
  }

  return (
    <div className="bindings">
      <p className="hint">
        Bind each participant and object ID (e.g. <code>person_01</code>, <code>laptop_01</code>) to the
        tracker ID it has in this recording. Keep one ID per real person or object.
      </p>

      {entries.length === 0 && <p className="emptyText">No IDs yet.</p>}

      {entries.length > 0 && (
        <table className="bindingTable">
          <tbody>
            {entries.map(([id, trackerId]) => {
              const track = byId.get(trackerId);
              return (
                <tr key={id} className={trackerId === selectedTrackId ? "selected" : undefined}>
                  <td>
                    <code>{id}</code>
                  </td>
                  <td>
                    <select
                      value={String(trackerId)}
                      onChange={(event) => onRebind(id, Number(event.target.value))}
                      aria-label={`Tracker for ${id}`}
                    >
                      {!track && <option value={String(trackerId)}>#{trackerId} (not in this job)</option>}
                      {sorted.map((option) => (
                        <option key={option.id} value={String(option.id)}>
                          {trackLabel(option, fps)}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="rowActions">
                    <button type="button" className="linkButton" disabled={!track} onClick={() => track && onShowTrack(track)}>
                      Show
                    </button>
                    <button
                      type="button"
                      className="linkButton dangerLink"
                      disabled={usedIds.has(id)}
                      title={usedIds.has(id) ? "Used by an annotation" : undefined}
                      onClick={() => onRemove(id)}
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      <div className="bindingForm">
        <select value={newTrack} onChange={(event) => chooseTrack(event.target.value)} aria-label="Track to bind">
          <option value="">Choose a track…</option>
          {sorted.map((track) => (
            <option key={track.id} value={String(track.id)}>
              {trackLabel(track, fps)}
            </option>
          ))}
        </select>
        <input
          value={newId}
          onChange={(event) => setNewId(event.target.value)}
          placeholder="person_01"
          aria-label="Annotation ID"
        />
        <button type="button" className="secondaryButton" onClick={add} disabled={!canAdd}>
          Add ID
        </button>
      </div>
      {duplicate && <p className="errorText">{trimmed} is already bound.</p>}
      {tracks.length === 0 && (
        <p className="hint">
          This job has no tracks. Create the job with <code>person</code> and the target object classes
          (laptop/backpack/suitcase) and <code>MOVDET_PROCESSOR=pipeline</code>.
        </p>
      )}
    </div>
  );
}
