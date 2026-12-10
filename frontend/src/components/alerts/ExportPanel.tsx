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

  return (
    <div className="exportPanel">
      <span className="fieldLabel">Export current filters</span>
      <div className="rowActions">
        {(["json", "csv"] as const).map((format) => (
          <span key={format} className="rowActions">
            <button type="button" className="secondaryButton" disabled={disabled || busy} onClick={() => void run(format, false)}>
              {format.toUpperCase()} · this page
            </button>
            <button type="button" className="secondaryButton" disabled={disabled || busy} onClick={() => void run(format, true)}>
              {format.toUpperCase()} · all pages
            </button>
          </span>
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
