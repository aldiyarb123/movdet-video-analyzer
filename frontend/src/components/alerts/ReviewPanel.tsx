// Manual review of an alert (DIP-60 PATCH /confirmation). The review is separate
// from the prediction and never changes the first forecast. A stale revision
// returns 409 confirmation_revision_conflict: reload the alert, keep the draft
// and tell the user.

import { useState } from "react";
import {
  REVIEW_CONFLICT,
  describeAlertError,
  getAlert,
  updateConfirmation,
  type AlertResource,
  type ReviewStatus,
} from "../../api/aa/alerts";
import { ApiError } from "../../api/http";
import { REVIEW_STATUSES } from "./alertFilters";
import { REVIEW_TEXT, localAndUtc } from "./alertFormat";

interface ReviewPanelProps {
  alert: AlertResource;
  onUpdated: (alert: AlertResource) => void;
}

const REVIEWER_KEY = "motionscope.reviewer";

function loadReviewer(): string {
  try {
    return localStorage.getItem(REVIEWER_KEY) ?? "";
  } catch {
    return "";
  }
}

export default function ReviewPanel({ alert, onUpdated }: ReviewPanelProps) {
  const [status, setStatus] = useState<ReviewStatus>(alert.confirmation.status);
  const [reviewer, setReviewer] = useState(loadReviewer);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const current = alert.confirmation;

  async function save() {
    const label = reviewer.trim();
    if (!label) {
      setMessage({ kind: "error", text: "Enter a reviewer label (1–80 characters)." });
      return;
    }
    setSaving(true);
    setMessage(null);
    try {
      localStorage.setItem(REVIEWER_KEY, label);
    } catch {
      // The label is only a convenience default.
    }
    try {
      const updated = await updateConfirmation(alert.id, {
        status,
        expected_revision: current.revision,
        reviewer: label.slice(0, 80),
        note: note.slice(0, 2000),
      });
      onUpdated(updated);
      setNote("");
      setMessage({ kind: "ok", text: `Saved as revision ${updated.confirmation.revision}.` });
    } catch (error) {
      if (error instanceof ApiError && error.code === REVIEW_CONFLICT) {
        // Someone else saved first: reload, keep the draft, ask to check and save again.
        try {
          const fresh = await getAlert(alert.id);
          onUpdated(fresh);
          setMessage({
            kind: "error",
            text: `The review was changed elsewhere (now revision ${fresh.confirmation.revision}, ` +
              `${REVIEW_TEXT[fresh.confirmation.status]}). Your draft is kept; check it and save again.`,
          });
        } catch (reloadError) {
          setMessage({ kind: "error", text: `${describeAlertError(error)} Reload failed: ${describeAlertError(reloadError)}` });
        }
      } else {
        setMessage({ kind: "error", text: describeAlertError(error) });
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="reviewPanel">
      <p>
        Current: <strong>{REVIEW_TEXT[current.status]}</strong> · revision {current.revision}
        {current.reviewer && ` · ${current.reviewer}`}
        {current.reviewed_at && ` · ${localAndUtc(current.reviewed_at)}`}
      </p>
      {current.note && <p className="hint">“{current.note}”</p>}
      <div className="chips" role="radiogroup" aria-label="Review status">
        {REVIEW_STATUSES.map((value) => (
          <label key={value} className="checkChip">
            <input type="radio" name="review" checked={status === value} onChange={() => setStatus(value)} />
            {REVIEW_TEXT[value]}
          </label>
        ))}
      </div>
      <div className="reviewFields">
        <label>
          Reviewer label
          <input value={reviewer} maxLength={80} onChange={(event) => setReviewer(event.target.value)} placeholder="e.g. team-reviewer" />
        </label>
        <label>
          Note
          <textarea rows={3} maxLength={2000} value={note} onChange={(event) => setNote(event.target.value)} placeholder="What the clip shows" />
        </label>
      </div>
      <button type="button" className="primaryButton compact" onClick={() => void save()} disabled={saving}>
        {saving ? "Saving…" : "Save review"}
      </button>
      {message && <p className={message.kind === "ok" ? "okText" : "errorText"} role="status">{message.text}</p>}
      <p className="hint">
        The reviewer is a typed label, not an authenticated identity. A review records what a person saw in the evidence;
        elapsed horizon time never confirms an event automatically.
      </p>
    </div>
  );
}
