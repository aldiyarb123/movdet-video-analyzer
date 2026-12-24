// DIP-48: results of one analysis job — live status, then video with real tracks.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  cancelJob,
  getHealth,
  getTracks,
  jobVideoUrl,
  trackName,
  watchJob,
  type AnalysisSettings,
  type Job,
  type JobStatus,
  type Track,
  type TracksResponse,
} from "../api/jobs";
import { loadForecastForm, saveForecastForm } from "../api/aa/forecastSettings";
import { getJobForecasts, type ForecastAction, type ForecastFrame, type ForecastOutput } from "../api/aa/forecasts";
import ForecastGroupCard from "./aa/ForecastGroupCard";
import { DEFAULT_GROUPING_WINDOW_S, groupsAt } from "./aa/forecastGroups";
import SavedAlertsPanel from "./aa/SavedAlertsPanel";
import CandidatesPanel from "./aa/CandidatesPanel";
import { highlightsByFrame } from "./aa/forecastHighlights";
import ObjectEventsPanel from "./aa/ObjectEventsPanel";
import { OBJECT_CLASSES } from "../api/aa/objectEvents";
import ForecastSummaryPanel, { type ForecastLoadError } from "./aa/ForecastSummaryPanel";
import { openAlertLog } from "../navigation";
import { queryFromFilters } from "./alerts/alertFilters";
import { frameAtTime } from "./overlayGeometry";
import { trackAbsenceNote } from "./trackPresence";
import TrackOverlayPlayer, { type TrackOverlayPlayerHandle } from "./TrackOverlayPlayer";
import "./ResultsViewer.css";

interface ResultsViewerProps {
  jobId: string;
  // DIP-75: navigation callbacks are optional; the search-time study embeds the
  // viewer without buttons that leave the task screen.
  onBack?: () => void;
  onAnnotate?: () => void;
  /** DIP-55: open the upload form with this job's settings. */
  onReuseSettings?: (settings: AnalysisSettings) => void;
  /** DIP-62: open the recording at this source time (seconds), e.g. from the alert log. */
  startTimeS?: number | null;
}

const STATUS_LABELS: Record<JobStatus, string> = {
  queued: "Queued",
  running: "Running",
  done: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
};

function describeError(error: ApiError): string {
  if (error.kind === "network") return "The API server is unavailable. Check that the backend is running.";
  if (error.status === 404) return "Job not found. It may have been deleted.";
  return error.message;
}

function formatSeconds(frame: number, fps: number): string {
  return fps > 0 ? `${(frame / fps).toFixed(2)} s` : `frame ${frame}`;
}

function movingLabel(moving: boolean | null): { text: string; className: string } {
  if (moving === true) return { text: "Moving", className: "movingTag" };
  if (moving === false) return { text: "Stationary", className: "staticTag" };
  return { text: "Unknown", className: "unknownTag" };
}

export default function ResultsViewer({ jobId, onBack, onAnnotate, onReuseSettings, startTimeS = null }: ResultsViewerProps) {
  const [job, setJob] = useState<Job | null>(null);
  const [watchError, setWatchError] = useState<ApiError | null>(null);
  const [watchAttempt, setWatchAttempt] = useState(0);

  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState("");

  const [tracks, setTracks] = useState<TracksResponse | null>(null);
  const [tracksError, setTracksError] = useState<ApiError | null>(null);
  const [tracksAttempt, setTracksAttempt] = useState(0);
  const [processor, setProcessor] = useState<string | null>(null);
  const [videoError, setVideoError] = useState(false);

  const [showOverlay, setShowOverlay] = useState(true);
  const [movingOnly, setMovingOnly] = useState(false);
  const [selectedTrackId, setSelectedTrackId] = useState<number | null>(null);
  const [currentFrame, setCurrentFrame] = useState(0);
  // DIP-74: item chosen for the object-event search and participants to emphasize.
  const [searchObjectId, setSearchObjectId] = useState<number | null>(null);
  const [eventHighlight, setEventHighlight] = useState<Map<number, string> | null>(null);
  // DIP-62 usability fix (D3): a clicked person explains how to choose an item instead.
  const [personHintId, setPersonHintId] = useState<number | null>(null);
  const playerRef = useRef<TrackOverlayPlayerHandle>(null);

  // Status: SSE with polling fallback, until done/failed/cancelled.
  useEffect(() => {
    return watchJob(jobId, { onUpdate: setJob, onError: setWatchError });
  }, [jobId, watchAttempt]);

  const isDone = job?.status === "done";

  // Results are only available after "done" (the API answers 409 before that).
  useEffect(() => {
    if (!isDone) return;
    const abort = new AbortController();
    getTracks(jobId, abort.signal).then(
      (data) => {
        if (abort.signal.aborted) return;
        setTracks(data);
        const namedObject = data.tracks.find((track) => track.display_label);
        setSearchObjectId(namedObject?.id ?? null);
      },
      (error: unknown) => {
        if (abort.signal.aborted) return;
        setTracksError(error instanceof ApiError ? error : new ApiError("invalid_response", String(error)));
      }
    );
    return () => abort.abort();
  }, [jobId, isDone, tracksAttempt]);

  const isEmpty = tracks !== null && tracks.tracks.length === 0;

  // DIP-61: forecasts of a finished anticipation job, shown on the recording.
  const anticipationOn = job?.settings.anticipation?.enabled === true;
  const [forecasts, setForecasts] = useState<ForecastOutput | null>(null);
  const [forecastError, setForecastError] = useState<ForecastLoadError | null>(null);
  const [displayActions, setDisplayActions] = useState<ForecastAction[]>(() => loadForecastForm("file").displayActions);

  useEffect(() => {
    if (!isDone || !anticipationOn) return;
    let active = true;
    getJobForecasts(jobId).then(
      (output) => {
        if (active) setForecasts(output);
      },
      (err: unknown) => {
        if (!active) return;
        const missing = err instanceof ApiError && err.status === 404;
        setForecastError({ text: err instanceof Error ? err.message : "Forecasts unavailable.", missing });
      }
    );
    return () => {
      active = false;
    };
  }, [jobId, isDone, anticipationOn]);

  const actionSet = useMemo(() => new Set(displayActions), [displayActions]);
  const forecastRecords = useMemo(() => (forecasts?.frames ?? []).flatMap((frame) => frame.forecasts), [forecasts]);
  const forecastHighlights = useMemo(() => highlightsByFrame(forecasts?.frames ?? [], actionSet), [forecasts, actionSet]);
  const currentTime = tracks && tracks.fps > 0 ? currentFrame / tracks.fps : 0;
  // Only forecasts observed up to the current time; seeking never reveals later ones.
  const groupingWindow = job?.settings.alerts?.grouping_window_s ?? DEFAULT_GROUPING_WINDOW_S;
  const alertsOn = job?.settings.alerts?.enabled === true;
  const activeGroups = useMemo(
    () => groupsAt(forecastRecords, currentTime, groupingWindow).filter((group) => actionSet.has(group.first.action)),
    [forecastRecords, currentTime, groupingWindow, actionSet]
  );
  const savedAlertFilters = useMemo(() => ({ source_kind: "file" as const, run_id: jobId }), [jobId]);
  const sampledFrame = useMemo(() => latestFrameAtOrBefore(forecasts?.frames ?? [], currentFrame), [forecasts, currentFrame]);

  function toggleDisplayAction(action: ForecastAction) {
    const next = displayActions.includes(action) ? displayActions.filter((a) => a !== action) : [...displayActions, action];
    setDisplayActions(next);
    saveForecastForm("file", { ...loadForecastForm("file"), displayActions: next });
  }

  function seekToTime(seconds: number) {
    if (tracks) playerRef.current?.seekToFrame(frameAtTime(seconds, tracks.fps, tracks.frames));
  }

  // Explain empty results when the backend runs the stub processor.
  useEffect(() => {
    if (!isEmpty) return;
    getHealth().then(
      (health) => setProcessor(health.processor),
      () => setProcessor(null)
    );
  }, [isEmpty]);

  const visibleTracks = useMemo(
    () => (tracks?.tracks ?? []).filter((track) => !movingOnly || track.moving === true),
    [tracks, movingOnly]
  );
  const visibleTrackIds = useMemo(() => new Set(visibleTracks.map((track) => track.id)), [visibleTracks]);
  const onFrameChange = useCallback((frame: number) => setCurrentFrame(frame), []);

  function retryWatch() {
    setWatchError(null);
    setWatchAttempt((value) => value + 1);
  }

  function retryTracks() {
    setTracksError(null);
    setTracksAttempt((value) => value + 1);
  }

  async function handleCancel() {
    setCancelling(true);
    setCancelError("");
    try {
      // A queued job is cancelled at once; a running job stays "running" until
      // the worker stops, and the final status arrives through the watcher.
      setJob(await cancelJob(jobId));
    } catch (error) {
      setCancelError(error instanceof ApiError ? describeError(error) : "Cancellation failed.");
    } finally {
      setCancelling(false);
    }
  }

  function selectTrack(track: Track) {
    setSelectedTrackId(track.id);
    playerRef.current?.seekToFrame(track.first_frame);
    if ((OBJECT_CLASSES as readonly string[]).includes(track.class)) chooseSearchObject(track.id);
    else setPersonHintId(track.class === "person" ? track.id : null);
  }

  // DIP-74: clicking an item box selects it for the search without moving the video.
  // DIP-62: person boxes are clickable too, but only to show how to choose an item.
  function selectItemBox(trackId: number) {
    setSelectedTrackId(trackId);
    if (tracks?.tracks.find((track) => track.id === trackId)?.class === "person") {
      setPersonHintId(trackId);
      return;
    }
    chooseSearchObject(trackId);
  }

  function chooseSearchObject(trackId: number | null) {
    setSearchObjectId(trackId);
    setEventHighlight(null);
    if (trackId !== null) setPersonHintId(null);
  }

  function isInCurrentFrame(track: Track): boolean {
    return track.boxes.some(([frame]) => frame === currentFrame);
  }

  const selectedTrack = tracks?.tracks.find((track) => track.id === selectedTrackId) ?? null;
  const absenceNote =
    selectedTrack && tracks && showOverlay ? trackAbsenceNote(selectedTrack, currentFrame, tracks.fps) : null;
  const canCancel = job?.status === "queued" || job?.status === "running";
  const progress = Math.round((job?.progress ?? 0) * 100);

  return (
    <div className="resultsPage">
      <div className="resultsHeading">
        <div>
          <h1>Review video</h1>
          {job && <p>{job.filename}</p>}
        </div>
        <div className="headingActions">
          {isDone && onAnnotate && (
            // DIP-62 usability fix (D10–D12): the way to annotation is the main action of the heading.
            <button
              type="button"
              className="primaryButton compact"
              onClick={onAnnotate}
              title="Open the annotation screen to mark pickup/handover moments frame by frame"
            >
              Mark an event
            </button>
          )}
          {isDone && job?.settings.alerts?.enabled && (
            // DIP-62 usability fix (D8, D9): the export lives in the alert log; this opens it filtered to the job.
            <button
              type="button"
              className="backButton"
              onClick={() => openAlertLog(queryFromFilters({ run_id: jobId }))}
              title="Open the alert log filtered to this job, where its alerts can be downloaded as CSV"
            >
              ⬇ Export this job&apos;s alerts (CSV)
            </button>
          )}
          {onBack && (
            <button className="backButton" onClick={onBack}>
              New video
            </button>
          )}
        </div>
      </div>

      <section className="resultsCard statusCard" aria-live="polite">
        {watchError ? (
          <div className="message errorMessage" role="alert">
            <strong>Cannot follow the job</strong>
            <p>{describeError(watchError)}</p>
            {watchError.status !== 404 && (
              <button type="button" className="secondaryButton" onClick={retryWatch}>
                Retry
              </button>
            )}
          </div>
        ) : !job ? (
          <p className="emptyText">Loading job…</p>
        ) : (
          <>
            <div className="statusRow">
              <span className={`statusBadge status-${job.status}`}>{STATUS_LABELS[job.status]}</span>
              {!isDone && <div
                className="progressBar"
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={progress}
              >
                <div className={`progressFill status-${job.status}`} style={{ width: `${progress}%` }} />
              </div>}
              {!isDone && <span className="progressText">{progress}%</span>}
              {canCancel && (
                <button type="button" className="secondaryButton" onClick={handleCancel} disabled={cancelling}>
                  {cancelling ? "Cancelling…" : "Cancel"}
                </button>
              )}
            </div>
            {cancelError && <p className="errorText">{cancelError}</p>}
            {job.status === "queued" && <p className="hint">Waiting for the worker to start the analysis.</p>}
            {job.status === "running" && <p className="hint">Analysing the video. Results appear when it finishes.</p>}
            {job.status === "failed" && (
              <div className="message errorMessage" role="alert">
                <strong>Processing failed</strong>
                <p>{job.error || "The backend did not report a reason."}</p>
              </div>
            )}
            {job.status === "cancelled" && (
              <p className="hint">The job was cancelled. No results are available.</p>
            )}
            {job.summary && (
              <p className="hint">
                {job.summary.frames} frames · {job.summary.fps.toFixed(2)} FPS · {job.summary.tracks_total} tracks
                ({job.summary.tracks_moving} moving)
              </p>
            )}
            <details className="reviewDetails">
              <summary>Analysis settings</summary>
              <div className="settingsRow">
              <span className="hint">
                Settings: {job.settings.classes.join(", ")} · features{" "}
                {job.settings.features?.enabled ? `on (${job.settings.features.target_classes.join(", ")})` : "off"} ·
                forecast{" "}
                {job.settings.anticipation?.enabled
                  ? `on (${job.settings.anticipation.model_id}, ${job.settings.anticipation.device}, ` +
                    `${job.settings.anticipation.horizons_s.join("/")} s)`
                  : "off"}{" "}
                · alerts{" "}
                {job.settings.alerts?.enabled
                  ? `on (${job.settings.alerts.actions.join(", ")}; ${job.settings.alerts.object_classes.join(", ")}; ` +
                    `${job.settings.alerts.save_clips ? "clips" : "no clips"})`
                  : "off"}
              </span>
              {onReuseSettings && (
                <button
                  type="button"
                  className="linkButton"
                  onClick={() => onReuseSettings(job.settings)}
                  title="Open the upload page with this job's settings filled in"
                >
                  Reuse these settings
                </button>
              )}
              </div>
            </details>
          </>
        )}
      </section>

      {isDone && tracksError && (
        <div className="message errorMessage" role="alert">
          <strong>Cannot load results</strong>
          <p>{describeError(tracksError)}</p>
          <button type="button" className="secondaryButton" onClick={retryTracks}>
            Retry
          </button>
        </div>
      )}

      {isDone && !tracks && !tracksError && <p className="emptyText">Loading results…</p>}

      {isDone && tracks && (
        <div className="resultsLayout">
          <section className="resultsCard">
            <h2>Video</h2>
            {videoError ? (
              <div className="message errorMessage" role="alert">
                <strong>Video cannot be played</strong>
                <p>The browser could not load or decode the uploaded video.</p>
              </div>
            ) : (
              <TrackOverlayPlayer
                ref={playerRef}
                videoUrl={jobVideoUrl(jobId)}
                data={tracks}
                visibleTrackIds={visibleTrackIds}
                selectedTrackId={selectedTrackId}
                showOverlay={showOverlay}
                onFrameChange={onFrameChange}
                forecastHighlights={forecastHighlights}
                startFrame={startTimeS !== null ? frameAtTime(startTimeS, tracks.fps, tracks.frames) : null}
                onVideoError={() => setVideoError(true)}
                clickableClasses={BOX_CLICK_CLASSES}
                onBoxClick={selectItemBox}
                emphasizedTracks={eventHighlight ?? undefined}
              />
            )}

            {absenceNote && (
              <p className="trackAbsence" role="status">
                {absenceNote}
              </p>
            )}

            {!(tracks.fps > 0) && (
              <p className="errorText">The API reported no FPS; frames cannot be matched to the video.</p>
            )}

            <label className="overlayToggle" title="Draw the tracker boxes and IDs over the video">
              <input
                type="checkbox"
                checked={showOverlay}
                onChange={(event) => setShowOverlay(event.target.checked)}
              />
              Show object boxes
            </label>
          </section>

          <div className="reviewSide">
            <ObjectEventsPanel
              jobId={jobId}
              tracks={tracks}
              currentTime={currentTime}
              objectId={searchObjectId}
              onObjectChange={chooseSearchObject}
              onSeek={seekToTime}
              onHighlight={setEventHighlight}
              personHintId={personHintId}
              itemsInFrame={tracks.tracks.filter(
                (track) => (OBJECT_CLASSES as readonly string[]).includes(track.class) && isInCurrentFrame(track)
              )}
              onDismissPersonHint={() => setPersonHintId(null)}
            />
          <details className="resultsCard reviewDetails">
            <summary>Detected objects · {tracks.tracks.length}</summary>

            {isEmpty ? (
              <div className="emptyResult">
                <p>No objects were detected in this video.</p>
                {processor === "stub" && (
                  <p className="hint">
                    The backend runs <code>MOVDET_PROCESSOR=stub</code>, which intentionally returns empty
                    tracks. Use <code>pipeline</code> for real analysis.
                  </p>
                )}
              </div>
            ) : (
              <>
                <label className="overlayToggle" title="Hide tracks that stayed in place">
                  <input
                    type="checkbox"
                    checked={movingOnly}
                    onChange={(event) => setMovingOnly(event.target.checked)}
                  />
                  Moving objects only
                </label>

                <ul className="trackList">
                  {visibleTracks.map((track) => {
                    const tag = movingLabel(track.moving);
                    return (
                      <li key={track.id}>
                        <button
                          type="button"
                          className={track.id === selectedTrackId ? "trackItem selected" : "trackItem"}
                          onClick={() => selectTrack(track)}
                          title="Select this track and jump to its first frame"
                        >
                          <div>
                            <strong>
                              {trackName(track)}
                              {isInCurrentFrame(track) && <span className="inFrame"> · in frame</span>}
                            </strong>
                            <p>
                              {formatSeconds(track.first_frame, tracks.fps)} – {formatSeconds(track.last_frame, tracks.fps)}
                            </p>
                          </div>
                          <span className={tag.className}>{tag.text}</span>
                        </button>
                      </li>
                    );
                  })}
                </ul>
                {visibleTracks.length === 0 && <p className="emptyText">No moving objects in this result.</p>}
              </>
            )}
          </details>
          </div>
        </div>
      )}

      {isDone && anticipationOn && forecasts && (
        <section className="resultsCard forecastNow">
          <h2>Forecasts at {currentTime.toFixed(2)} s</h2>
          <p className="hint">
            Only forecasts observed up to this moment. Boxes are highlighted on the frame where a forecast was issued;
            a card ends when its horizon passes and never means the action happened.
          </p>
          {activeGroups.length === 0 && <p className="emptyText">No active forecasts at this moment.</p>}
          <div className="alertGrid">
            {activeGroups.map((group) => (
              <ForecastGroupCard key={group.id} group={group} onSeek={seekToTime} />
            ))}
          </div>
          <h3 className="subheading">Latest sampled candidates</h3>
          <CandidatesPanel
            frameState={sampledFrame?.state ?? null}
            frameId={sampledFrame?.frame_id ?? null}
            observationTime={sampledFrame?.timestamp_s ?? null}
            forecasts={sampledFrame?.forecasts ?? []}
            actions={actionSet}
          />
        </section>
      )}

      {isDone && anticipationOn && (
        <section className="resultsCard forecastNow">
          <h2>Saved alerts (history)</h2>
          <p className="hint">
            Alerts saved by the backend for this job (DIP-60). Time and score come from each alert's first forecast;
            peak score and count are context only.
          </p>
          <SavedAlertsPanel filters={savedAlertFilters} enabled={alertsOn} onSeek={seekToTime} />
        </section>
      )}

      {isDone && anticipationOn && (
        <ForecastSummaryPanel
          output={forecasts}
          error={forecastError}
          actions={displayActions}
          onToggleAction={toggleDisplayAction}
          onSeekTime={seekToTime}
        />
      )}
    </div>
  );
}

const BOX_CLICK_CLASSES: readonly string[] = [...OBJECT_CLASSES, "person"];

/** Latest sampled forecast frame at or before a video frame (frames are in order). */
function latestFrameAtOrBefore(frames: readonly ForecastFrame[], frameId: number): ForecastFrame | null {
  let low = 0;
  let high = frames.length - 1;
  let found: ForecastFrame | null = null;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (frames[mid].frame_id <= frameId) {
      found = frames[mid];
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }
  return found;
}
