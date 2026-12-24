// DIP-74: searchable object-event timeline in the results viewer.
// Uses the DIP-68 search (GET /api/jobs/{id}/object-events). Forecasts are drawn
// as prediction windows and never as observed events; scores are never percentages.

import { useEffect, useMemo, useRef, useState } from "react";
import {
  OBJECT_CLASSES,
  OBJECT_EVENT_KINDS,
  OBJECT_EVENT_SOURCES,
  REVIEW_STATE_LABELS,
  describeObjectEventError,
  formatModelScore,
  participantHighlights,
  participantsText,
  searchObjectEvents,
  type ObjectClass,
  type ObjectEvent,
  type ObjectEventKind,
  type ObjectEventSearch,
  type ObjectEventSource,
} from "../../api/aa/objectEvents";
import type { TracksResponse } from "../../api/jobs";
import { openAlert } from "../../navigation";
import {
  LANE_LABELS,
  LANE_ORDER,
  eventSentence,
  formatSeconds,
  personSelectionHint,
  searchState,
  timelineLanes,
  type SearchRequest,
  type SearchResult,
} from "./objectEventTimeline";
import "./AnnotationScreen.css";
import "./ObjectEvents.css";

interface ObjectEventsPanelProps {
  jobId: string;
  tracks: TracksResponse;
  currentTime: number;
  /** Item chosen by clicking its box or its track; null = search by class only. */
  objectId: number | null;
  onObjectChange: (objectId: number | null) => void;
  onSeek: (seconds: number) => void;
  /** Tracker IDs to emphasize on the video with their role; null clears. */
  onHighlight: (tracks: Map<number, string> | null) => void;
  /** DIP-62: a person that was clicked instead of an item, with the items visible now. */
  personHintId?: number | null;
  itemsInFrame?: readonly { id: number; class: string }[];
  onDismissPersonHint?: () => void;
}

const KIND_LABELS: Record<ObjectEventKind, string> = { touch: "touch", pickup: "pickup", handover: "handover" };
const SOURCE_LABELS: Record<ObjectEventSource, string> = {
  annotation: "annotations",
  alert: "forecasts (alerts)",
  contact: "detected touches",
};

function parseTime(value: string): number | null {
  if (value.trim() === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : NaN;
}

function eventTitle(event: ObjectEvent): string {
  if (event.source === "alert") return `${event.kind} forecast`;
  if (event.source === "contact") return "touch (detected)";
  return `${event.kind} (annotation)`;
}


function EventDetail({ event, onSeek }: { event: ObjectEvent; onSeek: (seconds: number) => void }) {
  const score = formatModelScore(event);
  return (
    <div className={`eventDetail source-${event.source}`}>
      <div className="eventDetailHeading">
        <strong>{eventTitle(event)}</strong>
        <span className={event.source === "annotation" && event.review_state === "confirmed" ? "issueBadge ok" : "issueBadge warning"}>
          {REVIEW_STATE_LABELS[event.review_state] ?? event.review_state}
        </span>
      </div>
      <p>
        {event.object.object_class} #{event.object.object_id} · {participantsText(event)}
      </p>
      {event.source === "alert" && event.predicted_window ? (
        <p>
          Forecast issued at <strong>{formatSeconds(event.predicted_window.from_s)}</strong>, predicting the action before{" "}
          {formatSeconds(event.predicted_window.to_s)} (horizon {event.predicted_window.horizon_s} s). It is a prediction,
          not an observed contact. {score} · {event.model_version ?? "unknown model"}
        </p>
      ) : (
        <p>
          {event.kind === "handover" ? "Receiver's first contact" : "First contact"}: <strong>{formatSeconds(event.contact_s)}</strong>
          {event.kind === "handover" && <> · giver's first contact {formatSeconds(event.start_s)}</>}
          {event.kind !== "handover" && event.start_s !== event.contact_s && <> · start {formatSeconds(event.start_s)}</>}
          {" "}· {event.source === "contact" ? "last contact sample" : "completion"} {formatSeconds(event.end_s)}
          {event.start_frame_id !== null && (
            <> · frames {event.start_frame_id}–{event.end_frame_id ?? event.start_frame_id}</>
          )}
        </p>
      )}
      <div className="rowActions">
        <button type="button" className="secondaryButton" onClick={() => onSeek(event.time_s)}>
          Show at {formatSeconds(event.time_s)}
        </button>
        {event.alert_id && (
          <button type="button" className="secondaryButton" onClick={() => event.alert_id && openAlert(event.alert_id)} title="Open the saved alert with its clip and review">
            Open alert
          </button>
        )}
        {event.clip?.url ? (
          <a className="linkButton" href={event.clip.url} target="_blank" rel="noreferrer" title="Open the evidence clip in a new tab">
            Open clip
          </a>
        ) : (
          event.clip && <span className="hint">Clip {event.clip.state}</span>
        )}
        <a className="linkButton" href={event.viewer_url} title="Copyable link that opens this job at the event time">
          Link to this moment
        </a>
      </div>
    </div>
  );
}

export default function ObjectEventsPanel({
  jobId,
  tracks,
  currentTime,
  objectId,
  onObjectChange,
  onSeek,
  onHighlight,
  personHintId = null,
  itemsInFrame = [],
  onDismissPersonHint,
}: ObjectEventsPanelProps) {
  const objectTracks = useMemo(
    () => tracks.tracks.filter((track) => (OBJECT_CLASSES as readonly string[]).includes(track.class)),
    [tracks]
  );
  const selectedTrack = objectTracks.find((track) => track.id === objectId) ?? null;
  const [objectClass, setObjectClass] = useState<ObjectClass | "">("backpack");
  const [startText, setStartText] = useState("");
  const [endText, setEndText] = useState("");
  const [kinds, setKinds] = useState<ObjectEventKind[]>([...OBJECT_EVENT_KINDS]);
  const [sources, setSources] = useState<ObjectEventSource[]>([...OBJECT_EVENT_SOURCES]);
  const [includeUnreviewed, setIncludeUnreviewed] = useState(false);
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null);
  const [request, setRequest] = useState<SearchRequest | null>(null);
  const [result, setResult] = useState<SearchResult | null>(null);
  const state = searchState(request, result);
  const personHintRef = useRef<HTMLDivElement>(null);

  // The panel is below the video: bring the person hint into view when it appears.
  useEffect(() => {
    if (personHintId !== null) personHintRef.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, [personHintId]);

  const durationS = tracks.fps > 0 ? tracks.frames / tracks.fps : 0;
  const start = parseTime(startText);
  const end = parseTime(endText);
  const intervalError =
    Number.isNaN(start) || Number.isNaN(end)
      ? "Times must be numbers of seconds."
      : (start ?? 0) < 0 || (end ?? 0) < 0
        ? "Times cannot be negative."
        : start !== null && end !== null && start > end
          ? "Start must not be after end."
          : "";
  const effectiveClass: ObjectClass | null = selectedTrack ? (selectedTrack.class as ObjectClass) : objectClass || null;
  const formError =
    !effectiveClass && objectId === null
      ? "Choose an item (click its box) or a class."
      : kinds.length === 0
        ? "Choose at least one kind."
        : sources.length === 0
          ? "Choose at least one source."
          : intervalError;

  function startSearch(search: ObjectEventSearch) {
    setSelectedEventId(null);
    setRequest((current) => ({ id: (current?.id ?? 0) + 1, search }));
  }

  function currentSearch(nextObjectId = objectId): ObjectEventSearch {
    const track = objectTracks.find((t) => t.id === nextObjectId) ?? null;
    return {
      object_id: track ? track.id : null,
      object_class: track ? (track.class as ObjectClass) : objectClass || null,
      start_s: start,
      end_s: end,
      kinds,
      sources,
      include_unreviewed: includeUnreviewed,
    };
  }

  // Run the requested search; a newer request cancels the older one.
  useEffect(() => {
    if (!request) return;
    const abort = new AbortController();
    searchObjectEvents(jobId, request.search, abort.signal).then(
      (response) => setResult({ id: request.id, response }),
      (error: unknown) => {
        if (!abort.signal.aborted) setResult({ id: request.id, error: describeObjectEventError(error) });
      }
    );
    return () => abort.abort();
  }, [jobId, request]);

  // Choosing a new item (its box, track or the selector) searches for it at once;
  // other form changes wait for "Search". Adjusted during render, not in an effect.
  const [previousObject, setPreviousObject] = useState(objectId);
  if (objectId !== previousObject) {
    setPreviousObject(objectId);
    if (objectId !== null && objectTracks.some((track) => track.id === objectId) && !intervalError) {
      startSearch(currentSearch(objectId));
    }
  }

  function runSearch() {
    if (formError) return;
    onHighlight(null);
    startSearch(currentSearch());
  }

  function retry() {
    if (request) startSearch(request.search);
  }

  function chooseEvent(event: ObjectEvent) {
    setSelectedEventId(event.event_id);
    onSeek(event.time_s);
    onHighlight(participantHighlights(event));
  }

  const toggle = <T,>(list: T[], value: T) => (list.includes(value) ? list.filter((v) => v !== value) : [...list, value]);
  const response = state.kind === "done" ? state.response : null;
  const lanes = useMemo(() => (response ? timelineLanes(response.events, durationS) : null), [response, durationS]);
  const selectedEvent = response?.events.find((event) => event.event_id === selectedEventId) ?? null;
  const cursorPct = durationS > 0 ? Math.min(100, (currentTime / durationS) * 100) : 0;
  const query = response?.query;
  const rangeLeft = query?.start_s != null && durationS > 0 ? (query.start_s / durationS) * 100 : 0;
  const rangeRight = query?.end_s != null && durationS > 0 ? (query.end_s / durationS) * 100 : 100;

  return (
    <section className="resultsCard objectEvents">
      <h2>Object events</h2>
      <p className="hint">
        Click a laptop, backpack or suitcase box on the video (or its track) to see who touched, lifted or received it
        and when. Forecasts are model predictions and are drawn separately from observed events.
      </p>

      {personHintId !== null && (
        <div className="personHint" role="status" ref={personHintRef}>
          <p>{personSelectionHint(personHintId, itemsInFrame)}</p>
          <div className="rowActions">
            {itemsInFrame.map((item) => (
              <button
                key={item.id}
                type="button"
                className="secondaryButton"
                onClick={() => onObjectChange(item.id)}
                title={`Search events of ${item.class} #${item.id}`}
              >
                {item.class} #{item.id}
              </button>
            ))}
            <button type="button" className="linkButton" onClick={onDismissPersonHint}>
              Close
            </button>
          </div>
        </div>
      )}

      <div className="objectEventForm">
        <label>
          Item
          <select
            value={objectId === null ? "" : String(objectId)}
            onChange={(event) => onObjectChange(event.target.value === "" ? null : Number(event.target.value))}
          >
            <option value="">Any item of the class</option>
            {objectId !== null && !selectedTrack && <option value={String(objectId)}>#{objectId} (not an item track)</option>}
            {objectTracks.map((track) => (
              <option key={track.id} value={String(track.id)}>
                #{track.id} {track.class}
              </option>
            ))}
          </select>
        </label>
        <label>
          Class
          <select
            value={selectedTrack ? selectedTrack.class : objectClass}
            disabled={selectedTrack !== null}
            onChange={(event) => setObjectClass(event.target.value as ObjectClass | "")}
          >
            <option value="">—</option>
            {OBJECT_CLASSES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
        <label>
          From (s)
          <span className="inlineField">
            <input value={startText} onChange={(event) => setStartText(event.target.value)} placeholder="start" inputMode="decimal" />
            <button type="button" className="linkButton" onClick={() => setStartText(currentTime.toFixed(2))} title="Use the current video time as the start">
              now
            </button>
          </span>
        </label>
        <label>
          To (s)
          <span className="inlineField">
            <input value={endText} onChange={(event) => setEndText(event.target.value)} placeholder="end" inputMode="decimal" />
            <button type="button" className="linkButton" onClick={() => setEndText(currentTime.toFixed(2))} title="Use the current video time as the end">
              now
            </button>
          </span>
        </label>
      </div>
      <div className="objectEventFilters">
        <fieldset>
          <legend>Kinds</legend>
          {OBJECT_EVENT_KINDS.map((kind) => (
            <label key={kind} className="checkLabel">
              <input type="checkbox" checked={kinds.includes(kind)} onChange={() => setKinds(toggle(kinds, kind))} />
              {KIND_LABELS[kind]}
            </label>
          ))}
        </fieldset>
        <fieldset>
          <legend>Sources</legend>
          {OBJECT_EVENT_SOURCES.map((source) => (
            <label key={source} className="checkLabel">
              <input type="checkbox" checked={sources.includes(source)} onChange={() => setSources(toggle(sources, source))} />
              {SOURCE_LABELS[source]}
            </label>
          ))}
        </fieldset>
        <label className="checkLabel">
          <input type="checkbox" checked={includeUnreviewed} onChange={(event) => setIncludeUnreviewed(event.target.checked)} />
          <span title="Also show annotations not yet marked as confirmed">Include unconfirmed annotations</span>
        </label>
        <button type="button" className="primaryButton compact" disabled={Boolean(formError) || state.kind === "loading"} onClick={runSearch} title="Find events for the chosen item, interval, kinds and sources">
          Search
        </button>
      </div>
      {formError && <p className="hint errorText">{formError}</p>}

      {state.kind === "idle" && <p className="emptyText">No search yet.</p>}
      {state.kind === "loading" && (
        <p className="emptyText" role="status">
          Searching object events…
        </p>
      )}
      {state.kind === "error" && (
        <div className="message errorMessage" role="alert">
          <strong>Search failed</strong>
          <p>{state.text}</p>
          <button type="button" className="secondaryButton" onClick={retry} disabled={!request}>
            Retry
          </button>
        </div>
      )}

      {response && lanes && (
        <>
          <p className="hint">
            {response.events.length} event(s) for{" "}
            {response.query.object_id !== null ? `#${response.query.object_id} ` : "any "}
            {response.query.object_class ?? "item"} in {formatSeconds(response.query.start_s ?? 0)}–
            {response.query.end_s !== null ? formatSeconds(response.query.end_s) : "end"} (both edges included) · touch rule:
            wrist within {response.query.touch_max_distance} of the image diagonal for {response.query.touch_min_samples}{" "}
            samples
          </p>
          {response.events.length === 0 && (
            <p className="emptyText" role="status">
              No matching events. Change the item, interval, kinds or sources
              {!response.query.include_unreviewed && ", or include unconfirmed annotations"}.
            </p>
          )}

          <div className="eventTimeline" aria-label="Object-event timeline">
            {LANE_ORDER.map((source) => (
              <div key={source} className="eventLane">
                <div className="laneLabel">
                  <strong>{LANE_LABELS[source].title}</strong>
                  <span className="hint">
                    {response.sources_available[source] === false ? "not available for this job" : LANE_LABELS[source].hint}
                  </span>
                </div>
                <div className={response.sources_available[source] === false ? "laneTrack unavailable" : "laneTrack"}>
                  {response.sources_available[source] !== false && (
                    <div className="laneRange" style={{ left: `${rangeLeft}%`, width: `${Math.max(0, rangeRight - rangeLeft)}%` }} />
                  )}
                  {lanes[source].map((item) => (
                    <button
                      key={item.event.event_id}
                      type="button"
                      className={[
                        "laneEvent",
                        `kind-${item.event.kind}`,
                        item.prediction ? "prediction" : "",
                        item.unconfirmed ? "unconfirmed" : "",
                        item.event.event_id === selectedEventId ? "selected" : "",
                      ].join(" ")}
                      style={{ left: `${item.leftPct}%`, width: `${item.widthPct}%` }}
                      title={`${eventTitle(item.event)} · ${formatSeconds(item.event.time_s)}`}
                      onClick={() => chooseEvent(item.event)}
                    >
                      {item.contactPct !== null && (
                        <span
                          className="contactTick"
                          style={{ left: `${item.widthPct > 0 ? ((item.contactPct - item.leftPct) / item.widthPct) * 100 : 0}%` }}
                        />
                      )}
                    </button>
                  ))}
                  <div className="laneCursor" style={{ left: `${cursorPct}%` }} />
                </div>
              </div>
            ))}
            <div className="timelineScale">
              <span>0 s</span>
              <span>{formatSeconds(durationS)}</span>
            </div>
          </div>
          <p className="hint timelineLegend">
            <span className="legendSwatch observed" /> observed span with first-contact tick ·{" "}
            <span className="legendSwatch prediction" /> forecast window (prediction) ·{" "}
            <span className="legendSwatch unconfirmed" /> unconfirmed annotation
          </p>

          {response.notes.length > 0 && (
            <ul className="hint objectEventNotes">
              {response.notes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
          )}

          {selectedEvent && <EventDetail event={selectedEvent} onSeek={onSeek} />}

          {response.events.length > 0 && (
            <>
              {/* DIP-62 usability fix (D2, D4, D5): who and when first, with an explicit jump to the moment. */}
              <h3 className="subheading">Who interacted with the item, and when</h3>
              <ul className="objectEventList">
                {response.events.map((event) => (
                  <li key={event.event_id} className={event.event_id === selectedEventId ? "eventRow selected" : "eventRow"}>
                    <button
                      type="button"
                      className="eventRowMain"
                      onClick={() => chooseEvent(event)}
                      title="Show this event on the video and the timeline"
                    >
                      <span className="eventTime">{formatSeconds(event.time_s)}</span>
                      <span>
                        <strong>{eventSentence(event)}</strong>
                        <span className="hint">
                          {" "}
                          · {eventTitle(event)}
                          {event.source === "alert" && <> · {formatModelScore(event)}</>}
                        </span>
                      </span>
                      <span className={event.source === "annotation" && event.review_state === "confirmed" ? "issueBadge ok" : "issueBadge warning"}>
                        {REVIEW_STATE_LABELS[event.review_state] ?? event.review_state}
                      </span>
                    </button>
                    <button
                      type="button"
                      className="secondaryButton goToMoment"
                      onClick={() => chooseEvent(event)}
                      title={`Move the video to ${formatSeconds(event.time_s)} and highlight the people involved`}
                    >
                      ▶ Go to {formatSeconds(event.time_s)}
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </section>
  );
}
