// One forecast alert: expected action, IDs, original issue frame/time, score + threshold.
// Never a percentage, never "happened": it shows an expectation within a horizon.

import type { ForecastAlert } from "../../api/aa/alerts";
import { describeScore } from "../../api/aa/forecasts";
import { expectationText } from "./forecastHighlights";

interface AlertCardProps {
  alert: ForecastAlert;
  /** Optional jump to the issue moment (recordings). */
  onSeek?: (seconds: number) => void;
}

function utcTime(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : `${date.toISOString().slice(11, 19)} UTC`;
}

export default function AlertCard({ alert, onSeek }: AlertCardProps) {
  return (
    <article className={`alertCard action-${alert.action}${alert.status === "expired" ? " expired" : ""}`}>
      <header>
        <strong>{expectationText(alert.action, alert.horizons_s)}</strong>
        {alert.repeats > 0 && <span className="repeatBadge">×{alert.repeats + 1}</span>}
      </header>
      <p>
        Object <strong>#{alert.object_id}</strong> {alert.object_class} · {alert.person_ids.length > 1 ? "people" : "person"}{" "}
        {alert.person_ids.map((id) => `#${id}`).join(", ")}
      </p>
      <p className="hint">
        Issued at frame {alert.first_frame_id} ·{" "}
        {onSeek ? (
          <button type="button" className="linkButton" onClick={() => onSeek(alert.first_observation_time_s)}>
            {alert.first_observation_time_s.toFixed(2)} s
          </button>
        ) : (
          `${alert.first_observation_time_s.toFixed(2)} s`
        )}{" "}
        · {utcTime(alert.first_issued_at)}
        {alert.last_frame_id !== alert.first_frame_id && <> · last frame {alert.last_frame_id}</>}
      </p>
      <p className="hint">
        {describeScore(alert)} · horizons {alert.horizons_s.join("/")} s · window ends {alert.horizon_end_time_s.toFixed(2)} s ·{" "}
        {alert.model_version}
      </p>
    </article>
  );
}
