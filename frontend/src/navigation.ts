// Minimal hash routing: "#/jobs/<id>" opens a job, anything else is the upload page.
// The hash survives page reloads; the last opened job is also kept in localStorage.

import { useSyncExternalStore } from "react";

export type Route = { page: "upload" } | { page: "job"; jobId: string };

const LAST_JOB_KEY = "motionscope.lastJobId";

export function parseRoute(hash: string): Route {
  const match = /^#\/jobs\/([^/?#]+)$/.exec(hash);
  if (match) return { page: "job", jobId: decodeURIComponent(match[1]) };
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
