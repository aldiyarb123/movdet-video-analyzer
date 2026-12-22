// Editor for one annotation (episode) of the label file.

import { frameToSeconds, secondsToFrame } from "../../api/aa/time";
import {
  ACTIONS,
  ANNOTATION_STATUSES,
  OBJECT_CATEGORIES,
  OUTCOMES_BY_ACTION,
  VISIBILITIES,
  type AaAction,
  type Annotation,
} from "../../api/aa/types";

interface EpisodeEditorProps {
  annotation: Annotation;
  bindingIds: string[];
  /** Tracker ID each annotation ID is bound to (the label file's track_ids). */
  trackIds: Readonly<Record<string, number>>;
  /** Class of the track each ID is bound to, when known. */
  bindingClasses: ReadonlyMap<string, string>;
  fps: number;
  currentFrame: number;
  onChange: (annotation: Annotation) => void;
  onSeekFrame: (frame: number) => void;
}

type TimeField = "contact_time" | "receiver_contact_time" | "completion_time";

const ACTION_LABELS: Record<AaAction, string> = {
  pickup: "Pickup",
  handover: "Handover",
  no_event: "No event (negative / cancelled / ambiguous)",
};

const VISIBILITY_LABELS: Record<string, string> = {
  clear: "Clear",
  partial_occlusion: "Partial occlusion",
  full_occlusion: "Full occlusion",
  out_of_frame: "Out of frame",
  unknown: "Unknown",
};

function TimeRow({
  label,
  help,
  value,
  fps,
  currentFrame,
  onSet,
  onClear,
  onGo,
}: {
  label: string;
  help: string;
  value: number | null | undefined;
  fps: number;
  currentFrame: number;
  onSet: () => void;
  onClear: () => void;
  onGo: (frame: number) => void;
}) {
  const isSet = typeof value === "number";
  return (
    <div className="timeRow">
      <div>
        <strong>{label}</strong>
        <p className="hint">{help}</p>
      </div>
      <span className={isSet ? "timeValue" : "timeValue unset"}>
        {isSet ? `${value.toFixed(3)} s · frame ${secondsToFrame(value, fps)}` : "not set"}
      </span>
      <div className="rowActions">
        <button type="button" className="secondaryButton" onClick={onSet} title={`Set to frame ${currentFrame}`}>
          Set = frame {currentFrame}
        </button>
        <button type="button" className="linkButton" disabled={!isSet} onClick={() => isSet && onGo(secondsToFrame(value, fps))}>
          Go to
        </button>
        <button type="button" className="linkButton" disabled={!isSet} onClick={onClear}>
          Clear
        </button>
      </div>
    </div>
  );
}

export default function EpisodeEditor({
  annotation,
  bindingIds,
  trackIds,
  bindingClasses,
  fps,
  currentFrame,
  onChange,
  onSeekFrame,
}: EpisodeEditorProps) {
  const update = (changes: Partial<Annotation>) => onChange({ ...annotation, ...changes });
  const participants = Array.isArray(annotation.participant_ids) ? annotation.participant_ids : [];
  const { action } = annotation;
  const outcomes = OUTCOMES_BY_ACTION[action] ?? [];

  const setTime = (field: TimeField) => update({ [field]: frameToSeconds(currentFrame, fps) });
  const clearTime = (field: TimeField) => update({ [field]: null });

  function changeAction(next: AaAction) {
    const allowed = OUTCOMES_BY_ACTION[next];
    update({
      action: next,
      outcome: allowed.includes(annotation.outcome) ? annotation.outcome : allowed[0],
    });
  }

  function chooseObject(id: string) {
    const cls = bindingClasses.get(id);
    const category = OBJECT_CATEGORIES.find((value) => value === cls);
    update({
      object_id: id,
      participant_ids: participants.filter((participant) => participant !== id),
      ...(category ? { object_category: category } : {}),
    });
  }

  function toggleParticipant(id: string) {
    const next = participants.includes(id) ? participants.filter((p) => p !== id) : [...participants, id];
    update({
      participant_ids: next,
      giver_id: annotation.giver_id && next.includes(annotation.giver_id) ? annotation.giver_id : null,
      receiver_id: annotation.receiver_id && next.includes(annotation.receiver_id) ? annotation.receiver_id : null,
    });
  }

  // DIP-76: show the bound tracker so the reviewer can check it against the boxes.
  const labelFor = (id: string) => {
    const tracker = trackIds[id];
    const cls = bindingClasses.get(id);
    const bound = tracker === undefined ? "" : ` → #${tracker}`;
    return cls ? `${id}${bound} (${cls})` : `${id}${bound}`;
  };
  const participantOptions = bindingIds.filter((id) => id !== annotation.object_id);

  return (
    <div className="episodeEditor">
      <div className="fieldGrid">
        <label>
          Action
          <select value={action} onChange={(event) => changeAction(event.target.value as AaAction)}>
            {!ACTIONS.includes(action) && <option value={action}>{String(action)} (invalid)</option>}
            {ACTIONS.map((value) => (
              <option key={value} value={value}>
                {ACTION_LABELS[value]}
              </option>
            ))}
          </select>
        </label>

        <label>
          Outcome
          <select value={annotation.outcome} onChange={(event) => update({ outcome: event.target.value as Annotation["outcome"] })}>
            {!outcomes.includes(annotation.outcome) && <option value={annotation.outcome}>{String(annotation.outcome)} (invalid)</option>}
            {outcomes.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>

        <label>
          Object ID
          <select value={annotation.object_id} onChange={(event) => chooseObject(event.target.value)}>
            <option value="">Choose…</option>
            {annotation.object_id && !bindingIds.includes(annotation.object_id) && (
              <option value={annotation.object_id}>{annotation.object_id} (not bound)</option>
            )}
            {bindingIds.map((id) => (
              <option key={id} value={id}>
                {labelFor(id)}
              </option>
            ))}
          </select>
        </label>

        <label>
          Object category
          <select
            value={annotation.object_category}
            onChange={(event) => update({ object_category: event.target.value as Annotation["object_category"] })}
          >
            {!OBJECT_CATEGORIES.includes(annotation.object_category) && (
              <option value={annotation.object_category}>{String(annotation.object_category)} (invalid)</option>
            )}
            {OBJECT_CATEGORIES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
      </div>

      {action === "no_event" && (
        <p className="hint guidance">
          Use <strong>cancelled</strong> when an action started but was not completed (touched and left, offered and
          taken back), <strong>no_event</strong> for a negative example and <strong>ambiguous</strong> when the outcome
          cannot be established. Times stay empty. Write the reason in notes.
        </p>
      )}

      <fieldset className="participants">
        <legend>Participants</legend>
        {participantOptions.length === 0 && <p className="hint">Bind person IDs first.</p>}
        {participantOptions.map((id) => (
          <label key={id} className="checkLabel">
            <input type="checkbox" checked={participants.includes(id)} onChange={() => toggleParticipant(id)} />
            {labelFor(id)}
          </label>
        ))}
        {participants
          .filter((id) => !participantOptions.includes(id))
          .map((id) => (
            <label key={id} className="checkLabel">
              <input type="checkbox" checked onChange={() => toggleParticipant(id)} />
              {id} (not bound)
            </label>
          ))}
      </fieldset>

      {action === "handover" && (
        <div className="fieldGrid">
          <label>
            Giver
            <select value={annotation.giver_id ?? ""} onChange={(event) => update({ giver_id: event.target.value || null })}>
              <option value="">Choose…</option>
              {participants.map((id) => (
                <option key={id} value={id}>
                  {labelFor(id)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Receiver
            <select value={annotation.receiver_id ?? ""} onChange={(event) => update({ receiver_id: event.target.value || null })}>
              <option value="">Choose…</option>
              {participants.map((id) => (
                <option key={id} value={id}>
                  {labelFor(id)}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}

      {action !== "no_event" && (
        <div className="timeRows">
          <TimeRow
            label={action === "handover" ? "Giver first contact" : "First contact"}
            help={action === "handover" ? "contact_time: giver's first contact (not the forecast target)" : "contact_time: forecast target for pickup"}
            value={annotation.contact_time}
            fps={fps}
            currentFrame={currentFrame}
            onSet={() => setTime("contact_time")}
            onClear={() => clearTime("contact_time")}
            onGo={onSeekFrame}
          />
          {action === "handover" && (
            <TimeRow
              label="Receiver first contact"
              help="receiver_contact_time: forecast target for handover"
              value={annotation.receiver_contact_time}
              fps={fps}
              currentFrame={currentFrame}
              onSet={() => setTime("receiver_contact_time")}
              onClear={() => clearTime("receiver_contact_time")}
              onGo={onSeekFrame}
            />
          )}
          <TimeRow
            label="Completion"
            help={action === "handover" ? "completion_time: receiver has control and giver released it" : "completion_time: object lifted and controlled"}
            value={annotation.completion_time}
            fps={fps}
            currentFrame={currentFrame}
            onSet={() => setTime("completion_time")}
            onClear={() => clearTime("completion_time")}
            onGo={onSeekFrame}
          />
        </div>
      )}

      <div className="fieldGrid">
        <label>
          Visibility
          <select value={annotation.visibility} onChange={(event) => update({ visibility: event.target.value as Annotation["visibility"] })}>
            {!VISIBILITIES.includes(annotation.visibility) && (
              <option value={annotation.visibility}>{String(annotation.visibility)} (invalid)</option>
            )}
            {VISIBILITIES.map((value) => (
              <option key={value} value={value}>
                {VISIBILITY_LABELS[value]}
              </option>
            ))}
          </select>
        </label>
        <label>
          Annotation status
          <select
            value={annotation.annotation_status}
            onChange={(event) => update({ annotation_status: event.target.value as Annotation["annotation_status"] })}
          >
            {!ANNOTATION_STATUSES.includes(annotation.annotation_status) && (
              <option value={annotation.annotation_status}>{String(annotation.annotation_status)} (invalid)</option>
            )}
            {ANNOTATION_STATUSES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
      </div>

      <p className="hint guidance">
        New episodes start as <strong>review_required</strong>. Set <strong>confirmed</strong> only after this
        episode has been compared with an independent label of the same recording (Compare independent labels) and
        any disagreement is resolved. Only confirmed, non-ambiguous episodes are used for training.
      </p>

      {action !== "no_event" && annotation.visibility !== "clear" && (
        <p className="hint guidance">
          If a contact or completion moment is hidden, mark your best estimate, set the status to
          <strong> review_required</strong> or <strong>ambiguous</strong> and explain it in notes.
        </p>
      )}

      <label className="notesLabel">
        Notes
        <textarea
          rows={3}
          value={annotation.notes ?? ""}
          onChange={(event) => update({ notes: event.target.value })}
          placeholder="Reason for a negative example, occlusion details, camera or recording conditions…"
        />
      </label>
    </div>
  );
}
