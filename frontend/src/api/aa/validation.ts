// Validation of a label file before export and after import.
//
// 1. Every annotation against annotation.schema.json (DIP-47), with ajv.
// 2. The rules of the training loader src/data/aa_labels.py (DIP-53): IDs match
//    the file, every ID is in track_ids, time order, distinct giver/receiver.
// 3. Checks against the job being annotated: times inside the video, tracker IDs
//    that exist in its tracks and, for every marked moment, whether the bound
//    tracks exist on that frame (DIP-76). Errors block export; warnings do not.

import Ajv2020, { type ErrorObject } from "ajv/dist/2020";
import schema from "./annotation.schema.json";
import { secondsToFrame } from "./time";
import type { Annotation, LabelFile } from "./types";

export type IssueLevel = "error" | "warning";

export interface ValidationIssue {
  level: IssueLevel;
  /** Index into annotations, or null for file-level issues. */
  annotation: number | null;
  message: string;
}

export interface ValidationContext {
  /** Duration of the recording in seconds (frames / fps). */
  durationS?: number;
  /** Tracker IDs of the job, with their class names. */
  trackClasses?: ReadonlyMap<number, string>;
  /** First and last frame of each tracker ID of the job (DIP-76 binding check). */
  trackSpans?: ReadonlyMap<number, TrackSpan>;
  /** Frame rate of the recording, needed to turn marked times into frames. */
  fps?: number;
}

export interface TrackSpan {
  first_frame: number;
  last_frame: number;
}

type TimeField = "contact_time" | "receiver_contact_time" | "completion_time";

const MOMENT_LABELS: Record<TimeField, string> = {
  contact_time: "first contact",
  receiver_contact_time: "receiver first contact",
  completion_time: "completion",
};

/**
 * IDs that must be visible at each marked moment: the object always; for a
 * pickup every participant; for a handover the giver at the giver's contact,
 * the receiver at the receiver's contact and both at completion.
 */
function idsAtMoments(annotation: Annotation): [TimeField, string[]][] {
  const object = annotation.object_id ? [annotation.object_id] : [];
  if (annotation.action === "pickup") {
    const people = annotation.participant_ids;
    return [
      ["contact_time", [...object, ...people]],
      ["completion_time", [...object, ...people]],
    ];
  }
  if (annotation.action === "handover") {
    const giver = annotation.giver_id ? [annotation.giver_id] : [];
    const receiver = annotation.receiver_id ? [annotation.receiver_id] : [];
    return [
      ["contact_time", [...object, ...giver]],
      ["receiver_contact_time", [...object, ...receiver]],
      ["completion_time", [...object, ...giver, ...receiver]],
    ];
  }
  return [];
}

const ajv = new Ajv2020({ allErrors: true, strict: false });
const validateSchema = ajv.compile(schema);

function describeSchemaError(error: ErrorObject): string {
  const field = error.instancePath.replace(/^\//, "").replace(/\//g, ".") || "annotation";
  if (error.keyword === "additionalProperties") {
    return `unknown field '${String(error.params.additionalProperty)}'`;
  }
  if (error.keyword === "enum") {
    return `${field} must be one of ${(error.params.allowedValues as unknown[]).join(", ")}`;
  }
  if (error.keyword === "const") {
    return `${field} must be ${String(error.params.allowedValue)} for this action`;
  }
  if (error.keyword === "required") {
    return `${String(error.params.missingProperty)} is required`;
  }
  return `${field} ${error.message ?? "is invalid"}`;
}

/** Schema errors of one annotation, without the generic "must match then" wrappers. */
export function schemaErrors(annotation: unknown): string[] {
  if (validateSchema(annotation)) return [];
  const messages = (validateSchema.errors ?? [])
    .filter((error) => error.keyword !== "if")
    .map(describeSchemaError);
  return [...new Set(messages)];
}

const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

export function validateLabelFile(file: LabelFile, context: ValidationContext = {}): ValidationIssue[] {
  const issues: ValidationIssue[] = [];
  const fileError = (message: string) => issues.push({ level: "error", annotation: null, message });
  const fileWarning = (message: string) => issues.push({ level: "warning", annotation: null, message });

  if (!file.source_video_id.trim()) fileError("source_video_id is required.");
  if (!file.session_id.trim()) fileError("session_id is required.");

  const trackIds = file.track_ids;
  const validTrackIds = Object.entries(trackIds).every(
    ([, value]) => typeof value === "number" && Number.isInteger(value)
  );
  if (!validTrackIds) fileError("track_ids must map annotation IDs to integer tracker IDs.");

  if (context.trackClasses) {
    for (const [id, tracker] of Object.entries(trackIds)) {
      if (!context.trackClasses.has(tracker)) {
        fileWarning(`${id} is bound to tracker ID ${tracker}, which is not in this job's tracks.`);
      }
    }
  }
  const byTracker = new Map<number, string[]>();
  for (const [id, tracker] of Object.entries(trackIds)) {
    byTracker.set(tracker, [...(byTracker.get(tracker) ?? []), id]);
  }
  for (const [tracker, ids] of byTracker) {
    if (ids.length > 1) fileWarning(`Tracker ID ${tracker} is bound to several IDs: ${ids.join(", ")}.`);
  }

  if (file.annotations.length === 0) fileWarning("The file has no annotations.");

  file.annotations.forEach((annotation, index) => {
    const error = (message: string) => issues.push({ level: "error", annotation: index, message });
    const warning = (message: string) => issues.push({ level: "warning", annotation: index, message });

    const problems = schemaErrors(annotation);
    problems.forEach(error);
    if (problems.length > 0) return; // the loader stops at schema errors too

    if (annotation.source_video_id !== file.source_video_id || annotation.session_id !== file.session_id) {
      error("source_video_id/session_id differ from the file.");
    }
    const ids = [annotation.object_id, ...annotation.participant_ids];
    const missing = ids.filter((id) => !(id in trackIds));
    if (missing.length > 0) error(`No tracker ID bound for ${missing.join(", ")}.`);

    const contact = annotation.contact_time;
    const receiverContact = annotation.receiver_contact_time;
    const completion = annotation.completion_time;
    if (annotation.action === "pickup" && isNumber(contact) && isNumber(completion) && !(contact <= completion)) {
      error("contact_time must be <= completion_time.");
    }
    if (annotation.action === "handover") {
      if (isNumber(contact) && isNumber(receiverContact) && isNumber(completion) &&
          !(contact <= receiverContact && receiverContact <= completion)) {
        error("Handover needs contact_time <= receiver_contact_time <= completion_time.");
      }
      const { giver_id: giver, receiver_id: receiver } = annotation;
      if (giver === receiver || !giver || !receiver ||
          !annotation.participant_ids.includes(giver) || !annotation.participant_ids.includes(receiver)) {
        error("Giver and receiver must be two different participants of this annotation.");
      }
    }

    if (context.durationS !== undefined && context.durationS > 0) {
      for (const [name, value] of [
        ["contact_time", contact],
        ["receiver_contact_time", receiverContact],
        ["completion_time", completion],
      ] as const) {
        if (isNumber(value) && value > context.durationS) {
          error(`${name} ${value} s is after the end of the video (${context.durationS.toFixed(3)} s).`);
        }
      }
    }

    if (annotation.action !== "no_event" && annotation.participant_ids.length === 0) {
      warning("No participants selected.");
    }
    if (annotation.participant_ids.includes(annotation.object_id)) {
      warning("The object ID is also listed as a participant.");
    }
    if (annotation.action === "no_event" && !annotation.notes?.trim()) {
      warning("Record the reason for the negative example in notes.");
    }
    // review_required is the normal state before the independent comparison (DIP-76).
    if (annotation.annotation_status === "ambiguous" && !annotation.notes?.trim()) {
      warning("Explain in notes why the annotation is ambiguous.");
    }
    if (context.trackClasses) {
      const objectTracker = trackIds[annotation.object_id];
      const objectClass = objectTracker === undefined ? undefined : context.trackClasses.get(objectTracker);
      if (objectClass && objectClass !== annotation.object_category) {
        warning(`${annotation.object_id} is a '${objectClass}' track but object_category is '${annotation.object_category}'.`);
      }
      for (const id of annotation.participant_ids) {
        const tracker = trackIds[id];
        const cls = tracker === undefined ? undefined : context.trackClasses.get(tracker);
        if (cls && cls !== "person") warning(`Participant ${id} is bound to a '${cls}' track.`);
      }
    }
    const spans = context.trackSpans;
    const fps = context.fps ?? 0;
    if (spans && fps > 0) {
      for (const [field, ids] of idsAtMoments(annotation)) {
        const value = annotation[field];
        if (!isNumber(value)) continue;
        const frame = secondsToFrame(value, fps);
        for (const id of new Set(ids)) {
          const tracker = trackIds[id];
          const span = tracker === undefined ? undefined : spans.get(tracker);
          if (span && (frame < span.first_frame || frame > span.last_frame)) {
            warning(
              `${id} (#${tracker}) is not tracked at ${MOMENT_LABELS[field]} (frame ${frame}; track #${tracker} spans ` +
                `frames ${span.first_frame}–${span.last_frame}). Check the binding or a tracker ID switch.`
            );
          }
        }
      }
    }
  });

  return issues;
}

export function hasErrors(issues: ValidationIssue[]): boolean {
  return issues.some((issue) => issue.level === "error");
}
