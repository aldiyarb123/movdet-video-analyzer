// DIP-76: comparison of two independent label files of the same recording.
//
// Both label files are read only: nothing here changes or normalizes them.
// Episodes are paired, then actions, outcomes, roles and marked times are
// compared. Time differences are reported in frames of the original recording
// (frame = round(seconds * fps), the same rule as the annotation screen).
// The anticipation target is contact_time for a pickup and the receiver's first
// contact (receiver_contact_time) for a handover (event-definitions.md §7).
// The export format is described in docs/action-anticipation/dip-76.md.

import { secondsToFrame } from "./time";
import type { Annotation, LabelFile } from "./types";

export const COMPARISON_FORMAT = "motionscope-label-comparison-v1";

/** How objects and people of the two files are identified as the same. */
export type IdentityMode = "tracker" | "annotation_id";

export interface CompareOptions {
  /** Frame rate of the original recording. */
  fps: number;
  identity: IdentityMode;
  /** Two timed episodes further apart than this (target times) are never paired. */
  maxPairGapS: number;
  /** A time difference with |frames| <= tolerance is not reported as a disagreement. */
  toleranceFrames: number;
}

export type TimeField = "contact_time" | "receiver_contact_time" | "completion_time";

export type Disagreement =
  | "action"
  | "outcome"
  | "annotation_status"
  | "visibility"
  | "object_category"
  | "participants"
  | "giver"
  | "receiver"
  | "target_time"
  | TimeField;

export interface EpisodeView {
  /** 1-based position in the file's annotations (#N in the annotation screen). */
  episode: number;
  annotation: Annotation;
  /** Identity key of the object, e.g. "track:5" or "id:backpack_01". */
  objectKey: string;
  participantKeys: string[];
  giverKey: string | null;
  receiverKey: string | null;
  targetField: "contact_time" | "receiver_contact_time" | null;
  targetTime: number | null;
  targetFrame: number | null;
  frames: Record<TimeField, number | null>;
}

export interface EpisodePair {
  status: "matched" | "only_a" | "only_b";
  a: EpisodeView | null;
  b: EpisodeView | null;
  /** B minus A, in frames; null unless both sides have the value. */
  targetDiffFrames: number | null;
  diffFrames: Record<TimeField, number | null>;
  disagreements: Disagreement[];
}

export interface FrameDiffStats {
  /** Pairs where both sides have the value. */
  count: number;
  withinTolerance: number;
  meanAbs: number | null;
  medianAbs: number | null;
  maxAbs: number | null;
}

export interface ComparisonSummary {
  episodesA: number;
  episodesB: number;
  matched: number;
  onlyA: number;
  onlyB: number;
  actionDisagreements: number;
  outcomeDisagreements: number;
  /** Matched pairs without any disagreement. */
  agreedPairs: number;
  /** Every episode is matched and no pair has a disagreement. */
  fullAgreement: boolean;
  target: FrameDiffStats;
  /** Target differences of pairs where both sides have this action. */
  targetByAction: { pickup: FrameDiffStats; handover: FrameDiffStats };
}

export type ComparisonResult =
  | { ok: true; pairs: EpisodePair[]; summary: ComparisonSummary; warnings: string[] }
  | { ok: false; error: string };

const TIME_FIELDS: readonly TimeField[] = ["contact_time", "receiver_contact_time", "completion_time"];

const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

function identityKey(id: string | null | undefined, file: LabelFile, mode: IdentityMode): string | null {
  if (!id) return null;
  const tracker = file.track_ids?.[id];
  if (mode === "tracker" && typeof tracker === "number") return `track:${tracker}`;
  return `id:${id}`;
}

/** The anticipation target field of an action (pickup: contact, handover: receiver contact). */
export function targetFieldOf(action: string): EpisodeView["targetField"] {
  if (action === "pickup") return "contact_time";
  if (action === "handover") return "receiver_contact_time";
  return null;
}

export function episodeView(file: LabelFile, index: number, fps: number, mode: IdentityMode): EpisodeView {
  const annotation = file.annotations[index];
  const participants = Array.isArray(annotation.participant_ids) ? annotation.participant_ids : [];
  const frameOf = (value: unknown) => (isNumber(value) ? secondsToFrame(value, fps) : null);
  const targetField = targetFieldOf(annotation.action);
  const targetTime = targetField && isNumber(annotation[targetField]) ? (annotation[targetField] as number) : null;
  return {
    episode: index + 1,
    annotation,
    objectKey: identityKey(annotation.object_id, file, mode) ?? "id:",
    participantKeys: [...new Set(participants.map((id) => identityKey(id, file, mode) ?? ""))].sort(),
    giverKey: identityKey(annotation.giver_id, file, mode),
    receiverKey: identityKey(annotation.receiver_id, file, mode),
    targetField,
    targetTime,
    targetFrame: frameOf(targetTime),
    frames: {
      contact_time: frameOf(annotation.contact_time),
      receiver_contact_time: frameOf(annotation.receiver_contact_time),
      completion_time: frameOf(annotation.completion_time),
    },
  };
}

function overlap(a: string[], b: string[]): number {
  const set = new Set(a);
  return b.filter((key) => set.has(key)).length;
}

interface Candidate {
  a: number;
  b: number;
  cost: number;
  overlap: number;
}

/**
 * Pair episodes of A and B that refer to the same object. Greedy in a fixed
 * order: smallest target-time difference first, then more shared participants,
 * then file order. An episode with a target time and one without (e.g. pickup
 * versus no_event) can pair, but only after every timed pair; two timed
 * episodes further apart than maxPairGapS never pair.
 */
export function matchEpisodes(a: EpisodeView[], b: EpisodeView[], maxPairGapS: number): [number, number][] {
  const candidates: Candidate[] = [];
  a.forEach((left, i) => {
    b.forEach((right, j) => {
      if (left.objectKey !== right.objectKey) return;
      let cost: number;
      if (left.targetTime !== null && right.targetTime !== null) {
        cost = Math.abs(left.targetTime - right.targetTime);
        if (cost > maxPairGapS) return;
      } else if (left.targetTime === null && right.targetTime === null) {
        cost = 0;
      } else {
        cost = maxPairGapS + 1;
      }
      candidates.push({ a: i, b: j, cost, overlap: overlap(left.participantKeys, right.participantKeys) });
    });
  });
  candidates.sort((x, y) => x.cost - y.cost || y.overlap - x.overlap || x.a - y.a || x.b - y.b);
  const usedA = new Set<number>();
  const usedB = new Set<number>();
  const pairs: [number, number][] = [];
  for (const candidate of candidates) {
    if (usedA.has(candidate.a) || usedB.has(candidate.b)) continue;
    usedA.add(candidate.a);
    usedB.add(candidate.b);
    pairs.push([candidate.a, candidate.b]);
  }
  return pairs.sort((x, y) => x[0] - y[0]);
}

function diff(a: number | null, b: number | null): number | null {
  return a === null || b === null ? null : b - a;
}

function samePeople(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((key, i) => key === b[i]);
}

export function comparePair(a: EpisodeView, b: EpisodeView, toleranceFrames: number): EpisodePair {
  const left = a.annotation;
  const right = b.annotation;
  const disagreements: Disagreement[] = [];
  const sameAction = left.action === right.action;
  if (!sameAction) disagreements.push("action");
  if (left.outcome !== right.outcome) disagreements.push("outcome");
  if (left.annotation_status !== right.annotation_status) disagreements.push("annotation_status");
  if (left.visibility !== right.visibility) disagreements.push("visibility");
  if (left.object_category !== right.object_category) disagreements.push("object_category");
  if (!samePeople(a.participantKeys, b.participantKeys)) disagreements.push("participants");
  if (sameAction && left.action === "handover") {
    if (a.giverKey !== b.giverKey) disagreements.push("giver");
    if (a.receiverKey !== b.receiverKey) disagreements.push("receiver");
  }

  const outside = (value: number | null) => value !== null && Math.abs(value) > toleranceFrames;
  const targetDiffFrames = diff(a.targetFrame, b.targetFrame);
  if (outside(targetDiffFrames)) disagreements.push("target_time");

  const diffFrames = {} as Record<TimeField, number | null>;
  for (const field of TIME_FIELDS) {
    const value = diff(a.frames[field], b.frames[field]);
    diffFrames[field] = value;
    // With different actions the time fields mean different things; the action
    // disagreement and the target difference already describe the pair.
    if (!sameAction) continue;
    const oneMissing = (a.frames[field] === null) !== (b.frames[field] === null);
    if (oneMissing || outside(value)) disagreements.push(field);
  }
  return { status: "matched", a, b, targetDiffFrames, diffFrames, disagreements };
}

function emptyDiffs(): Record<TimeField, number | null> {
  return { contact_time: null, receiver_contact_time: null, completion_time: null };
}

export function frameDiffStats(values: (number | null)[], toleranceFrames: number): FrameDiffStats {
  const abs = values.filter((value): value is number => value !== null).map(Math.abs).sort((x, y) => x - y);
  if (abs.length === 0) return { count: 0, withinTolerance: 0, meanAbs: null, medianAbs: null, maxAbs: null };
  const middle = Math.floor(abs.length / 2);
  const median = abs.length % 2 ? abs[middle] : (abs[middle - 1] + abs[middle]) / 2;
  return {
    count: abs.length,
    withinTolerance: abs.filter((value) => value <= toleranceFrames).length,
    meanAbs: abs.reduce((sum, value) => sum + value, 0) / abs.length,
    medianAbs: median,
    maxAbs: abs[abs.length - 1],
  };
}

/** Compare two label files. Neither input is modified. */
export function compareLabelFiles(fileA: LabelFile, fileB: LabelFile, options: CompareOptions): ComparisonResult {
  if (!(options.fps > 0) || !Number.isFinite(options.fps)) {
    return { ok: false, error: "Enter the frame rate (FPS) of the original recording." };
  }
  if (fileA.source_video_id !== fileB.source_video_id) {
    return {
      ok: false,
      error: `The files describe different recordings: A is "${fileA.source_video_id}", B is "${fileB.source_video_id}".`,
    };
  }
  const warnings: string[] = [];
  if (fileA.session_id !== fileB.session_id) {
    warnings.push(`session_id differs: A is "${fileA.session_id}", B is "${fileB.session_id}".`);
  }
  if (options.identity === "tracker") {
    const shared = Object.entries(fileA.track_ids ?? {}).filter(([id, tracker]) => fileB.track_ids?.[id] === tracker);
    const sameIdOtherTracker = Object.keys(fileA.track_ids ?? {}).filter(
      (id) => id in (fileB.track_ids ?? {}) && fileB.track_ids[id] !== fileA.track_ids[id]
    );
    if (sameIdOtherTracker.length > 0 && shared.length === 0) {
      warnings.push(
        "No ID is bound to the same tracker ID in both files. If the files come from different analysis jobs, " +
          "their tracker IDs may differ; compare by annotation ID instead."
      );
    }
  }

  const viewsA = fileA.annotations.map((_, i) => episodeView(fileA, i, options.fps, options.identity));
  const viewsB = fileB.annotations.map((_, i) => episodeView(fileB, i, options.fps, options.identity));
  const matches = matchEpisodes(viewsA, viewsB, options.maxPairGapS);
  const matchedA = new Map(matches.map(([i, j]) => [i, j]));
  const matchedB = new Set(matches.map(([, j]) => j));

  const pairs: EpisodePair[] = [];
  viewsA.forEach((view, i) => {
    const j = matchedA.get(i);
    pairs.push(
      j === undefined
        ? { status: "only_a", a: view, b: null, targetDiffFrames: null, diffFrames: emptyDiffs(), disagreements: [] }
        : comparePair(view, viewsB[j], options.toleranceFrames)
    );
  });
  viewsB.forEach((view, j) => {
    if (!matchedB.has(j)) {
      pairs.push({ status: "only_b", a: null, b: view, targetDiffFrames: null, diffFrames: emptyDiffs(), disagreements: [] });
    }
  });

  const matched = pairs.filter((pair) => pair.status === "matched");
  const byAction = (action: "pickup" | "handover") =>
    frameDiffStats(
      matched
        .filter((pair) => pair.a?.annotation.action === action && pair.b?.annotation.action === action)
        .map((pair) => pair.targetDiffFrames),
      options.toleranceFrames
    );
  const agreedPairs = matched.filter((pair) => pair.disagreements.length === 0).length;
  const onlyA = pairs.filter((pair) => pair.status === "only_a").length;
  const onlyB = pairs.filter((pair) => pair.status === "only_b").length;
  const summary: ComparisonSummary = {
    episodesA: viewsA.length,
    episodesB: viewsB.length,
    matched: matched.length,
    onlyA,
    onlyB,
    actionDisagreements: matched.filter((pair) => pair.disagreements.includes("action")).length,
    outcomeDisagreements: matched.filter((pair) => pair.disagreements.includes("outcome")).length,
    agreedPairs,
    fullAgreement: onlyA === 0 && onlyB === 0 && agreedPairs === matched.length,
    target: frameDiffStats(matched.map((pair) => pair.targetDiffFrames), options.toleranceFrames),
    targetByAction: { pickup: byAction("pickup"), handover: byAction("handover") },
  };
  return { ok: true, pairs, summary, warnings };
}

// ---- export ---------------------------------------------------------------

export interface LabelSource {
  /** File name as selected by the reviewer. */
  name: string;
  /** SHA-256 (hex) of the file's exact bytes. */
  sha256: string;
  file: LabelFile;
  validationErrors: number;
  validationWarnings: number;
}

export interface ComparisonContext {
  reviewer: string;
  createdAt: Date;
  fpsSource: "job_tracks" | "manual";
  jobId: string | null;
}

/** One pair as a flat record: a JSON pair and a CSV row have the same fields. */
export interface PairRow {
  pair: number;
  status: EpisodePair["status"];
  object_key: string;
  a_episode: number | null;
  b_episode: number | null;
  a_action: string | null;
  b_action: string | null;
  a_outcome: string | null;
  b_outcome: string | null;
  a_annotation_status: string | null;
  b_annotation_status: string | null;
  a_visibility: string | null;
  b_visibility: string | null;
  a_object_id: string | null;
  b_object_id: string | null;
  a_participant_ids: string | null;
  b_participant_ids: string | null;
  a_giver_id: string | null;
  b_giver_id: string | null;
  a_receiver_id: string | null;
  b_receiver_id: string | null;
  a_target_field: string | null;
  b_target_field: string | null;
  a_target_time_s: number | null;
  b_target_time_s: number | null;
  a_target_frame: number | null;
  b_target_frame: number | null;
  target_diff_frames: number | null;
  a_contact_frame: number | null;
  b_contact_frame: number | null;
  contact_diff_frames: number | null;
  a_receiver_contact_frame: number | null;
  b_receiver_contact_frame: number | null;
  receiver_contact_diff_frames: number | null;
  a_completion_frame: number | null;
  b_completion_frame: number | null;
  completion_diff_frames: number | null;
  disagreements: string;
}

export function pairRow(pair: EpisodePair, index: number): PairRow {
  const side = (view: EpisodeView | null) => ({
    episode: view?.episode ?? null,
    action: view?.annotation.action ?? null,
    outcome: view?.annotation.outcome ?? null,
    status: view?.annotation.annotation_status ?? null,
    visibility: view?.annotation.visibility ?? null,
    object: view?.annotation.object_id ?? null,
    participants: view ? (view.annotation.participant_ids ?? []).join(";") : null,
    giver: view?.annotation.giver_id ?? null,
    receiver: view?.annotation.receiver_id ?? null,
    targetField: view?.targetField ?? null,
    targetTime: view?.targetTime ?? null,
    targetFrame: view?.targetFrame ?? null,
    frames: view?.frames ?? emptyDiffs(),
  });
  const a = side(pair.a);
  const b = side(pair.b);
  return {
    pair: index + 1,
    status: pair.status,
    object_key: (pair.a ?? pair.b)?.objectKey ?? "",
    a_episode: a.episode,
    b_episode: b.episode,
    a_action: a.action,
    b_action: b.action,
    a_outcome: a.outcome,
    b_outcome: b.outcome,
    a_annotation_status: a.status,
    b_annotation_status: b.status,
    a_visibility: a.visibility,
    b_visibility: b.visibility,
    a_object_id: a.object,
    b_object_id: b.object,
    a_participant_ids: a.participants,
    b_participant_ids: b.participants,
    a_giver_id: a.giver,
    b_giver_id: b.giver,
    a_receiver_id: a.receiver,
    b_receiver_id: b.receiver,
    a_target_field: a.targetField,
    b_target_field: b.targetField,
    a_target_time_s: a.targetTime,
    b_target_time_s: b.targetTime,
    a_target_frame: a.targetFrame,
    b_target_frame: b.targetFrame,
    target_diff_frames: pair.targetDiffFrames,
    a_contact_frame: a.frames.contact_time,
    b_contact_frame: b.frames.contact_time,
    contact_diff_frames: pair.diffFrames.contact_time,
    a_receiver_contact_frame: a.frames.receiver_contact_time,
    b_receiver_contact_frame: b.frames.receiver_contact_time,
    receiver_contact_diff_frames: pair.diffFrames.receiver_contact_time,
    a_completion_frame: a.frames.completion_time,
    b_completion_frame: b.frames.completion_time,
    completion_diff_frames: pair.diffFrames.completion_time,
    disagreements: pair.disagreements.join(";"),
  };
}

function sourceRecord(source: LabelSource) {
  return {
    file_name: source.name,
    sha256: source.sha256,
    source_video_id: source.file.source_video_id,
    session_id: source.file.session_id,
    annotations: source.file.annotations.length,
    validation_errors: source.validationErrors,
    validation_warnings: source.validationWarnings,
  };
}

function statsRecord(stats: FrameDiffStats) {
  return {
    count: stats.count,
    within_tolerance: stats.withinTolerance,
    mean_abs_frames: stats.meanAbs,
    median_abs_frames: stats.medianAbs,
    max_abs_frames: stats.maxAbs,
  };
}

export function comparisonRecord(
  a: LabelSource,
  b: LabelSource,
  options: CompareOptions,
  context: ComparisonContext,
  result: Extract<ComparisonResult, { ok: true }>
) {
  const { summary } = result;
  return {
    format: COMPARISON_FORMAT,
    created_at: context.createdAt.toISOString(),
    reviewer: context.reviewer.trim() || null,
    source_video_id: a.file.source_video_id,
    labels: { a: sourceRecord(a), b: sourceRecord(b) },
    settings: {
      fps: options.fps,
      fps_source: context.fpsSource,
      job_id: context.jobId,
      identity: options.identity,
      max_pair_gap_s: options.maxPairGapS,
      tolerance_frames: options.toleranceFrames,
      frame_rule: "frame = round(time_s * fps); differences are B minus A",
      handover_target: "receiver_contact_time",
    },
    summary: {
      episodes_a: summary.episodesA,
      episodes_b: summary.episodesB,
      matched: summary.matched,
      only_a: summary.onlyA,
      only_b: summary.onlyB,
      action_disagreements: summary.actionDisagreements,
      outcome_disagreements: summary.outcomeDisagreements,
      agreed_pairs: summary.agreedPairs,
      full_agreement: summary.fullAgreement,
      target: statsRecord(summary.target),
      target_pickup: statsRecord(summary.targetByAction.pickup),
      target_handover: statsRecord(summary.targetByAction.handover),
    },
    warnings: result.warnings,
    pairs: result.pairs.map(pairRow),
  };
}

export function serializeComparisonJson(record: ReturnType<typeof comparisonRecord>): string {
  return `${JSON.stringify(record, null, 2)}\n`;
}

const CSV_COLUMNS: readonly (keyof PairRow)[] = [
  "pair", "status", "object_key", "a_episode", "b_episode",
  "a_action", "b_action", "a_outcome", "b_outcome",
  "a_annotation_status", "b_annotation_status", "a_visibility", "b_visibility",
  "a_object_id", "b_object_id", "a_participant_ids", "b_participant_ids",
  "a_giver_id", "b_giver_id", "a_receiver_id", "b_receiver_id",
  "a_target_field", "b_target_field", "a_target_time_s", "b_target_time_s",
  "a_target_frame", "b_target_frame", "target_diff_frames",
  "a_contact_frame", "b_contact_frame", "contact_diff_frames",
  "a_receiver_contact_frame", "b_receiver_contact_frame", "receiver_contact_diff_frames",
  "a_completion_frame", "b_completion_frame", "completion_diff_frames",
  "disagreements",
];

/** CSV cell: quoted when needed; text starting like a formula is prefixed with ' (as in the alert export). */
export function csvCell(value: string | number | null): string {
  if (value === null) return "";
  if (typeof value === "number") return String(value);
  const safe = /^\s*[=+\-@]/.test(value) ? `'${value}` : value;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

/** One header row and one row per pair. File-level data is in the JSON export. */
export function serializeComparisonCsv(rows: PairRow[]): string {
  const lines = [CSV_COLUMNS.join(",")];
  for (const row of rows) lines.push(CSV_COLUMNS.map((column) => csvCell(row[column])).join(","));
  return `${lines.join("\r\n")}\r\n`;
}

/** SHA-256 hex of the file's bytes (or of a text encoded as UTF-8). */
export async function sha256Hex(data: ArrayBuffer | string): Promise<string> {
  const bytes = typeof data === "string" ? new TextEncoder().encode(data) : new Uint8Array(data);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}
