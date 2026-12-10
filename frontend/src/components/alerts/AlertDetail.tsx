// DIP-62: one alert (GET /api/alerts/{id}) with its evidence clip and review.
// The first forecast (time, issue time, score, model) is immutable: refreshing
// the alert or seeking the clip never changes what is shown as the forecast.

import { useCallback, useEffect, useState } from "react";
import { describeAlertError, getAlert, type AlertResource } from "../../api/aa/alerts";
import { describeQuality, describeScore } from "../../api/aa/forecasts";
import { openAlertLog, openJobAt } from "../../navigation";
import { CLIP_TEXT, REVIEW_TEXT, actionText, localAndUtc, participants } from "./alertFormat";
import ClipPlayer from "./ClipPlayer";
import ReviewPanel from "./ReviewPanel";
import "./alerts.css";

interface AlertDetailProps {
  alertId: string;
  /** Log filters to return to. */
  query: string;
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </>
  );
}

export default function AlertDetail({ alertId, query }: AlertDetailProps) {
  const [alert, setAlert] = useState<AlertResource | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [clipKey, setClipKey] = useState(0);

  useEffect(() => {
    let active = true;
    getAlert(alertId).then(
      (data) => {
        if (!active) return;
        setAlert(data);
        setError("");
      },
      (err: unknown) => active && setError(describeAlertError(err))
    );
    return () => {
      active = false;
    };
  }, [alertId, attempt]);

  // After a pending clip settles, refresh the alert to get its final clip metadata.
  const refreshAfterClip = useCallback(() => {
    getAlert(alertId).then(setAlert, () => undefined);
  }, [alertId]);

  function refresh() {
    setError("");
    setAttempt((n) => n + 1);
    setClipKey((n) => n + 1);
  }

  const back = (
    <button className="backButton" onClick={() => openAlertLog(query)}>
      ← Back to the log
    </button>
  );

  if (error) {
    return (
      <div className="alertsPage">
        <div className="resultsHeading">
          <h1>Alert</h1>
          {back}
        </div>
        <div className="message errorMessage" role="alert">
          <strong>Cannot open this alert</strong>
          <p>{error}</p>
          <button type="button" className="secondaryButton" onClick={refresh}>
            Retry
          </button>
        </div>
      </div>
    );
  }
  if (!alert) return <p className="emptyText">Loading alert…</p>;

  const f = alert.forecast;
  const last = alert.last_forecast;

  return (
    <div className="alertsPage">
      <div className="resultsHeading">
        <div>
          <h1>{actionText(f)}</h1>
          <p>
            Alert <code>{alert.id}</code> · {REVIEW_TEXT[alert.confirmation.status]} · {CLIP_TEXT[alert.clip.state]}
          </p>
        </div>
        <div className="headingActions">
          <button className="backButton" onClick={refresh}>
            Refresh
          </button>
          {back}
        </div>
      </div>

      <div className="alertLayout">
        <section className="resultsCard">
          <h2>Evidence clip</h2>
          <ClipPlayer key={clipKey} alert={alert} onClipSettled={refreshAfterClip} />
          {alert.source_kind === "file" && (
            <p className="hint">
              Source job <code>{alert.run_id}</code>:{" "}
              <button type="button" className="linkButton" onClick={() => openJobAt(alert.run_id, f.observation_time_s)}>
                open the recording at {f.observation_time_s.toFixed(2)} s
              </button>{" "}
              (if the job was deleted, the clip and this alert remain).
            </p>
          )}
          {alert.source_kind === "camera" && (
            <p className="hint">
              Camera session <code>{alert.run_id}</code>, connection namespace <code>{alert.source_id}</code>. No camera
              footage is stored apart from this clip.
            </p>
          )}

          <h2>Review</h2>
          <ReviewPanel key={alert.id} alert={alert} onUpdated={setAlert} />
          {alert.review_history.length > 0 && (
            <>
              <h3 className="subheading">Review history</h3>
              <ul className="reviewHistory">
                {alert.review_history.map((entry, index) => (
                  <li key={index}>
                    <code>{JSON.stringify(entry)}</code>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>

        <aside className="alertSide">
          <section className="resultsCard">
            <h2>First forecast (immutable)</h2>
            <dl className="liveFacts">
              <Fact label="Expected">{actionText(f)}</Fact>
              <Fact label="Object">#{f.object_id} {f.object_class}</Fact>
              <Fact label="People">{participants(f)}</Fact>
              <Fact label="Issued at">{localAndUtc(f.issued_at)}</Fact>
              <Fact label="Observed at">
                {f.observation_time_s.toFixed(3)} s · frame {f.frame_id} ({f.timestamp_source})
              </Fact>
              <Fact label="Window ends">{f.horizon_end_time_s.toFixed(3)} s</Fact>
              <Fact label="Score">{describeScore(f)}</Fact>
              <Fact label="Score kind">{f.score_kind}</Fact>
              <Fact label="Data quality">
                {f.data_quality.length ? f.data_quality.map(describeQuality).join("; ") : "no quality flags"}
              </Fact>
              <Fact label="Model">
                {f.model_version} · {f.artifact_purpose} · {f.schema_version}
              </Fact>
              <Fact label="Weights">
                <code>{f.weights_sha256.slice(0, 12)}…</code> · {f.device}
              </Fact>
              <Fact label="Latency">
                {f.latency_ms.total_processing_ms.toFixed(0)} ms processing
                {f.latency_ms.capture_to_issue_ms !== null && ` · ${f.latency_ms.capture_to_issue_ms.toFixed(0)} ms capture→issue`}
              </Fact>
            </dl>
            <p className="hint">
              A softmax score is not a verified probability or proof that the action happened.
            </p>
          </section>

          <section className="resultsCard">
            <h2>Later observations (context)</h2>
            <dl className="liveFacts">
              <Fact label="Forecasts grouped">{alert.forecast_count}</Fact>
              <Fact label="Peak score">{alert.peak_score.toFixed(2)} (context only)</Fact>
              <Fact label="Last observed">
                {last.observation_time_s.toFixed(3)} s · frame {last.frame_id}
              </Fact>
            </dl>
          </section>

          <section className="resultsCard">
            <h2>Source and policy</h2>
            <dl className="liveFacts">
              <Fact label="Source">
                {alert.source_kind} · run <code>{alert.run_id}</code>
              </Fact>
              <Fact label="Source ID">
                <code>{alert.source_id}</code>
              </Fact>
              <Fact label="Policy">
                <code>{alert.policy_version}</code>
              </Fact>
              <Fact label="Actions">{alert.policy.actions.join(", ")}</Fact>
              <Fact label="Objects">{alert.policy.object_classes.join(", ")}</Fact>
              <Fact label="Min score">{alert.policy.min_score}</Fact>
              <Fact label="Grouping">{alert.policy.grouping_window_s} s</Fact>
              <Fact label="Clips">
                {alert.policy.save_clips
                  ? `pre ${alert.policy.pre_roll_s} s · post ${alert.policy.post_roll_s} s · max ${alert.policy.max_clip_s} s`
                  : "off"}
              </Fact>
              <Fact label="Stored">
                created {localAndUtc(alert.created_at)} · updated {localAndUtc(alert.updated_at)} (storage times, not the
                issue time)
              </Fact>
            </dl>
          </section>
        </aside>
      </div>
    </div>
  );
}
