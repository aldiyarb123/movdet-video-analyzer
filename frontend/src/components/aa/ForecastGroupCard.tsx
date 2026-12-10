// One on-screen forecast group: expected action and horizon, IDs, the immutable
// first forecast (frame, time, issue time, score + threshold). Later repeats and
// the peak score are context. Never a percentage, never "happened".

import { describeScore } from "../../api/aa/forecasts";
import { openAlert } from "../../navigation";
import type { ForecastGroup } from "./forecastGroups";
import { expectationText, utcTime } from "./forecastHighlights";

interface ForecastGroupCardProps {
  group: ForecastGroup;
  /** DIP-60 history alert that this group was saved as, when known. */
  savedAlertId?: string | null;
  /** Optional jump to the issue moment (recordings). */
  onSeek?: (seconds: number) => void;
}

export default function ForecastGroupCard({ group, savedAlertId, onSeek }: ForecastGroupCardProps) {
  const { first } = group;
  return (
    <article className={`alertCard action-${first.action}`}>
      <header>
        <strong>{expectationText(first.action, first.horizon_s)}</strong>
        <span className="horizonBadge">in {first.horizon_s} s</span>
      </header>
      <p>
        Object <strong>#{first.object_id}</strong> {first.object_class} · {first.person_ids.length > 1 ? "people" : "person"}{" "}
        {first.person_ids.map((id) => `#${id}`).join(", ")}
      </p>
      <p className="hint">
        Issued at frame {first.frame_id} ·{" "}
        {onSeek ? (
          <button type="button" className="linkButton" onClick={() => onSeek(first.observation_time_s)}>
            {first.observation_time_s.toFixed(2)} s
          </button>
        ) : (
          `${first.observation_time_s.toFixed(2)} s`
        )}{" "}
        · {utcTime(first.issued_at)} · {describeScore(first)} · {first.model_version}
      </p>
      {group.count > 1 && (
        <p className="hint">
          Context: ×{group.count} forecasts, last at frame {group.last.frame_id}, peak score {group.peak_score.toFixed(2)}
        </p>
      )}
      <p className="hint">
        {savedAlertId ? (
          <>
            Saved to history ·{" "}
            <button type="button" className="linkButton" onClick={() => openAlert(savedAlertId)}>
              open alert {savedAlertId}
            </button>
          </>
        ) : (
          "Not saved to history"
        )}{" "}
        · window ends{" "}
        {group.horizon_end_time_s.toFixed(2)} s
      </p>
    </article>
  );
}
