// Storage of annotation drafts per job.
//
// There is no annotation backend yet. ANNOTATION_STORE = "local" keeps one
// label file per job in this browser's localStorage; screens use only these
// functions, so a backend store can replace it without changing them.
// The hand-off format to training is the exported JSON (see labelFile.ts).

import type { LabelFile } from "./types";

// "api" is reserved for a future backend endpoint; only "local" is implemented.
type AnnotationStoreKind = "local" | "api";
const ANNOTATION_STORE = "local" as AnnotationStoreKind;

const KEY_PREFIX = "motionscope.aa.labels.";
const ANNOTATOR_KEY = "motionscope.aa.annotator";

interface StoredDraft {
  saved_at: string;
  file: LabelFile;
}

export interface SavedLabelFile {
  file: LabelFile;
  savedAt: Date;
}

function storageKey(jobId: string): string {
  return `${KEY_PREFIX}${jobId}`;
}

function requireLocal(): void {
  if (ANNOTATION_STORE !== "local") throw new Error("Only the local annotation store is available.");
}

export async function loadLabelFile(jobId: string): Promise<SavedLabelFile | null> {
  requireLocal();
  const raw = localStorage.getItem(storageKey(jobId));
  if (!raw) return null;
  try {
    const stored = JSON.parse(raw) as StoredDraft;
    return { file: stored.file, savedAt: new Date(stored.saved_at) };
  } catch {
    throw new Error("The saved annotation draft is corrupted and cannot be opened.");
  }
}

export async function saveLabelFile(jobId: string, file: LabelFile): Promise<Date> {
  requireLocal();
  const savedAt = new Date();
  const stored: StoredDraft = { saved_at: savedAt.toISOString(), file };
  try {
    localStorage.setItem(storageKey(jobId), JSON.stringify(stored));
  } catch {
    throw new Error("The draft could not be saved: browser storage is full or disabled. Export the file.");
  }
  return savedAt;
}

export async function deleteLabelFile(jobId: string): Promise<void> {
  requireLocal();
  localStorage.removeItem(storageKey(jobId));
}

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
