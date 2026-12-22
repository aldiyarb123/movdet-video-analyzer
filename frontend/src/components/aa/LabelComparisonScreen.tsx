// DIP-76: side-by-side comparison of two independent label files of one recording.
// The files are only read: nothing is normalized, saved or merged. Disagreements
// are resolved in the annotation screen; the comparison export is the record of
// the review (who compared, both file hashes, whether the labels agree).

import { useEffect, useMemo, useRef, useState } from "react";
import {
  compareLabelFiles,
  comparisonRecord,
  serializeComparisonCsv,
  serializeComparisonJson,
  sha256Hex,
  type CompareOptions,
  type Disagreement,
  type EpisodePair,
  type EpisodeView,
  type FrameDiffStats,
  type IdentityMode,
  type LabelSource,
  type TimeField,
} from "../../api/aa/labelComparison";
import { exportFileName, parseLabelFile } from "../../api/aa/labelFile";
import type { LabelFile } from "../../api/aa/types";
import { validateLabelFile, type ValidationContext } from "../../api/aa/validation";
import { ApiError, getJob, getTracks, jobVideoUrl, type Job, type TracksResponse } from "../../api/jobs";
import TrackOverlayPlayer, { type TrackOverlayPlayerHandle } from "../TrackOverlayPlayer";
import "./AnnotationScreen.css";
import "./LabelComparison.css";

interface LabelComparisonScreenProps {
  jobId: string | null;
  onBack: (() => void) | null;
}

type Side = "a" | "b";
type ReadFile = { name: string; sha256: string; file: LabelFile };
type Slot = { read: ReadFile } | { error: string } | null;

const REVIEWER_KEY = "motionscope.aa.reviewer";

function loadReviewer(): string {
  try {
    return localStorage.getItem(REVIEWER_KEY) ?? "";
  } catch {
    return "";
  }
}

function saveReviewer(name: string) {
  try {
    localStorage.setItem(REVIEWER_KEY, name);
  } catch {
    // Only a convenience; the name is typed again if storage is unavailable.
  }
}

function download(text: string, fileName: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  link.click();
  URL.revokeObjectURL(url);
}

function describeJobError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.kind === "network") return "The API server is unavailable. Enter the frame rate manually or retry.";
    if (error.status === 404) return "Job not found. Enter the frame rate manually.";
    return error.message;
  }
  return error instanceof Error ? error.message : "The job could not be loaded.";
}

const DISAGREEMENT_LABELS: Record<Disagreement, string> = {
  action: "action",
  outcome: "outcome",
  annotation_status: "status",
  visibility: "visibility",
  object_category: "category",
  participants: "participants",
  giver: "giver",
  receiver: "receiver",
  target_time: "target time",
  contact_time: "first contact",
  receiver_contact_time: "receiver contact",
  completion_time: "completion",
};

const TIME_ROWS: { field: TimeField; label: string }[] = [
  { field: "contact_time", label: "First contact (giver for handover)" },
  { field: "receiver_contact_time", label: "Receiver first contact" },
  { field: "completion_time", label: "Completion" },
];

function signed(value: number | null): string {
  if (value === null) return "—";
  return value > 0 ? `+${value}` : String(value);
}

function statsText(stats: FrameDiffStats, tolerance: number): string {
  if (stats.count === 0) return "no pairs with both times";
  const f = (value: number | null) => (value === null ? "—" : Number.isInteger(value) ? String(value) : value.toFixed(2));
  return (
    `${stats.count} pair(s): mean |Δ| ${f(stats.meanAbs)}, median ${f(stats.medianAbs)}, max ${f(stats.maxAbs)} frames; ` +
    `${stats.withinTolerance} within ±${tolerance}`
  );
}

function EpisodeCell({ view, disagreements }: { view: EpisodeView | null; disagreements: Disagreement[] }) {
  if (!view) return <td className="missingSide">not labelled</td>;
  const a = view.annotation;
  const mark = (key: Disagreement) => (disagreements.includes(key) ? "disagree" : undefined);
  const people = Array.isArray(a.participant_ids) ? a.participant_ids : [];
  return (
    <td>
      <div>
        <strong>#{view.episode}</strong> <span className={mark("action")}>{String(a.action)}</span> ·{" "}
        <span className={mark("outcome")}>{String(a.outcome)}</span>
      </div>
      <div className="hint">
        <span className={mark("annotation_status")}>{String(a.annotation_status)}</span> ·{" "}
        <span className={mark("visibility")}>{String(a.visibility)}</span> ·{" "}
        <span className={mark("object_category")}>
          {a.object_id || "no object"} ({String(a.object_category)})
        </span>
      </div>
      <div className="hint">
        <span className={mark("participants")}>{people.length ? people.join(", ") : "no participants"}</span>
        {a.action === "handover" && (
          <>
            {" "}· giver <span className={mark("giver")}>{a.giver_id ?? "—"}</span> → receiver{" "}
            <span className={mark("receiver")}>{a.receiver_id ?? "—"}</span>
          </>
        )}
      </div>
    </td>
  );
}

function FrameButton({ frame, onSeek }: { frame: number | null; onSeek: ((frame: number) => void) | null }) {
  if (frame === null) return <>—</>;
  if (!onSeek) return <>{frame}</>;
  return (
    <button type="button" className="linkButton" onClick={() => onSeek(frame)} title="Show this frame">
      {frame}
    </button>
  );
}

function PairRows({
  pair,
  index,
  onSeek,
}: {
  pair: EpisodePair;
  index: number;
  onSeek: ((frame: number) => void) | null;
}) {
  const statusClass = pair.status !== "matched" ? "unmatched" : pair.disagreements.length ? "disagreeRow" : "agreeRow";
  const targetLabel = (view: EpisodeView | null) =>
    view?.targetField === "receiver_contact_time" ? "receiver first contact" : view?.targetField ? "first contact" : "no target";
  return (
    <tbody className={statusClass}>
      <tr>
        <td rowSpan={2} className="pairNumber">
          {index + 1}
          <div className="hint">{pair.status === "matched" ? "matched" : pair.status === "only_a" ? "only A" : "only B"}</div>
        </td>
        <EpisodeCell view={pair.a} disagreements={pair.disagreements} />
        <td className="frameCell">
          <div className="hint">{targetLabel(pair.a)}</div>
          <FrameButton frame={pair.a?.targetFrame ?? null} onSeek={onSeek} />
        </td>
        <td className={pair.disagreements.includes("target_time") ? "frameCell diffCell disagree" : "frameCell diffCell"}>
          <div className="hint">Δ target</div>
          {signed(pair.targetDiffFrames)}
        </td>
        <td className="frameCell">
          <div className="hint">{targetLabel(pair.b)}</div>
          <FrameButton frame={pair.b?.targetFrame ?? null} onSeek={onSeek} />
        </td>
        <EpisodeCell view={pair.b} disagreements={pair.disagreements} />
        <td rowSpan={2}>
          {pair.status !== "matched" ? (
            <span className="issueBadge warning">unmatched</span>
          ) : pair.disagreements.length === 0 ? (
            <span className="issueBadge ok">agree</span>
          ) : (
            pair.disagreements.map((key) => (
              <span key={key} className="issueBadge error disagreementBadge">
                {DISAGREEMENT_LABELS[key]}
              </span>
            ))
          )}
        </td>
      </tr>
      <tr className="timesRow">
        <td colSpan={5}>
          <table className="timesTable">
            <tbody>
              {TIME_ROWS.map(({ field, label }) => {
                const a = pair.a?.frames[field] ?? null;
                const b = pair.b?.frames[field] ?? null;
                if (a === null && b === null) return null;
                return (
                  <tr key={field} className={pair.disagreements.includes(field) ? "disagree" : undefined}>
                    <td>{label}</td>
                    <td>
                      A <FrameButton frame={a} onSeek={onSeek} />
                    </td>
                    <td>
                      B <FrameButton frame={b} onSeek={onSeek} />
                    </td>
                    <td>Δ {signed(pair.diffFrames[field])}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </td>
      </tr>
    </tbody>
  );
}

export default function LabelComparisonScreen({ jobId, onBack }: LabelComparisonScreenProps) {
  const [job, setJob] = useState<{ job: Job; tracks: TracksResponse } | null>(null);
  const [jobError, setJobError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [manualFps, setManualFps] = useState("");
  const [slots, setSlots] = useState<Record<Side, Slot>>({ a: null, b: null });
  const [identity, setIdentity] = useState<IdentityMode>("tracker");
  const [maxPairGapS, setMaxPairGapS] = useState(2);
  const [toleranceFrames, setToleranceFrames] = useState(0);
  const [reviewer, setReviewer] = useState(loadReviewer);
  const [message, setMessage] = useState("");
  const playerRef = useRef<TrackOverlayPlayerHandle>(null);
  const inputs = { a: useRef<HTMLInputElement>(null), b: useRef<HTMLInputElement>(null) };

  useEffect(() => {
    if (!jobId) return;
    let active = true;
    Promise.all([getJob(jobId), getTracks(jobId)]).then(
      ([loadedJob, tracks]) => {
        if (!active) return;
        setJob({ job: loadedJob, tracks });
        setJobError("");
      },
      (error: unknown) => active && setJobError(describeJobError(error))
    );
    return () => {
      active = false;
    };
  }, [jobId, attempt]);

  const jobFps = job && job.tracks.fps > 0 ? job.tracks.fps : null;
  const fps = jobFps ?? Number(manualFps);
  const context: ValidationContext = useMemo(
    () =>
      job
        ? {
            durationS: job.tracks.fps > 0 ? job.tracks.frames / job.tracks.fps : undefined,
            trackClasses: new Map(job.tracks.tracks.map((track) => [track.id, track.class])),
            trackSpans: new Map(job.tracks.tracks.map((track) => [track.id, track])),
            fps: job.tracks.fps,
          }
        : {},
    [job]
  );

  async function readSlot(side: Side, input: File | undefined) {
    if (inputs[side].current) inputs[side].current.value = "";
    if (!input) return;
    setMessage("");
    const bytes = await input.arrayBuffer();
    const parsed = parseLabelFile(new TextDecoder().decode(bytes));
    if (!parsed.ok) {
      setSlots((current) => ({ ...current, [side]: { error: `${input.name}: ${parsed.error}` } }));
      return;
    }
    const read: ReadFile = { name: input.name, sha256: await sha256Hex(bytes), file: parsed.file };
    setSlots((current) => ({ ...current, [side]: { read } }));
  }

  // Validation is only reported; it uses the job's tracks when a job is open.
  const sources = useMemo(() => {
    const toSource = (slot: Slot): LabelSource | null => {
      if (!slot || !("read" in slot)) return null;
      const issues = validateLabelFile(slot.read.file, context);
      const errors = issues.filter((issue) => issue.level === "error").length;
      return { ...slot.read, validationErrors: errors, validationWarnings: issues.length - errors };
    };
    return { a: toSource(slots.a), b: toSource(slots.b) };
  }, [slots, context]);
  const sourceA = sources.a;
  const sourceB = sources.b;
  const allTrackIds = useMemo(() => new Set((job?.tracks.tracks ?? []).map((track) => track.id)), [job]);
  const options: CompareOptions = { fps, identity, maxPairGapS, toleranceFrames };
  const result = useMemo(
    () => (sourceA && sourceB ? compareLabelFiles(sourceA.file, sourceB.file, { fps, identity, maxPairGapS, toleranceFrames }) : null),
    [sourceA, sourceB, fps, identity, maxPairGapS, toleranceFrames]
  );

  function exportResult(format: "json" | "csv") {
    if (!sourceA || !sourceB || !result?.ok) return;
    const record = comparisonRecord(sourceA, sourceB, options, {
      reviewer,
      createdAt: new Date(),
      fpsSource: jobFps ? "job_tracks" : "manual",
      jobId: jobFps ? jobId : null,
    }, result);
    const stem = exportFileName(sourceA.file, "").replace(/\.json$/, "");
    const name = `${stem}.comparison.${format}`;
    if (format === "json") download(serializeComparisonJson(record), name, "application/json");
    else download(serializeComparisonCsv(record.pairs), name, "text/csv");
    setMessage(`Exported ${name}.`);
  }

  const seek = job ? (frame: number) => playerRef.current?.seekToFrame(frame) : null;

  return (
    <div className="annotationPage comparisonPage">
      <div className="resultsHeading">
        <div>
          <h1>Independent Label Comparison</h1>
          <p>
            Two label files of the same recording, side by side. Times are compared in frames of the original
            recording; the handover target is the receiver's first contact.
          </p>
        </div>
        {onBack && (
          <button className="backButton" onClick={onBack}>
            ← Back to annotation
          </button>
        )}
      </div>

      <div className="comparisonSetup">
        <section className="resultsCard">
          <h2>Recording and settings</h2>
          {jobId && !job && !jobError && <p className="emptyText">Loading job {jobId}…</p>}
          {jobError && (
            <p className="errorText">
              {jobError}{" "}
              <button type="button" className="linkButton" onClick={() => { setJobError(""); setAttempt((n) => n + 1); }}>
                Retry
              </button>
            </p>
          )}
          <div className="fieldGrid">
            <label>
              Frame rate (FPS)
              {jobFps ? (
                <input value={`${jobFps.toFixed(3)} (from job ${job?.job.filename})`} readOnly />
              ) : (
                <input
                  type="number"
                  min="1"
                  step="any"
                  value={manualFps}
                  onChange={(event) => setManualFps(event.target.value)}
                  placeholder="FPS of the original recording"
                />
              )}
            </label>
            <label>
              Same object/person by
              <select value={identity} onChange={(event) => setIdentity(event.target.value as IdentityMode)}>
                <option value="tracker">tracker ID (track_ids)</option>
                <option value="annotation_id">annotation ID (e.g. person_01)</option>
              </select>
            </label>
            <label>
              Max target gap to pair (s)
              <input
                type="number"
                min="0"
                step="0.1"
                value={maxPairGapS}
                onChange={(event) => setMaxPairGapS(Math.max(0, Number(event.target.value) || 0))}
              />
            </label>
            <label>
              Tolerance (± frames)
              <input
                type="number"
                min="0"
                step="1"
                value={toleranceFrames}
                onChange={(event) => setToleranceFrames(Math.max(0, Math.round(Number(event.target.value) || 0)))}
              />
            </label>
            <label>
              Compared by
              <input
                value={reviewer}
                onChange={(event) => {
                  setReviewer(event.target.value);
                  saveReviewer(event.target.value);
                }}
                placeholder="your name"
              />
            </label>
          </div>
          <p className="hint">
            The team has not fixed a timestamp tolerance yet (annotation protocol §13.2); the value used is saved in the
            export. Use annotation IDs when the two files were made on different analysis jobs, because tracker IDs can
            differ between runs.
          </p>
        </section>

        <section className="resultsCard">
          <h2>Label files</h2>
          <div className="labelSlots">
            {(["a", "b"] as const).map((side) => {
              const slot = slots[side];
              const source = sources[side];
              return (
                <div key={side} className="labelSlot">
                  <strong>Label {side.toUpperCase()}</strong>
                  <button type="button" className="secondaryButton" onClick={() => inputs[side].current?.click()}>
                    Choose JSON…
                  </button>
                  <input
                    ref={inputs[side]}
                    type="file"
                    accept=".json,application/json"
                    className="hiddenInput"
                    onChange={(event) => void readSlot(side, event.target.files?.[0])}
                  />
                  {slot && "error" in slot && <p className="errorText">{slot.error}</p>}
                  {source && (
                    <div className="hint">
                      <div>
                        <code>{source.name}</code> · {source.file.source_video_id} · {source.file.annotations.length}{" "}
                        episode(s)
                      </div>
                      <div>
                        SHA-256 <code title={source.sha256}>{source.sha256.slice(0, 16)}…</code>
                      </div>
                      <div className={source.validationErrors ? "errorText" : undefined}>
                        {source.validationErrors} validation error(s), {source.validationWarnings} warning(s)
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
          <p className="hint">
            Both files are only read. Nothing is changed, merged or saved. Resolve disagreements in the annotation
            screen and set <strong>confirmed</strong> there.
          </p>
        </section>
      </div>

      {job && (
        <section className="resultsCard comparisonPlayer">
          <TrackOverlayPlayer
            ref={playerRef}
            videoUrl={jobVideoUrl(job.job.id)}
            data={job.tracks}
            visibleTrackIds={allTrackIds}
            selectedTrackId={null}
            showOverlay
            keyboardShortcuts
          />
          <p className="hint">Click a frame number in the table to show it. ← / → one frame · Shift + ← / → ten frames.</p>
        </section>
      )}

      {result && !result.ok && (
        <div className="message errorMessage" role="alert">
          <strong>Cannot compare</strong>
          <p>{result.error}</p>
        </div>
      )}

      {result?.ok && sourceA && sourceB && (
        <>
          <section className="resultsCard">
            <h2>Summary</h2>
            {result.warnings.map((warning) => (
              <p key={warning} className="errorText">
                {warning}
              </p>
            ))}
            {(sourceA.validationErrors > 0 || sourceB.validationErrors > 0) && (
              <p className="errorText">A file has validation errors; open it in the annotation screen to see them.</p>
            )}
            <ul className="comparisonSummary">
              <li>
                Episodes: A {result.summary.episodesA}, B {result.summary.episodesB} · matched {result.summary.matched} ·
                only A {result.summary.onlyA} · only B {result.summary.onlyB}
              </li>
              <li>
                Action disagreements: {result.summary.actionDisagreements} · outcome disagreements:{" "}
                {result.summary.outcomeDisagreements} · pairs that fully agree: {result.summary.agreedPairs}
              </li>
              <li>Target time (all actions): {statsText(result.summary.target, toleranceFrames)}</li>
              <li>Pickup first contact: {statsText(result.summary.targetByAction.pickup, toleranceFrames)}</li>
              <li>Handover receiver first contact: {statsText(result.summary.targetByAction.handover, toleranceFrames)}</li>
            </ul>
            <p className={result.summary.fullAgreement ? "okText" : "errorText"}>
              {result.summary.fullAgreement
                ? "The two labels agree on every episode (within the tolerance)."
                : "The labels disagree; review the highlighted rows."}
            </p>
            <div className="fileActions">
              <button type="button" className="primaryButton compact" onClick={() => exportResult("json")}>
                Export JSON
              </button>
              <button type="button" className="secondaryButton" onClick={() => exportResult("csv")}>
                Export CSV
              </button>
              {!reviewer.trim() && <span className="hint">Enter “Compared by” to record who reviewed.</span>}
            </div>
            {message && (
              <p className="okText" role="status">
                {message}
              </p>
            )}
          </section>

          <section className="resultsCard">
            <h2>Episodes side by side</h2>
            <p className="hint">Δ = B − A in frames (positive: B marked later). Highlighted values disagree.</p>
            <div className="comparisonTableWrap">
              <table className="comparisonTable">
                <thead>
                  <tr>
                    <th>Pair</th>
                    <th>Label A · {sourceA.name}</th>
                    <th>A target frame</th>
                    <th>Δ</th>
                    <th>B target frame</th>
                    <th>Label B · {sourceB.name}</th>
                    <th>Disagreements</th>
                  </tr>
                </thead>
                {result.pairs.map((pair, index) => (
                  <PairRows key={index} pair={pair} index={index} onSeek={seek} />
                ))}
              </table>
            </div>
            {result.pairs.length === 0 && <p className="emptyText">Neither file has episodes.</p>}
          </section>
        </>
      )}
    </div>
  );
}
