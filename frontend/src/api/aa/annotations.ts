// Storage of label files per job.
//
// DIP-74 (follow-up of DIP-68): the backend store is the main copy.
//   GET /api/jobs/{job_id}/annotations — the stored label file (404 annotations_not_found if none);
//   PUT /api/jobs/{job_id}/annotations — validate and store the exported label file.
// The server validates the whole file, so unfinished work cannot be stored there.
// Edits are therefore autosaved as a local draft in this browser (localStorage),
// which is also the fallback while the server is unavailable. "Save to server"
// sends the validated file. The hand-off format is the exported JSON (labelFile.ts).

import { ApiError, isRecord, readJson, request } from "../http";
import { parseLabelFile, serializeLabelFile } from "./labelFile";
import type { LabelFile } from "./types";

/** Main store of label files. "local" remains only as draft storage and fallback. */
export const ANNOTATION_STORE = "api" as "local" | "api";

const KEY_PREFIX = "motionscope.aa.labels.";
const ANNOTATOR_KEY = "motionscope.aa.annotator";

interface StoredDraft {
  saved_at: string;
  /** True when this draft equals what was last stored on the server. */
  synced?: boolean;
  file: LabelFile;
}

export interface LocalDraft {
  file: LabelFile;
  savedAt: Date;
  synced: boolean;
}

function storageKey(jobId: string): string {
  return `${KEY_PREFIX}${jobId}`;
}

// ---- local draft ----------------------------------------------------------------------

export function loadLocalDraft(jobId: string): LocalDraft | null {
  let raw: string | null;
  try {
    raw = localStorage.getItem(storageKey(jobId));
  } catch {
    return null;
  }
  if (!raw) return null;
  try {
    const stored = JSON.parse(raw) as StoredDraft;
    return { file: stored.file, savedAt: new Date(stored.saved_at), synced: stored.synced === true };
  } catch {
    throw new Error("The saved annotation draft is corrupted and cannot be opened.");
  }
}

export function saveLocalDraft(jobId: string, file: LabelFile, synced = false): Date {
  const savedAt = new Date();
  const stored: StoredDraft = { saved_at: savedAt.toISOString(), synced, file };
  try {
    localStorage.setItem(storageKey(jobId), JSON.stringify(stored));
  } catch {
    throw new Error("The draft could not be saved: browser storage is full or disabled. Export the file.");
  }
  return savedAt;
}

export function deleteLocalDraft(jobId: string): void {
  try {
    localStorage.removeItem(storageKey(jobId));
  } catch {
    // Nothing to remove when storage is unavailable.
  }
}

// ---- server store ---------------------------------------------------------------------

function annotationsPath(jobId: string): string {
  return `/jobs/${encodeURIComponent(jobId)}/annotations`;
}

/** The label file stored for the job, or null when none is stored (404 annotations_not_found). */
export async function getServerLabelFile(jobId: string): Promise<LabelFile | null> {
  try {
    const data = await readJson(await request(annotationsPath(jobId)));
    const parsed = parseLabelFile(JSON.stringify(data));
    if (!parsed.ok) throw new ApiError("invalid_response", `The stored label file cannot be opened: ${parsed.error}`);
    return parsed.file;
  } catch (error) {
    if (error instanceof ApiError && error.status === 404 && error.code === "annotations_not_found") return null;
    throw error;
  }
}

export interface PutResult {
  annotations: number;
  reviewed: boolean;
}

/** Store the label file on the server (replaces the previous one; 422 keeps it). */
export async function putServerLabelFile(jobId: string, file: LabelFile): Promise<PutResult> {
  const response = await request(annotationsPath(jobId), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: serializeLabelFile(file),
  });
  const data = await readJson(response);
  if (!isRecord(data) || typeof data.annotations !== "number" || typeof data.reviewed !== "boolean") {
    throw new ApiError("invalid_response", "API returned an invalid annotation store response.");
  }
  return { annotations: data.annotations, reviewed: data.reviewed };
}

/** Text for a failed GET/PUT (DIP-68 status table). */
export function describeStoreError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.kind === "network") return "The API server is unavailable; the label file stays in this browser as a draft.";
    if (error.status === 404) return "Job not found on the server.";
    if (error.status === 409) return `The job is not finished: ${error.message}`;
    if (error.status === 413) return "The label file is larger than 2 MiB and was not stored.";
    if (error.status === 422 && error.code === "invalid_label_file") {
      return `The server rejected the label file; the previous server copy is kept. ${error.message}`;
    }
    return error.message;
  }
  return error instanceof Error ? error.message : "The label file could not be stored.";
}

// ---- opening a job ----------------------------------------------------------------------

export type OpenedSource = "server" | "draft" | "empty";

export interface OpenedLabelFile {
  file: LabelFile | null;
  source: OpenedSource;
  /** Local draft time when the draft was opened. */
  savedAt: Date | null;
  /** Server copy that was not opened because a newer unsaved draft exists. */
  serverFile: LabelFile | null;
  /** Why the server copy could not be read (the draft is used instead). */
  serverError: string | null;
}

/**
 * Choose what the annotation screen opens:
 * 1. an unsaved local draft (it holds work not yet on the server); the server copy is offered;
 * 2. otherwise the server copy;
 * 3. otherwise a local draft, e.g. while the server is unavailable;
 * 4. otherwise nothing (a new file).
 */
export async function openLabelFile(jobId: string): Promise<OpenedLabelFile> {
  const draft = loadLocalDraft(jobId);
  let serverFile: LabelFile | null = null;
  let serverError: string | null = null;
  try {
    serverFile = await getServerLabelFile(jobId);
  } catch (error) {
    if (error instanceof ApiError && error.kind === "http" && error.status === 404) throw error; // job not found
    serverError = describeStoreError(error);
  }
  if (draft && !draft.synced) {
    return { file: draft.file, source: "draft", savedAt: draft.savedAt, serverFile, serverError };
  }
  if (serverFile) return { file: serverFile, source: "server", savedAt: null, serverFile: null, serverError: null };
  if (draft) return { file: draft.file, source: "draft", savedAt: draft.savedAt, serverFile: null, serverError };
  return { file: null, source: "empty", savedAt: null, serverFile: null, serverError };
}

// ---- annotator name ---------------------------------------------------------------------

/** Annotator name used only for the export file name (not part of the schema). */
export function loadAnnotatorName(): string {
  try {
    return localStorage.getItem(ANNOTATOR_KEY) ?? "";
  } catch {
    return "";
  }
}

export function saveAnnotatorName(name: string): void {
  try {
    localStorage.setItem(ANNOTATOR_KEY, name);
  } catch {
    // Ignore unavailable storage; the name is only a file-name suggestion.
  }
}
