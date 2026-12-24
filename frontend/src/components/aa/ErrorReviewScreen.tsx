// DIP-77: review missed events and false alerts of a model at one operating point.
// The reviewed error list (review-errors.json / validation-errors.json, format
// motionscope-model-errors-v1) is imported from a file; there is no backend for it.
// Each case shows its kind, action, source, time, track IDs, review status and the
// observed cause recorded by the reviewer ("Cause unknown" when null). Local
// edits of status and cause are exported as a new file of the same format.

import { useEffect, useMemo, useState } from "react";
import { sha256Hex } from "../../api/aa/labelComparison";
import {
  NO_FILTERS,
  applyEdits,
  causeFromInput,
  countKinds,
  describeCause,
  editKey,
  exportFileNameFor,
  filterCases,
  filterOptions,
  horizonKeys,
  parseModelErrors,
  serializeModelErrors,
  type CaseEdit,
  type ErrorCase,
  type ErrorFilters,
  type ErrorKind,
  type ModelErrorsReport,
} from "../../api/aa/modelErrors";
import ErrorClipPlayer from "./ErrorClipPlayer";
import "./ErrorReview.css";

type Loaded = { name: string; sha256: string; report: ModelErrorsReport };

const KIND_LABEL: Record<ErrorKind, string> = { missed_event: "Missed event", false_alert: "False alert" };
const KIND_HINT: Record<ErrorKind, string> = {
  missed_event: "A labelled event that the model did not warn about in time.",
  false_alert: "A warning for which no matching labelled event exists.",
};
const STATUS_SUGGESTIONS = ["needs_review", "reviewed"];

function KindBadge({ kind }: { kind: ErrorKind }) {
  return (
    <span className={`errorKind ${kind}`} title={KIND_HINT[kind]}>
      <span aria-hidden="true">{kind === "missed_event" ? "○" : "▲"}</span> {KIND_LABEL[kind]}
    </span>
  );
}

const tracks = (ids: number[]) => (ids.length ? ids.join(", ") : "—");

function download(text: string, fileName: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  link.click();
  URL.revokeObjectURL(url);
}

export default function ErrorReviewScreen() {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [importErrors, setImportErrors] = useState<{ name: string; errors: string[] } | null>(null);
  const [horizon, setHorizon] = useState("");
  const [filters, setFilters] = useState<ErrorFilters>(NO_FILTERS);
  const [selected, setSelected] = useState<number | null>(null);
  const [edits, setEdits] = useState<Record<string, CaseEdit>>({});

  const editCount = Object.keys(edits).length;
  useEffect(() => {
    if (editCount === 0) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [editCount]);

  async function importFile(file?: File) {
    if (!file) return;
    if (editCount > 0 && !window.confirm("Discard the unsaved review edits of the current file?")) return;
    const text = await file.text();
    const result = parseModelErrors(text);
    if (!result.ok) {
      setImportErrors({ name: file.name, errors: result.errors });
      return;
    }
    setImportErrors(null);
    setLoaded({ name: file.name, sha256: await sha256Hex(text), report: result.report });
    setHorizon(horizonKeys(result.report)[0] ?? "");
    setFilters(NO_FILTERS);
    setSelected(null);
    setEdits({});
  }

  const report = useMemo(() => (loaded ? applyEdits(loaded.report, edits) : null), [loaded, edits]);
  const options = useMemo(() => (loaded ? filterOptions(loaded.report) : { actions: [], sources: [] }), [loaded]);
  const keys = report ? horizonKeys(report) : [];
  const cases = report?.horizons[horizon] ?? [];
  const visible = filterCases(cases, filters);
  const current: ErrorCase | null = selected !== null ? (cases[selected] ?? null) : null;

  function setFilter(next: Partial<ErrorFilters>) {
    setFilters((f) => ({ ...f, ...next }));
    setSelected(null);
  }

  function edit(index: number, next: Partial<CaseEdit>) {
    const original = loaded?.report.horizons[horizon]?.[index];
    if (!original) return;
    const key = editKey(horizon, index);
    setEdits((all) => {
      const base = all[key] ?? { review_status: original.review_status, observed_cause: original.observed_cause };
      const merged = { ...base, ...next };
      const rest = { ...all };
      delete rest[key];
      const unchanged = merged.review_status === original.review_status && merged.observed_cause === original.observed_cause;
      return unchanged ? rest : { ...rest, [key]: merged };
    });
  }

  return (
    <>
      <h1>Missed events and false alerts</h1>
      <p className="subtitle">
        Import the reviewed error list (<code>review-errors.json</code> or <code>validation-errors.json</code>) to check
        each error against its clip. The file stays in this browser; nothing is uploaded.
      </p>

      <section className="card errorImport">
        <label
          className="uploadArea compactUpload"
          htmlFor="errorFile"
          onDragOver={(event) => event.preventDefault()}
          onDrop={(event) => {
            event.preventDefault();
            void importFile(event.dataTransfer.files[0]);
          }}
        >
          <strong>{loaded ? `Loaded: ${loaded.name}` : "Choose an error file or drag it here"}</strong>
          <span>JSON, format motionscope-model-errors-v1</span>
        </label>
        <input
          id="errorFile"
          className="hiddenInput"
          type="file"
          accept=".json,application/json"
          onChange={(event) => {
            void importFile(event.target.files?.[0]);
            event.target.value = "";
          }}
        />

        {importErrors && (
          <div className="message errorMessage" role="alert">
            <strong>{importErrors.name} cannot be used</strong>
            <ul className="errorList">
              {importErrors.errors.slice(0, 12).map((text) => (
                <li key={text}>{text}</li>
              ))}
            </ul>
            {importErrors.errors.length > 12 && <p>…and {importErrors.errors.length - 12} more problem(s).</p>}
            {loaded && <p>The previously loaded file {loaded.name} is still shown.</p>}
          </div>
        )}

        {loaded && report && (
          <div className="errorMeta">
            <dl>
              <dt>Run</dt>
              <dd>{report.run_id ?? "—"}</dd>
              <dt>Purpose</dt>
              <dd>{report.purpose ?? "—"}</dd>
              <dt>Split</dt>
              <dd>{report.split ?? "—"}</dd>
              <dt>Operating point</dt>
              <dd>{report.operating_point ?? "—"}</dd>
              <dt>SHA-256</dt>
              <dd>
                <code>{loaded.sha256.slice(0, 16)}…</code>
              </dd>
            </dl>
            <div className="errorExport">
              <button
                type="button"
                className="primaryButton"
                onClick={() => download(serializeModelErrors(report), exportFileNameFor(loaded.name))}
                title="Save the list with your review status and causes in the same format"
              >
                Export reviewed JSON
              </button>
              <span className="hint">
                {editCount === 0 ? "No local edits." : `${editCount} case(s) edited locally — export to keep them.`}
              </span>
            </div>
          </div>
        )}
      </section>

      {report && keys.length === 0 && <p className="emptyState">No errors at this operating point.</p>}

      {report && keys.length > 0 && (
        <section className="card">
          <div className="sourceTabs" role="tablist" aria-label="Horizon">
            {keys.map((key) => {
              const count = countKinds(report.horizons[key]);
              return (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={key === horizon}
                  className={key === horizon ? "sourceTab active" : "sourceTab"}
                  onClick={() => {
                    setHorizon(key);
                    setSelected(null);
                  }}
                >
                  Horizon {key} s · {count.missed_event} missed · {count.false_alert} false
                </button>
              );
            })}
          </div>

          <div className="errorFilters">
            <label>
              Type
              <select value={filters.kind} onChange={(event) => setFilter({ kind: event.target.value as ErrorKind | "" })}>
                <option value="">All</option>
                <option value="missed_event">Missed events</option>
                <option value="false_alert">False alerts</option>
              </select>
            </label>
            <label>
              Action
              <select value={filters.action} onChange={(event) => setFilter({ action: event.target.value })}>
                <option value="">All</option>
                {options.actions.map((value) => (
                  <option key={value}>{value}</option>
                ))}
              </select>
            </label>
            <label>
              Source
              <select value={filters.source} onChange={(event) => setFilter({ source: event.target.value })}>
                <option value="">All</option>
                {options.sources.map((value) => (
                  <option key={value}>{value}</option>
                ))}
              </select>
            </label>
            <span className="hint">
              {visible.length} of {cases.length} case(s)
            </span>
          </div>

          {cases.length === 0 ? (
            <p className="emptyState">No errors at this operating point.</p>
          ) : visible.length === 0 ? (
            <p className="emptyState">No cases match the filters.</p>
          ) : (
            <div className="errorLayout">
              <table className="errorTable">
                <thead>
                  <tr>
                    <th>Type</th>
                    <th>Action</th>
                    <th>Source</th>
                    <th>Time</th>
                    <th>Object / people</th>
                    <th>Status</th>
                    <th>Observed cause</th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map(({ index, item }) => (
                    <tr
                      key={index}
                      className={`${item.kind}${index === selected ? " selected" : ""}`}
                      onClick={() => setSelected(index)}
                    >
                      <td>
                        <button type="button" className="linkButton" onClick={() => setSelected(index)}>
                          <KindBadge kind={item.kind} />
                        </button>
                      </td>
                      <td>{item.action}</td>
                      <td>{item.source_video_id}</td>
                      <td>{item.time_s.toFixed(2)} s</td>
                      <td>
                        #{item.object_track_id} / {tracks(item.person_track_ids)}
                      </td>
                      <td>
                        {item.review_status}
                        {edits[editKey(horizon, index)] && <span className="editedMark"> · edited</span>}
                      </td>
                      <td className={item.observed_cause === null ? "unknownCause" : ""}>{describeCause(item.observed_cause)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              <aside className="errorDetail">
                {current && selected !== null ? (
                  <CaseDetail
                    key={`${horizon}#${selected}`}
                    item={current}
                    onEdit={(next) => edit(selected, next)}
                  />
                ) : (
                  <p className="emptyText">Select a case to open its clip.</p>
                )}
              </aside>
            </div>
          )}
        </section>
      )}
    </>
  );
}

function CaseDetail({ item, onEdit }: { item: ErrorCase; onEdit: (next: Partial<CaseEdit>) => void }) {
  const [cause, setCause] = useState(item.observed_cause ?? "");
  const [status, setStatus] = useState(item.review_status);
  return (
    <div>
      <h2>
        <KindBadge kind={item.kind} /> {item.action} at {item.time_s.toFixed(2)} s
      </h2>
      <p className="hint">
        Source {item.source_video_id} · object track #{item.object_track_id} · person track(s){" "}
        {tracks(item.person_track_ids)}
      </p>

      <ErrorClipPlayer item={item} />

      {item.viewer_url ? (
        // A new tab keeps the imported file and unsaved review edits on this screen.
        <a
          className="secondaryButton viewerLink"
          href={item.viewer_url}
          target="_blank"
          rel="noopener noreferrer"
          title="Open the full job in the results viewer at this moment (new tab)"
        >
          Open in viewer at {item.time_s.toFixed(2)} s
        </a>
      ) : (
        <p className="hint">No viewer link: viewer_url is null because no job is linked to this source.</p>
      )}

      <div className="errorEdit">
        <label>
          Review status
          <input
            list="errorStatusOptions"
            value={status}
            onChange={(event) => {
              setStatus(event.target.value);
              // An empty status is not valid in the format; the last non-empty value is kept.
              if (event.target.value.trim()) onEdit({ review_status: event.target.value.trim() });
            }}
          />
          <datalist id="errorStatusOptions">
            {STATUS_SUGGESTIONS.map((value) => (
              <option key={value} value={value} />
            ))}
          </datalist>
        </label>
        <label>
          Observed cause
          <textarea
            rows={2}
            value={cause}
            placeholder="Cause unknown — leave empty unless the frames show it"
            onChange={(event) => {
              setCause(event.target.value);
              onEdit({ observed_cause: causeFromInput(event.target.value) });
            }}
          />
        </label>
        <p className="hint">
          Record only what the clip shows (for example an obscured wrist or a broken track). Edits stay in this browser
          until exported.
        </p>
      </div>
    </div>
  );
}
