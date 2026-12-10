// DIP-55: read-only summary of a finished job's forecasts (GET /api/jobs/{id}/forecasts).
// no_event and insufficient_data are separate; scores are never shown as percentages.

import { useEffect, useMemo, useState } from "react";
import { loadForecastForm, saveForecastForm, ACTIONS } from "../../api/aa/forecastSettings";
import {
  describeQuality,
  describeScore,
  getJobForecasts,
  summarizeForecasts,
  type ForecastAction,
  type ForecastOutput,
  type ForecastState,
} from "../../api/aa/forecasts";
import { ApiError } from "../../api/http";

interface ForecastSummaryPanelProps {
  jobId: string;
  onSeekTime?: (seconds: number) => void;
}

const STATE_TEXT: Record<ForecastState, string> = {
  forecast: "Forecast — top class is an action and its score meets the validation threshold",
  below_threshold: "Below threshold — top class is an action, score under its threshold",
  no_event: "No event — the model's top class is none (not proof of absence)",
  insufficient_data: "Insufficient data — the GRU did not run (warm-up, missing object/person/pose, ID change…)",
  expired: "Expired — processing delay used up the horizon",
};

const MAX_EVENTS = 50;

export default function ForecastSummaryPanel({ jobId, onSeekTime }: ForecastSummaryPanelProps) {
  const [output, setOutput] = useState<ForecastOutput | null>(null);
  const [error, setError] = useState<{ text: string; missing: boolean } | null>(null);
  const [actions, setActions] = useState<ForecastAction[]>(() => loadForecastForm("file").displayActions);

  useEffect(() => {
    let active = true;
    getJobForecasts(jobId).then(
      (data) => active && setOutput(data),
      (err: unknown) => {
        if (!active) return;
        const missing = err instanceof ApiError && err.status === 404;
        setError({ text: err instanceof Error ? err.message : "Forecasts unavailable.", missing });
      }
    );
    return () => {
      active = false;
    };
  }, [jobId]);

  const summary = useMemo(() => (output ? summarizeForecasts(output, new Set(actions)) : null), [output, actions]);

  function toggleAction(action: ForecastAction) {
    const next = actions.includes(action) ? actions.filter((a) => a !== action) : [...actions, action];
    setActions(next);
    saveForecastForm("file", { ...loadForecastForm("file"), displayActions: next });
  }

  return (
    <section className="resultsCard forecastSummary">
      <h2>Forecasts</h2>

      {error && (
        <p className={error.missing ? "hint" : "errorText"}>
          {error.missing ? "No forecast output for this job: " : "Cannot load forecasts: "}
          {error.text}
        </p>
      )}
      {!error && !output && <p className="emptyText">Loading forecasts…</p>}

      {output && summary && (
        <>
          {!output.complete && (
            <p className="errorText">The forecast output has no complete end record; it may be truncated.</p>
          )}
          {summary.artifactPurposes.includes("test_fixture") && (
            <p className="errorText">Produced by a test-fixture model: not real predictions.</p>
          )}
          <p className="hint">
            {summary.frames} sampled frames ({summary.framesWithoutCandidates} without object/person candidates) ·
            model {summary.modelVersions.join(", ") || "—"} · scores are{" "}
            <code>softmax_score_not_verified_probability</code>, not calibrated probabilities.
          </p>

          <div className="chips">
            <span className="fieldLabel">Show (display filter):</span>
            {ACTIONS.map((action) => (
              <label key={action} className="checkChip">
                <input type="checkbox" checked={actions.includes(action)} onChange={() => toggleAction(action)} />
                {action}
              </label>
            ))}
          </div>

          <table className="stateTable">
            <tbody>
              {(Object.keys(STATE_TEXT) as ForecastState[]).map((state) => (
                <tr key={state} className={`state-${state}`}>
                  <td className="stateCount">{summary.counts[state]}</td>
                  <td>{STATE_TEXT[state]}</td>
                </tr>
              ))}
            </tbody>
          </table>

          {summary.insufficientReasons.length > 0 && (
            <>
              <h3>Why data was insufficient</h3>
              <ul className="reasonList">
                {summary.insufficientReasons.map(({ flag, count }) => (
                  <li key={flag}>
                    <code>{flag}</code> × {count} — {describeQuality(flag)}
                  </li>
                ))}
              </ul>
            </>
          )}

          <h3>Pickup / handover outcomes</h3>
          {summary.events.length === 0 && <p className="emptyText">No forecast or below-threshold outcomes.</p>}
          <ul className="forecastList">
            {summary.events.slice(0, MAX_EVENTS).map((record) => (
              <li key={record.forecast_id}>
                <button
                  type="button"
                  className="linkButton"
                  onClick={() => onSeekTime?.(record.observation_time_s)}
                  title="Go to the observation frame"
                >
                  {record.observation_time_s.toFixed(2)} s
                </button>{" "}
                <strong>{record.action}</strong> within {record.horizon_s} s · object #{record.object_id} ({record.object_class}) ·
                person {record.person_ids.map((id) => `#${id}`).join(", ")} ·{" "}
                <span className={record.state === "forecast" ? "stateBadge forecast" : "stateBadge below"}>
                  {record.state === "forecast" ? "forecast" : "below threshold"}
                </span>{" "}
                {describeScore(record)}
              </li>
            ))}
          </ul>
          {summary.events.length > MAX_EVENTS && (
            <p className="hint">Showing the first {MAX_EVENTS} of {summary.events.length}.</p>
          )}
        </>
      )}
    </section>
  );
}
