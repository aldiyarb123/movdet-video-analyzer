// Minimal hash routing: "#/jobs/<id>" opens a job, "#/jobs/<id>/annotate" its
// annotation screen (DIP-50), "#/cameras/<id>" the live camera view (DIP-59),
// anything else is the upload page.
// The hash survives page reloads; the last opened job is also kept in localStorage.

import { useSyncExternalStore } from "react";

export type Route =
  | { page: "upload" }
  | { page: "job"; jobId: string }
  | { page: "annotate"; jobId: string }
  | { page: "camera"; cameraId: string };

const LAST_JOB_KEY = "motionscope.lastJobId";

export function parseRoute(hash: string): Route {
  const match = /^#\/jobs\/([^/?#]+)(\/annotate)?$/.exec(hash);
  if (match) {
    const jobId = decodeURIComponent(match[1]);
    return match[2] ? { page: "annotate", jobId } : { page: "job", jobId };
  }
  const camera = /^#\/cameras\/([^/?#]+)$/.exec(hash);
  if (camera) return { page: "camera", cameraId: decodeURIComponent(camera[1]) };
  return { page: "upload" };
}

function subscribe(callback: () => void): () => void {
  window.addEventListener("hashchange", callback);
  return () => window.removeEventListener("hashchange", callback);
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash);
  return parseRoute(hash);
}

export function openJob(jobId: string): void {
  rememberLastJob(jobId);
  window.location.hash = `#/jobs/${encodeURIComponent(jobId)}`;
}

export function openAnnotation(jobId: string): void {
  rememberLastJob(jobId);
  window.location.hash = `#/jobs/${encodeURIComponent(jobId)}/annotate`;
}

/** DIP-59: live view of a started camera session. */
export function openLiveCamera(cameraId: string): void {
  window.location.hash = `#/cameras/${encodeURIComponent(cameraId)}`;
}

export function openUpload(): void {
  window.location.hash = "#/";
}

export function rememberLastJob(jobId: string): void {
  try {
    localStorage.setItem(LAST_JOB_KEY, jobId);
  } catch {
    // Storage can be disabled; the URL hash still identifies the job.
  }
}

export function readLastJob(): string | null {
  try {
    return localStorage.getItem(LAST_JOB_KEY);
  } catch {
    return null;
  }
}
