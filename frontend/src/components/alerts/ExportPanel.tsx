// JSON/CSV export of the current filters (DIP-60 export.json / export.csv).
// Each request returns one bounded page; "All pages" follows the cursor with
// unchanged filters up to MAX_EXPORT_PAGES, showing progress and allowing cancel.

import { useRef, useState } from "react";
import {
  MAX_EXPORT_PAGES,
  describeAlertError,
  exportAlertsPage,
  exportAllAlerts,
  type AlertFilters,
  type ExportFormat,
} from "../../api/aa/alerts";

interface ExportPanelProps {
  filters: AlertFilters;
  disabled: boolean;
}

function download(text: string, format: ExportFormat) {
  const type = format === "csv" ? "text/csv" : "application/json";
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `motionscope-alerts-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.${format}`;
  link.click();
  URL.revokeObjectURL(url);
}

export default function ExportPanel({ filters, disabled }: ExportPanelProps) {
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<{ kind: "ok" | "error" | "progress"; text: string } | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  async function run(format: ExportFormat, all: boolean) {
    const controller = new AbortController();
    abortRef.current = controller;
    setBusy(true);
    setStatus({ kind: "progress", text: "Exporting page 1…" });
    try {
      if (!all) {
        const page = await exportAlertsPage(format, filters, null, controller.signal);
        download(page.text, format);
        setStatus({
          kind: "ok",
          text: `Exported ${page.count} alert(s) as ${format.toUpperCase()} (first page${page.nextCursor ? "; more pages exist" : ""}).`,
        });
      } else {
        const result = await exportAllAlerts(
          format,
          filters,
          ({ pages, alerts }) => setStatus({ kind: "progress", text: `Exported page ${pages} · ${alerts} alert(s)…` }),
          controller.signal
        );
        download(result.content, format);
        setStatus({
          kind: result.truncated ? "error" : "ok",
          text: result.truncated
            ? `Stopped at the ${MAX_EXPORT_PAGES}-page limit (${result.alerts} alerts). Narrow the filters (e.g. since/until) and export the rest separately.`
            : `Exported ${result.alerts} alert(s) from ${result.pages} page(s) as ${format.toUpperCase()}.`,
        });
      }
    } catch (error) {
      setStatus({ kind: "error", text: `Export failed: ${describeAlertError(error)}` });
    } finally {
      setBusy(false);
      abortRef.current = null;
    }
  }

  // DIP-62 usability fix (D8, D9, D12): one clearly labelled main action ("Download CSV"),
  // the other formats as secondary buttons, and a tooltip on each that says what it does.
  return (
    <div className="exportPanel" id="alert-export">
      <h2 className="exportTitle">⬇ Export alerts</h2>
      <p className="hint">Downloads every alert that matches the filters above as a file.</p>
      <div className="rowActions">
        <button
          type="button"
          className="primaryButton compact"
          disabled={disabled || busy}
          onClick={() => void run("csv", true)}
          title="Download a CSV file with all alerts that match the current filters (all pages)"
        >
          Download CSV
        </button>
        <button
          type="button"
          className="secondaryButton"
          disabled={disabled || busy}
          onClick={() => void run("json", true)}
          title="Download a JSON file with all alerts that match the current filters (all pages)"
        >
          Download JSON
        </button>
        {(["csv", "json"] as const).map((format) => (
          <button
            key={format}
            type="button"
            className="linkButton"
            disabled={disabled || busy}
            onClick={() => void run(format, false)}
            title={`Download only the first page (up to 100 alerts) as ${format.toUpperCase()}`}
          >
            {format.toUpperCase()} · first page only
          </button>
        ))}
        {busy && (
          <button type="button" className="linkButton dangerLink" onClick={() => abortRef.current?.abort()}>
            Cancel
          </button>
        )}
      </div>
      {status && (
        <p className={status.kind === "error" ? "errorText" : status.kind === "ok" ? "okText" : "hint"} role="status">
          {status.text}
        </p>
      )}
      <p className="hint">
        Exports use the same filters; CSV includes the complete first forecast as <code>forecast_json</code>. Each request
        is one page of up to 100 alerts; all pages are merged into one file (at most {MAX_EXPORT_PAGES} pages).
      </p>
    </div>
  );
}
