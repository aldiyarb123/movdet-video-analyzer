// DIP-61: alerts saved to the DIP-60 history for one run (job or camera session).
// The first forecast gives time and score; peak/count are context. The full
// log, review and clips are DIP-62.

import { useEffect, useState } from "react";
import { listAlerts, type AlertFilters, type AlertResource } from "../../api/aa/alerts";
import { describeScore } from "../../api/aa/forecasts";
import { openAlert } from "../../navigation";
import { expectationText, utcTime } from "./forecastHighlights";

interface SavedAlertsPanelProps {
  filters: AlertFilters;
  /** Whether alerts were enabled for this run (otherwise nothing is saved). */
  enabled: boolean;
  onSeek?: (seconds: number) => void;
}

const PAGE = 50;

export default function SavedAlertsPanel({ filters, enabled, onSeek }: SavedAlertsPanelProps) {
  const [alerts, setAlerts] = useState<AlertResource[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const filterKey = JSON.stringify(filters);

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    listAlerts(JSON.parse(filterKey) as AlertFilters, PAGE).then(
      (page) => {
        if (!active) return;
        setAlerts(page.alerts);
        setCursor(page.next_cursor);
      },
      (err: unknown) => active && setError(err instanceof Error ? err.message : "History unavailable.")
    );
    return () => {
      active = false;
    };
  }, [enabled, filterKey]);

  async function more() {
    if (!cursor) return;
    setLoading(true);
    try {
      const page = await listAlerts(filters, PAGE, cursor);
      setAlerts((current) => [...(current ?? []), ...page.alerts]);
      setCursor(page.next_cursor);
    } catch (err) {
      setError(err instanceof Error ? err.message : "History unavailable.");
    } finally {
      setLoading(false);
    }
  }

  if (!enabled) {
    return <p className="hint">Alerts were not enabled for this run, so nothing was saved to history.</p>;
  }
  if (error) return <p className="errorText">Cannot load saved alerts: {error}</p>;
  if (alerts === null) return <p className="emptyText">Loading saved alerts…</p>;
  if (alerts.length === 0) return <p className="emptyText">No alerts were saved for this run.</p>;

  return (
    <>
      <ul className="savedAlerts">
        {alerts.map((alert) => {
          const first = alert.forecast;
          return (
            <li key={alert.id}>
              {first.action === "pickup" || first.action === "handover" ? (
                <strong>{expectationText(first.action, first.horizon_s)}</strong>
              ) : (
                <strong>{String(first.action)}</strong>
              )}{" "}
              · object #{first.object_id} {first.object_class} · person {first.person_ids.map((id) => `#${id}`).join(", ")} ·{" "}
              {onSeek ? (
                <button type="button" className="linkButton" onClick={() => onSeek(first.observation_time_s)}>
                  {first.observation_time_s.toFixed(2)} s
                </button>
              ) : (
                `${first.observation_time_s.toFixed(2)} s`
              )}{" "}
              · {utcTime(first.issued_at)} · {describeScore(first)}
              <span className="hint">
                {" "}
                · peak {alert.peak_score.toFixed(2)} ×{alert.forecast_count} (context) · review {alert.confirmation.status} · clip{" "}
                {alert.clip.state}
              </span>{" "}
              <button type="button" className="linkButton" onClick={() => openAlert(alert.id)}>
                Open alert →
              </button>
            </li>
          );
        })}
      </ul>
      {cursor && (
        <button type="button" className="secondaryButton" onClick={() => void more()} disabled={loading}>
          {loading ? "Loading…" : "Load more"}
        </button>
      )}
    </>
  );
}
