// DIP-62: alert log (GET /api/alerts). Filters live in the URL query, so they
// survive reloads; pages follow next_cursor with unchanged filters. Each row
// shows the immutable first forecast; peak score and repeats are context.

import { useEffect, useMemo, useState } from "react";
import { describeAlertError, listAlerts, type AlertFilters, type AlertResource } from "../../api/aa/alerts";
import { describeScore } from "../../api/aa/forecasts";
import { listAnticipationModels } from "../../api/aa/models";
import { openAlert, openAlertLog } from "../../navigation";
import {
  ACTIONS,
  CLIP_STATES,
  OBJECT_CLASSES,
  REVIEW_STATUSES,
  SOURCE_KINDS,
  browserOffsetMinutes,
  checkFilters,
  filtersFromQuery,
  isoToLocalInput,
  localInputToIso,
  queryFromFilters,
  timezoneLabel,
} from "./alertFilters";
import { CLIP_TEXT, REVIEW_TEXT, actionText, emptyLogText, localAndUtc, participants, type EmptyLogContext } from "./alertFormat";
import ExportPanel from "./ExportPanel";
import "./alerts.css";

interface AlertLogProps {
  query: string;
}

const PAGE = 50;

interface Draft {
  source_kind: string;
  run_id: string;
  source_id: string;
  action: string;
  object_class: string;
  model_version: string;
  min_score: string;
  confirmation: string;
  clip_state: string;
  since: string;
  until: string;
}

function toDraft(filters: AlertFilters, offset: number): Draft {
  return {
    source_kind: filters.source_kind ?? "",
    run_id: filters.run_id ?? "",
    source_id: filters.source_id ?? "",
    action: filters.action ?? "",
    object_class: filters.object_class ?? "",
    model_version: filters.model_version ?? "",
    min_score: filters.min_score === undefined ? "" : String(filters.min_score),
    confirmation: filters.confirmation ?? "",
    clip_state: filters.clip_state ?? "",
    since: filters.since ? isoToLocalInput(filters.since, offset) : "",
    until: filters.until ? isoToLocalInput(filters.until, offset) : "",
  };
}

function fromDraft(draft: Draft, offset: number): AlertFilters {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(draft)) {
    if (!value) continue;
    if (key === "since" || key === "until") {
      const iso = localInputToIso(value, offset);
      if (iso) params.set(key, iso);
    } else {
      params.set(key, value);
    }
  }
  return filtersFromQuery(params.toString());
}

export default function AlertLog({ query }: AlertLogProps) {
  const filters = useMemo(() => filtersFromQuery(query), [query]);
  const canonical = queryFromFilters(filters);
  const [offset] = useState(() => browserOffsetMinutes());
  const [draft, setDraft] = useState<Draft>(() => toDraft(filters, offset));
  const [draftErrors, setDraftErrors] = useState<string[]>([]);
  const [alerts, setAlerts] = useState<AlertResource[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [loadingMore, setLoadingMore] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const filtered = canonical !== "";
  const [emptyContext, setEmptyContext] = useState<{ key: string; value: Omit<EmptyLogContext, "filtered"> } | null>(null);
  const isEmpty = !error && alerts?.length === 0;

  useEffect(() => {
    let active = true;
    listAlerts(filtersFromQuery(canonical), PAGE).then(
      (page) => {
        if (!active) return;
        setAlerts(page.alerts);
        setCursor(page.next_cursor);
        setError("");
      },
      (err: unknown) => {
        if (!active) return;
        setAlerts(null);
        setError(describeAlertError(err));
      }
    );
    return () => {
      active = false;
    };
  }, [canonical, attempt]);

  // D7: when the list is empty, find out why (model installed? log empty or only filtered?).
  useEffect(() => {
    if (!isEmpty) return;
    let active = true;
    const models = listAnticipationModels().then(
      (data) => data.state,
      () => null
    );
    const anyAlert = filtered
      ? listAlerts({}, 1).then(
          (page) => page.alerts.length > 0,
          () => null
        )
      : Promise.resolve(false);
    void Promise.all([models, anyAlert]).then(([modelState, logHasAlerts]) => {
      if (active) setEmptyContext({ key: canonical, value: { modelState, logHasAlerts } });
    });
    return () => {
      active = false;
    };
  }, [isEmpty, filtered, canonical]);

  function apply(event: React.FormEvent) {
    event.preventDefault();
    const next = fromDraft(draft, offset);
    const errors = checkFilters(next);
    setDraftErrors(errors);
    if (errors.length) return;
    setAlerts(null);
    setError("");
    openAlertLog(queryFromFilters(next));
  }

  function clear() {
    setDraft(toDraft({}, offset));
    setDraftErrors([]);
    setAlerts(null);
    openAlertLog("");
  }

  function retry() {
    setError("");
    setAttempt((n) => n + 1);
  }

  async function loadMore() {
    if (!cursor) return;
    setLoadingMore(true);
    try {
      // Same filters as the first page; the cursor freezes the insertion boundary.
      const page = await listAlerts(filters, PAGE, cursor);
      setAlerts((current) => [...(current ?? []), ...page.alerts]);
      setCursor(page.next_cursor);
    } catch (err) {
      setError(describeAlertError(err));
    } finally {
      setLoadingMore(false);
    }
  }

  const set = (key: keyof Draft) => (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setDraft((current) => ({ ...current, [key]: event.target.value }));

  const select = (key: keyof Draft, label: string, options: readonly string[]) => (
    <label>
      {label}
      <select value={draft[key]} onChange={set(key)}>
        <option value="">Any</option>
        {options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <div className="alertsPage">
      <div className="resultsHeading">
        <div>
          <h1>Alert Log</h1>
          <p>
            Saved forecast alerts (DIP-60 history). Times and scores are those of each alert&apos;s first forecast; a score
            is a softmax output, not a probability.
          </p>
        </div>
      </div>

      <form className="resultsCard alertFilters" onSubmit={apply}>
        <div className="filterGrid">
          {select("source_kind", "Source kind", SOURCE_KINDS)}
          <label>
            Run (job / camera session)
            <input value={draft.run_id} onChange={set("run_id")} placeholder="job or camera ID" />
          </label>
          <label>
            Source ID
            <input value={draft.source_id} onChange={set("source_id")} placeholder="e.g. cam/connection-1" />
          </label>
          {select("action", "Action", ACTIONS)}
          {select("object_class", "Object", OBJECT_CLASSES)}
          <label>
            Model version
            <input value={draft.model_version} onChange={set("model_version")} />
          </label>
          <label>
            Min first score (0–1)
            <input type="number" min={0} max={1} step={0.05} value={draft.min_score} onChange={set("min_score")} />
          </label>
          {select("confirmation", "Review", REVIEW_STATUSES)}
          {select("clip_state", "Clip", CLIP_STATES)}
          <label>
            Issued since
            <input type="datetime-local" value={draft.since} onChange={set("since")} />
          </label>
          <label>
            Issued until
            <input type="datetime-local" value={draft.until} onChange={set("until")} />
          </label>
        </div>
        <p className="hint">
          Since/until filter the first UTC issue time; they are entered in your timezone ({timezoneLabel(offset)}) and sent
          with that offset.
        </p>
        {draftErrors.map((message) => (
          <p key={message} className="errorText">
            {message}
          </p>
        ))}
        <div className="rowActions">
          <button type="submit" className="primaryButton compact">
            Apply filters
          </button>
          <button type="button" className="secondaryButton" onClick={clear}>
            Clear
          </button>
        </div>
      </form>

      <section className="resultsCard">
        <ExportPanel filters={filters} disabled={Boolean(error) || alerts === null} />
      </section>

      <section className="resultsCard">
        {error && (
          <div className="message errorMessage" role="alert">
            <strong>Cannot load the alert log</strong>
            <p>{error}</p>
            <button type="button" className="secondaryButton" onClick={retry}>
              Retry
            </button>
          </div>
        )}
        {!error && alerts === null && <p className="emptyText">Loading alerts…</p>}
        {isEmpty &&
          (emptyContext?.key === canonical ? (
            <EmptyLog text={emptyLogText({ filtered, ...emptyContext.value })} />
          ) : (
            <p className="emptyText">No alerts found. Checking why…</p>
          ))}
        {alerts && alerts.length > 0 && (
          <table className="alertTable">
            <thead>
              <tr>
                <th>First issued</th>
                <th>Expected</th>
                <th>Object · people</th>
                <th>Score (threshold)</th>
                <th>Source</th>
                <th>Review · clip</th>
              </tr>
            </thead>
            <tbody>
              {alerts.map((alert) => {
                const f = alert.forecast;
                return (
                  <tr key={alert.id} onClick={() => openAlert(alert.id, canonical)} className="clickable">
                    <td>
                      {localAndUtc(f.issued_at)}
                      <div className="hint">
                        frame {f.frame_id} · {f.observation_time_s.toFixed(2)} s
                      </div>
                    </td>
                    <td>
                      <strong>{actionText(f)}</strong>
                    </td>
                    <td>
                      #{f.object_id} {f.object_class} · {participants(f)}
                    </td>
                    <td>
                      {describeScore(f)}
                      <div className="hint">
                        peak {alert.peak_score.toFixed(2)} · ×{alert.forecast_count} (context)
                      </div>
                    </td>
                    <td>
                      {alert.source_kind} · <code>{alert.run_id}</code>
                      <div className="hint">{f.model_version}</div>
                    </td>
                    <td>
                      {REVIEW_TEXT[alert.confirmation.status]}
                      <div className="hint">{CLIP_TEXT[alert.clip.state]}</div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {cursor && !error && (
          <button type="button" className="secondaryButton" onClick={() => void loadMore()} disabled={loadingMore}>
            {loadingMore ? "Loading…" : "Load more"}
          </button>
        )}
      </section>
    </div>
  );
}

function EmptyLog({ text }: { text: ReturnType<typeof emptyLogText> }) {
  return (
    <div className="emptyLog" role="status">
      <strong>{text.title}</strong>
      {text.lines.map((line) => (
        <p key={line}>{line}</p>
      ))}
    </div>
  );
}
