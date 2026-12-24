// DIP-50: temporal interaction annotation of one finished job.
// Video and tracks come from the job API (DIP-48). The label file is stored on the
// server (PUT/GET /api/jobs/{id}/annotations, DIP-68/DIP-74) and autosaved as a
// local draft in this browser (src/api/aa/annotations.ts); it is also exported and
// imported as JSON in the format read by the training loader (src/data/aa_labels.py).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  deleteLocalDraft,
  describeStoreError,
  loadAnnotatorName,
  openLabelFile,
  putServerLabelFile,
  saveAnnotatorName,
  saveLocalDraft,
  type OpenedSource,
} from "../../api/aa/annotations";
import { ANNOTATION_HELP_STEPS, dismissAnnotationHelp, shouldShowAnnotationHelp } from "./annotationHelp";
import { exportFileName, normalizeAnnotation, normalizeLabelFile, parseLabelFile, serializeLabelFile } from "../../api/aa/labelFile";
import { OUTCOMES_BY_ACTION, type AaAction, type Annotation, type LabelFile } from "../../api/aa/types";
import { hasErrors, validateLabelFile, type ValidationIssue } from "../../api/aa/validation";
import { ApiError, getJob, getTracks, jobVideoUrl, type Job, type Track, type TracksResponse } from "../../api/jobs";
import TrackOverlayPlayer, { type TrackOverlayPlayerHandle } from "../TrackOverlayPlayer";
import EpisodeEditor from "./EpisodeEditor";
import IdBindings from "./IdBindings";
import "./AnnotationScreen.css";

interface AnnotationScreenProps {
  jobId: string;
  onBack: () => void;
  /** DIP-76: open the comparison of two independent label files for this job. */
  onCompare: () => void;
}

type Loaded = { job: Job; tracks: TracksResponse };

const SAVE_DELAY_MS = 400;

function fileStem(name: string): string {
  return name.replace(/\.[^.]+$/, "");
}

function emptyLabelFile(job: Job): LabelFile {
  return { source_video_id: fileStem(job.filename), session_id: "", track_ids: {}, annotations: [] };
}

function newAnnotation(action: AaAction, file: LabelFile, classes: ReadonlyMap<string, string>): Annotation {
  const objectId = Object.keys(file.track_ids).find((id) => {
    const cls = classes.get(id);
    return cls === "laptop" || cls === "backpack" || cls === "suitcase";
  }) ?? "";
  const objectClass = classes.get(objectId);
  return normalizeAnnotation(
    {
      source_video_id: file.source_video_id,
      session_id: file.session_id,
      participant_ids: [],
      object_id: objectId,
      object_category: objectClass === "backpack" || objectClass === "suitcase" ? objectClass : "laptop",
      action,
      contact_time: null,
      receiver_contact_time: null,
      completion_time: null,
      visibility: "clear",
      outcome: OUTCOMES_BY_ACTION[action][0],
      // DIP-76: confirmed means "checked against an independent label", so a new
      // episode starts unreviewed. Imported and saved files keep their status.
      annotation_status: "review_required",
      giver_id: null,
      receiver_id: null,
    },
    file,
    { trimNotes: false }
  );
}

function describeLoadError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.kind === "network") return "The API server is unavailable. Check that the backend is running.";
    if (error.status === 404) return "Job not found. It may have been deleted.";
    return error.message;
  }
  return error instanceof Error ? error.message : "Cannot open the annotation.";
}

function downloadText(text: string, fileName: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  link.click();
  URL.revokeObjectURL(url);
}

function summary(annotation: Annotation): string {
  const status = annotation.annotation_status === "confirmed" ? "" : ` · ${annotation.annotation_status}`;
  const outcome = annotation.action === "no_event" ? ` · ${annotation.outcome}` : "";
  return `${annotation.action}${outcome} · ${annotation.object_id || "no object"}${status}`;
}

export default function AnnotationScreen({ jobId, onBack, onCompare }: AnnotationScreenProps) {
  const [showHelp, setShowHelp] = useState(() => shouldShowAnnotationHelp());
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);

  const [file, setFile] = useState<LabelFile | null>(null);
  const [dirty, setDirty] = useState(false);
  const [savedAt, setSavedAt] = useState<Date | null>(null);
  const [saveError, setSaveError] = useState("");
  // DIP-74: server copy state.
  const [openedFrom, setOpenedFrom] = useState<OpenedSource>("empty");
  const [serverCopy, setServerCopy] = useState<LabelFile | null>(null);
  const [serverNote, setServerNote] = useState("");
  const [serverSavedAt, setServerSavedAt] = useState<Date | null>(null);
  const [synced, setSynced] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [annotator, setAnnotator] = useState(loadAnnotatorName);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const [currentFrame, setCurrentFrame] = useState(0);
  const [selectedTrackId, setSelectedTrackId] = useState<number | null>(null);
  const [showOverlay, setShowOverlay] = useState(true);
  const playerRef = useRef<TrackOverlayPlayerHandle>(null);
  const importRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      const job = await getJob(jobId);
      if (job.status !== "done") {
        throw new Error(`Annotation needs a finished job; this job is ${job.status}.`);
      }
      const [tracks, opened] = await Promise.all([getTracks(jobId), openLabelFile(jobId)]);
      if (!active) return;
      setLoaded({ job, tracks });
      setFile(opened.file ?? emptyLabelFile(job));
      setSavedAt(opened.savedAt);
      setSelected(opened.file?.annotations.length ? 0 : null);
      setOpenedFrom(opened.source);
      setServerCopy(opened.serverFile);
      setServerNote(opened.serverError ?? "");
      setSynced(opened.source === "server");
    })().catch((error: unknown) => {
      if (active) setLoadError(describeLoadError(error));
    });
    return () => {
      active = false;
    };
  }, [jobId, attempt]);

  // Corrections are saved automatically shortly after each change.
  useEffect(() => {
    if (!dirty || !file) return;
    const timer = setTimeout(() => {
      try {
        setSavedAt(saveLocalDraft(jobId, file, false));
        setSaveError("");
        setDirty(false);
        setSynced(false);
      } catch (error) {
        setSaveError(error instanceof Error ? error.message : "The draft could not be saved.");
      }
    }, SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [dirty, file, jobId]);

  const tracks = loaded?.tracks;
  const fps = tracks?.fps ?? 0;
  const trackById = useMemo(() => new Map((tracks?.tracks ?? []).map((track) => [track.id, track])), [tracks]);
  const trackClasses = useMemo(
    () => new Map((tracks?.tracks ?? []).map((track) => [track.id, track.class])),
    [tracks]
  );
  const visibleTrackIds = useMemo(() => new Set(trackById.keys()), [trackById]);
  const bindingClasses = useMemo(() => {
    const map = new Map<string, string>();
    for (const [id, trackerId] of Object.entries(file?.track_ids ?? {})) {
      const cls = trackClasses.get(trackerId);
      if (cls) map.set(id, cls);
    }
    return map;
  }, [file?.track_ids, trackClasses]);

  const context = useMemo(
    () => ({
      durationS: tracks && tracks.fps > 0 ? tracks.frames / tracks.fps : undefined,
      trackClasses,
      trackSpans: trackById,
      fps: tracks?.fps,
    }),
    [tracks, trackClasses, trackById]
  );
  const issues = useMemo(() => (file ? validateLabelFile(file, context) : []), [file, context]);
  const issuesByAnnotation = useMemo(() => {
    const map = new Map<number, ValidationIssue[]>();
    for (const issue of issues) {
      if (issue.annotation === null) continue;
      map.set(issue.annotation, [...(map.get(issue.annotation) ?? []), issue]);
    }
    return map;
  }, [issues]);
  const usedIds = useMemo(
    () =>
      new Set(
        (file?.annotations ?? []).flatMap((a) => [
          a.object_id,
          ...(Array.isArray(a.participant_ids) ? a.participant_ids : []),
        ])
      ),
    [file]
  );

  const onFrameChange = useCallback((frame: number) => setCurrentFrame(frame), []);

  function edit(change: (current: LabelFile) => LabelFile) {
    setFile((current) => (current ? change(current) : current));
    setDirty(true);
    setMessage(null);
  }

  function setRecordingField(field: "source_video_id" | "session_id", value: string) {
    edit((current) => ({
      ...current,
      [field]: value,
      annotations: current.annotations.map((annotation) => ({ ...annotation, [field]: value })),
    }));
  }

  function updateAnnotation(index: number, annotation: Annotation) {
    edit((current) => ({
      ...current,
      annotations: current.annotations.map((existing, i) =>
        i === index ? normalizeAnnotation(annotation, current, { trimNotes: false }) : existing
      ),
    }));
  }

  function addAnnotation(action: AaAction) {
    if (!file) return;
    const annotation = newAnnotation(action, file, bindingClasses);
    edit((current) => ({ ...current, annotations: [...current.annotations, annotation] }));
    setSelected(file.annotations.length);
  }

  function duplicateAnnotation(index: number) {
    if (!file) return;
    edit((current) => ({
      ...current,
      annotations: [...current.annotations.slice(0, index + 1), { ...current.annotations[index] }, ...current.annotations.slice(index + 1)],
    }));
    setSelected(index + 1);
  }

  function removeAnnotation(index: number) {
    if (!window.confirm(`Delete episode #${index + 1}?`)) return;
    edit((current) => ({ ...current, annotations: current.annotations.filter((_, i) => i !== index) }));
    setSelected(null);
  }

  function showTrack(track: Track) {
    setSelectedTrackId(track.id);
    playerRef.current?.seekToFrame(track.first_frame);
  }

  function exportFile() {
    if (!file) return;
    const normalized = normalizeLabelFile(file);
    const exportIssues = validateLabelFile(normalized, context);
    if (hasErrors(exportIssues)) {
      setMessage({ kind: "error", text: "Fix the errors listed below before exporting." });
      return;
    }
    const name = exportFileName(normalized, annotator);
    downloadText(serializeLabelFile(normalized), name);
    setMessage({ kind: "ok", text: `Exported ${name} with ${normalized.annotations.length} annotation(s).` });
  }

  async function importFile(input: File | undefined) {
    if (!input || !file) return;
    const parsed = parseLabelFile(await input.text());
    if (importRef.current) importRef.current.value = "";
    if (!parsed.ok) {
      setMessage({ kind: "error", text: `${input.name} was not imported: ${parsed.error}` });
      return;
    }
    const imported = parsed.file;
    const otherVideo =
      imported.source_video_id !== file.source_video_id
        ? ` Its source_video_id is "${imported.source_video_id}", the current draft uses "${file.source_video_id}".`
        : "";
    if (
      (file.annotations.length > 0 || Object.keys(file.track_ids).length > 0) &&
      !window.confirm(`Replace the current draft with ${input.name}?${otherVideo}`)
    ) {
      return;
    }
    edit(() => imported);
    setSelected(imported.annotations.length ? 0 : null);
    const found = validateLabelFile(imported, context);
    const errors = found.filter((issue) => issue.level === "error").length;
    const warnings = found.length - errors;
    setMessage({
      kind: errors ? "error" : "ok",
      text: `Imported ${input.name}: ${imported.annotations.length} annotation(s), ${errors} error(s), ${warnings} warning(s).`,
    });
  }

  // DIP-74: store the validated file on the server; the local draft is marked as synced.
  async function saveToServer() {
    if (!file) return;
    const normalized = normalizeLabelFile(file);
    if (hasErrors(validateLabelFile(normalized, context))) {
      setMessage({ kind: "error", text: "Fix the errors listed below before saving to the server." });
      return;
    }
    setUploading(true);
    try {
      const stored = await putServerLabelFile(jobId, normalized);
      saveLocalDraft(jobId, normalized, true);
      setServerSavedAt(new Date());
      setServerCopy(null);
      setServerNote("");
      setSynced(true);
      setMessage({
        kind: "ok",
        text:
          `Saved to the server: ${stored.annotations} annotation(s).` +
          (stored.reviewed ? "" : " The file is marked reviewed: false, so its events are review_pending."),
      });
    } catch (error) {
      setMessage({ kind: "error", text: describeStoreError(error) });
    } finally {
      setUploading(false);
    }
  }

  function loadServerCopy() {
    if (!serverCopy) return;
    if (!window.confirm("Replace the local draft with the server copy? Export the draft first if you need it.")) return;
    setFile(serverCopy);
    saveLocalDraft(jobId, serverCopy, true);
    setSelected(serverCopy.annotations.length ? 0 : null);
    setServerCopy(null);
    setSynced(true);
    setDirty(false);
    setOpenedFrom("server");
    setMessage({ kind: "ok", text: "Opened the server copy." });
  }

  async function discardDraft() {
    if (!loaded || !window.confirm("Discard the local draft for this job? Export it first if you need it.")) return;
    deleteLocalDraft(jobId);
    setDirty(false);
    setSavedAt(null);
    try {
      const opened = await openLabelFile(jobId);
      setFile(opened.file ?? emptyLabelFile(loaded.job));
      setSelected(opened.file?.annotations.length ? 0 : null);
      setOpenedFrom(opened.source);
      setServerCopy(null);
      setServerNote(opened.serverError ?? "");
      setSynced(opened.source === "server");
      setMessage({ kind: "ok", text: opened.source === "server" ? "Draft discarded; the server copy is open." : "Draft discarded." });
    } catch (error) {
      setFile(emptyLabelFile(loaded.job));
      setSelected(null);
      setMessage({ kind: "error", text: `Draft discarded. ${describeStoreError(error)}` });
    }
  }

  if (loadError) {
    return (
      <div className="annotationPage">
        <div className="message errorMessage" role="alert">
          <strong>Cannot open the annotation screen</strong>
          <p>{loadError}</p>
          <div className="rowActions">
            <button type="button" className="secondaryButton" onClick={() => { setLoadError(""); setAttempt((n) => n + 1); }}>
              Retry
            </button>
            <button type="button" className="secondaryButton" onClick={onBack}>
              Back to results
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!loaded || !file || !tracks) return <p className="emptyText">Loading job, tracks and draft…</p>;

  const errorCount = issues.filter((issue) => issue.level === "error").length;
  const warningCount = issues.length - errorCount;
  const current = selected !== null ? file.annotations[selected] : undefined;

  return (
    <div className="annotationPage">
      <div className="resultsHeading">
        <div>
          <h1>Interaction Annotation</h1>
          <p>
            Job <code>{jobId}</code> · {loaded.job.filename} · {tracks.width}×{tracks.height} · {tracks.fps.toFixed(2)} FPS ·{" "}
            {(tracks.frames / (tracks.fps || 1)).toFixed(2)} s
          </p>
        </div>
        <div className="headingActions">
          {!showHelp && (
            <button type="button" className="linkButton" onClick={() => setShowHelp(true)} title="Show the short guide again">
              ? How to mark a moment
            </button>
          )}
          <button className="backButton" onClick={onBack}>
            ← Back to results
          </button>
        </div>
      </div>

      {showHelp && (
        <section className="resultsCard annotationHelp" role="note" aria-label="How to mark a moment">
          <h2>How to mark a moment</h2>
          <ol>
            {ANNOTATION_HELP_STEPS.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
          <button
            type="button"
            className="primaryButton compact"
            onClick={() => {
              dismissAnnotationHelp();
              setShowHelp(false);
            }}
          >
            Got it
          </button>
        </section>
      )}

      <div className="annotationLayout">
        <section className="resultsCard playerColumn">
          <TrackOverlayPlayer
            ref={playerRef}
            videoUrl={jobVideoUrl(jobId)}
            data={tracks}
            visibleTrackIds={visibleTrackIds}
            selectedTrackId={selectedTrackId}
            showOverlay={showOverlay}
            onFrameChange={onFrameChange}
            keyboardShortcuts
          />
          <div className="playerFooter">
            <label className="overlayToggle">
              <input type="checkbox" checked={showOverlay} onChange={(event) => setShowOverlay(event.target.checked)} />
              Show track boxes
            </label>
            <span className="hint">← / → one frame · Shift + ← / → ten frames</span>
          </div>
        </section>

        <div className="panelColumn">
          <section className="resultsCard">
            <h2>Recording</h2>
            <div className="fieldGrid">
              <label>
                source_video_id
                <input value={file.source_video_id} onChange={(event) => setRecordingField("source_video_id", event.target.value)} />
              </label>
              <label>
                session_id
                <input value={file.session_id} onChange={(event) => setRecordingField("session_id", event.target.value)} placeholder="S001" />
              </label>
              <label>
                Annotator (file name only)
                <input
                  value={annotator}
                  onChange={(event) => {
                    setAnnotator(event.target.value);
                    saveAnnotatorName(event.target.value);
                  }}
                  placeholder="your name"
                />
              </label>
            </div>
            {openedFrom === "draft" && serverCopy && (
              <div className="message warningMessage">
                <p>
                  A local draft with changes not yet on the server is open. The server also has a copy of this job's
                  labels.
                </p>
                <button type="button" className="secondaryButton" onClick={loadServerCopy}>
                  Open the server copy instead
                </button>
              </div>
            )}
            {serverNote && <p className="errorText">{serverNote}</p>}
            {file.reviewed === false && (
              <p className="hint guidance">
                This file is marked <code>reviewed: false</code> (DIP-68 draft): search shows its events as
                review_pending and training rejects it. The flag is kept when saving.
              </p>
            )}
            <div className="fileActions">
              <button type="button" className="primaryButton compact" onClick={() => void saveToServer()} disabled={uploading} title="Store these labels on the server; object-event search then uses them">
                {uploading ? "Saving to server…" : "Save to server"}
              </button>
              <button type="button" className="secondaryButton" onClick={exportFile} title="Download the labels as a JSON file (the hand-off to training)">
                Export JSON
              </button>
              <button type="button" className="secondaryButton" onClick={() => importRef.current?.click()} title="Load labels from a JSON file into this screen">
                Import JSON…
              </button>
              <input
                ref={importRef}
                type="file"
                accept=".json,application/json"
                className="hiddenInput"
                onChange={(event) => void importFile(event.target.files?.[0])}
              />
              <button type="button" className="secondaryButton" onClick={onCompare} title="Compare two label files of this recording made by different people">
                Compare independent labels…
              </button>
              <button type="button" className="linkButton dangerLink" onClick={() => void discardDraft()} title="Delete the unsaved local draft of this job (asks first)">
                Discard draft
              </button>
            </div>
            <p className="hint">
              {saveError ? (
                <span className="errorText">{saveError}</span>
              ) : dirty ? (
                "Saving…"
              ) : synced ? (
                serverSavedAt ? `Saved to the server at ${serverSavedAt.toLocaleTimeString()}.` : "Same as the server copy."
              ) : savedAt ? (
                `Draft saved in this browser at ${savedAt.toLocaleTimeString()}; not on the server yet.`
              ) : (
                "Not saved yet."
              )}{" "}
              The server copy is used by object-event search; the exported file is the hand-off to training.
            </p>
            {message && (
              <p className={message.kind === "error" ? "errorText" : "okText"} role="status">
                {message.text}
              </p>
            )}
          </section>

          <section className="resultsCard">
            <h2>Participant and Object IDs</h2>
            <IdBindings
              trackIds={file.track_ids}
              tracks={tracks.tracks}
              fps={fps}
              usedIds={usedIds}
              selectedTrackId={selectedTrackId}
              onAdd={(id, trackerId) => edit((c) => ({ ...c, track_ids: { ...c.track_ids, [id]: trackerId } }))}
              onRebind={(id, trackerId) => edit((c) => ({ ...c, track_ids: { ...c.track_ids, [id]: trackerId } }))}
              onRemove={(id) =>
                edit((c) => {
                  const rest = { ...c.track_ids };
                  delete rest[id];
                  return { ...c, track_ids: rest };
                })
              }
              onShowTrack={showTrack}
            />
          </section>

          <section className="resultsCard">
            <h2>Episodes</h2>
            <div className="fileActions">
              <button type="button" className="secondaryButton" onClick={() => addAnnotation("pickup")} title="Add a pickup episode; then set its times with “Set = frame”">+ Pickup</button>
              <button type="button" className="secondaryButton" onClick={() => addAnnotation("handover")} title="Add a handover episode; then set its times with “Set = frame”">+ Handover</button>
              <button type="button" className="secondaryButton" onClick={() => addAnnotation("no_event")} title="Add an episode where nothing was picked up or handed over">+ No event</button>
            </div>
            {file.annotations.length === 0 && <p className="emptyText">No episodes yet.</p>}
            <ul className="episodeList">
              {file.annotations.map((annotation, index) => {
                const found = issuesByAnnotation.get(index) ?? [];
                const errors = found.filter((issue) => issue.level === "error").length;
                return (
                  <li key={index}>
                    <button
                      type="button"
                      className={index === selected ? "episodeItem selected" : "episodeItem"}
                      onClick={() => setSelected(index)}
                    >
                      <span>
                        #{index + 1} {summary(annotation)}
                      </span>
                      {errors > 0 ? (
                        <span className="issueBadge error">{errors} error{errors > 1 ? "s" : ""}</span>
                      ) : found.length > 0 ? (
                        <span className="issueBadge warning">{found.length} warning{found.length > 1 ? "s" : ""}</span>
                      ) : (
                        <span className="issueBadge ok">valid</span>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>

          {current && selected !== null && (
            <section className="resultsCard">
              <div className="editorHeading">
                <h2>Episode #{selected + 1}</h2>
                <div className="rowActions">
                  <button type="button" className="linkButton" onClick={() => duplicateAnnotation(selected)}>Duplicate</button>
                  <button type="button" className="linkButton dangerLink" onClick={() => removeAnnotation(selected)}>Delete</button>
                </div>
              </div>
              <EpisodeEditor
                annotation={current}
                bindingIds={Object.keys(file.track_ids)}
                trackIds={file.track_ids}
                bindingClasses={bindingClasses}
                fps={fps}
                currentFrame={currentFrame}
                onChange={(annotation) => updateAnnotation(selected, annotation)}
                onSeekFrame={(frame) => playerRef.current?.seekToFrame(frame)}
              />
            </section>
          )}

          <section className="resultsCard">
            <h2>
              Validation · {errorCount} error{errorCount === 1 ? "" : "s"}, {warningCount} warning{warningCount === 1 ? "" : "s"}
            </h2>
            <p className="hint">
              Checked against annotation.schema.json, the training loader rules and this job. Errors block export.
            </p>
            {issues.length === 0 && <p className="okText">The file is valid.</p>}
            <ul className="issueList">
              {issues.map((issue, index) => (
                <li key={index} className={issue.level}>
                  {issue.annotation !== null ? (
                    <button type="button" className="linkButton" onClick={() => setSelected(issue.annotation)}>
                      Episode #{issue.annotation + 1}
                    </button>
                  ) : (
                    <strong>File</strong>
                  )}
                  : {issue.message}
                </li>
              ))}
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
}
