// Candidates of the latest sampled forecast frame, grouped by state:
// expected event vs below threshold vs no event vs insufficient data.

import { describeQuality, describeScore, type ForecastAction, type ForecastRecord } from "../../api/aa/forecasts";

interface CandidatesPanelProps {
  /** Frame-level state: processed, no_candidates, not_sampled, disabled, or null (no frame yet). */
  frameState: string | null;
  frameId: number | null;
  observationTime: number | null;
  forecasts: readonly ForecastRecord[];
  actions: ReadonlySet<ForecastAction>;
}

const FRAME_STATE_TEXT: Record<string, string> = {
  no_candidates: "No object/person candidates in this frame — not a no-event decision.",
  not_sampled: "This frame was not sampled for forecasting.",
  disabled: "Forecasting is off for this source.",
};

function candidate(record: ForecastRecord): string {
  return `object #${record.object_id} ${record.object_class} · person ${record.person_ids.map((id) => `#${id}`).join(", ")} · ${record.horizon_s} s`;
}

export default function CandidatesPanel({ frameState, frameId, observationTime, forecasts, actions }: CandidatesPanelProps) {
  if (frameState === null) return <p className="emptyText">No sampled forecast frame yet.</p>;
  if (frameState !== "processed") return <p className="hint">{FRAME_STATE_TEXT[frameState] ?? frameState}</p>;

  const shown = forecasts.filter((r) => !(r.action === "pickup" || r.action === "handover") || actions.has(r.action));
  const group = (state: ForecastRecord["state"]) => shown.filter((r) => r.state === state);
  const events = group("forecast");
  const below = group("below_threshold");
  const none = group("no_event");
  const insufficient = group("insufficient_data");
  const expired = group("expired");

  return (
    <div className="candidates">
      <p className="hint">
        Frame {frameId}
        {observationTime !== null && ` · ${observationTime.toFixed(2)} s`} · scores are softmax outputs, not probabilities.
      </p>
      <dl>
        <dt className="state-forecast">Expected event ({events.length})</dt>
        {events.map((r) => (
          <dd key={r.forecast_id}>
            <strong>{r.action}</strong> · {candidate(r)} · {describeScore(r)}
          </dd>
        ))}
        <dt>Below threshold ({below.length})</dt>
        {below.map((r) => (
          <dd key={r.forecast_id}>
            {r.action} · {candidate(r)} · {describeScore(r)}
          </dd>
        ))}
        <dt>No event ({none.length})</dt>
        {none.length > 0 && <dd className="hint">Top class is none for {none.length} candidate/horizon(s); not proof of absence.</dd>}
        <dt className="state-insufficient">Insufficient data ({insufficient.length})</dt>
        {insufficient.map((r) => (
          <dd key={r.forecast_id}>
            {candidate(r)} — {r.data_quality.map(describeQuality).join("; ") || "not ready"}
          </dd>
        ))}
        {expired.length > 0 && (
          <>
            <dt>Expired ({expired.length})</dt>
            <dd className="hint">Processing delay used up the horizon; not shown as alerts.</dd>
          </>
        )}
      </dl>
    </div>
  );
}
