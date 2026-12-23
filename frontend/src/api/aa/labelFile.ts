// Label file export/import. The exported JSON is the hand-off format for the
// training loader (src/data/aa_labels.py): wrapper + schema-valid annotations.

import type { Annotation, LabelFile } from "./types";
import { OUTCOMES_BY_ACTION } from "./types";

/**
 * Bring one annotation into the shape the protocol expects: recording IDs
 * copied from the file, times and roles that do not apply set to null,
 * outcome kept within the values allowed for the action, only schema fields.
 */
export function normalizeAnnotation(
  annotation: Annotation,
  file: Pick<LabelFile, "source_video_id" | "session_id">,
  { trimNotes = true }: { trimNotes?: boolean } = {}
): Annotation {
  const { action } = annotation;
  const handover = action === "handover";
  const noEvent = action === "no_event";
  // An unknown imported action is kept as-is so validation can report it.
  const allowedOutcomes: readonly string[] = OUTCOMES_BY_ACTION[action] ?? [];
  const outcome =
    allowedOutcomes.length === 0 || allowedOutcomes.includes(annotation.outcome)
      ? annotation.outcome
      : OUTCOMES_BY_ACTION[action][0];

  const result: Annotation = {
    source_video_id: file.source_video_id,
    session_id: file.session_id,
    participant_ids: Array.isArray(annotation.participant_ids) ? [...annotation.participant_ids] : [],
    object_id: annotation.object_id,
    object_category: annotation.object_category,
    action,
    contact_time: noEvent ? null : (annotation.contact_time ?? null),
    receiver_contact_time: handover ? (annotation.receiver_contact_time ?? null) : null,
    completion_time: noEvent ? null : (annotation.completion_time ?? null),
    visibility: annotation.visibility,
    outcome,
    annotation_status: annotation.annotation_status,
    giver_id: handover ? (annotation.giver_id ?? null) : null,
    receiver_id: handover ? (annotation.receiver_id ?? null) : null,
  };
  // While typing, keep the text as entered; the export trims it.
  const notes = trimNotes ? annotation.notes?.trim() : annotation.notes;
  if (notes?.trim()) result.notes = notes;
  return result;
}

export function normalizeLabelFile(file: LabelFile): LabelFile {
  const source_video_id = file.source_video_id.trim();
  const session_id = file.session_id.trim();
  return {
    source_video_id,
    session_id,
    ...(typeof file.reviewed === "boolean" ? { reviewed: file.reviewed } : {}),
    track_ids: { ...file.track_ids },
    annotations: file.annotations.map((annotation) =>
      normalizeAnnotation(annotation, { source_video_id, session_id })
    ),
  };
}

/** JSON text of the label file exactly as it is handed to the training loader. */
export function serializeLabelFile(file: LabelFile): string {
  const { source_video_id, session_id, reviewed, track_ids, annotations } = file;
  // DIP-68 `reviewed` is written only when the file already has it.
  const body =
    typeof reviewed === "boolean"
      ? { source_video_id, session_id, reviewed, track_ids, annotations }
      : { source_video_id, session_id, track_ids, annotations };
  return `${JSON.stringify(body, null, 2)}\n`;
}

/** Suggested download name: <source_video_id>[.<annotator>].json */
export function exportFileName(file: LabelFile, annotator: string): string {
  const clean = (value: string) => value.trim().replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "");
  const base = clean(file.source_video_id) || "recording";
  const who = clean(annotator);
  return who ? `${base}.${who}.json` : `${base}.json`;
}

export type ParseResult = { ok: true; file: LabelFile } | { ok: false; error: string };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Read an imported label file. Only the structure needed to open it in the
 * editor is checked here; schema and protocol rules are reported by
 * validateLabelFile so a reviewer can open a file with mistakes and fix it.
 */
export function parseLabelFile(text: string): ParseResult {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return { ok: false, error: "The file is not valid JSON." };
  }
  if (!isRecord(data)) return { ok: false, error: "The file must contain a JSON object." };
  for (const key of ["source_video_id", "session_id", "track_ids", "annotations"]) {
    if (!(key in data)) return { ok: false, error: `Missing field '${key}'.` };
  }
  if (typeof data.source_video_id !== "string" || typeof data.session_id !== "string") {
    return { ok: false, error: "source_video_id and session_id must be strings." };
  }
  if (!isRecord(data.track_ids)) return { ok: false, error: "track_ids must be an object." };
  if (!Array.isArray(data.annotations) || !data.annotations.every(isRecord)) {
    return { ok: false, error: "annotations must be an array of objects." };
  }
  return { ok: true, file: data as unknown as LabelFile };
}
