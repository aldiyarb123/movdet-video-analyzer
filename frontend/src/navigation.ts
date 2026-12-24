// Minimal hash routing: "#/jobs/<id>" opens a job, "#/jobs/<id>/annotate" its
// annotation screen (DIP-50), "#/cameras/<id>" the live camera view (DIP-59),
// "#/alerts?<filters>" the alert log and "#/alerts/<id>?<filters>" one alert
// (DIP-62); anything else is the upload page. "#/jobs/<id>?t=<seconds>" opens a
// job at a source time (used by the alert log for file alerts).
// "#/compare" compares two independent label files (DIP-76); "#/compare?job=<id>"
// takes the frame rate and video from that job.
// "#/study" is the DIP-75 search-time study (facilitator setup, runs, results).
// "#/errors" reviews missed events and false alerts from an imported error file (DIP-77).
// "#/recent" is the upload page scrolled to the list of processed videos (DIP-62 usability fix).
// The hash survives page reloads; the last opened job is also kept in localStorage.

import { useSyncExternalStore } from "react";

export type Route =
  | { page: "upload"; recent?: true }
  | { page: "job"; jobId: string; startTimeS: number | null }
  | { page: "annotate"; jobId: string }
  | { page: "camera"; cameraId: string }
  | { page: "alerts"; query: string }
  | { page: "alert"; alertId: string; query: string }
  | { page: "compare"; jobId: string | null }
  | { page: "study" }
  | { page: "errors" };

const LAST_JOB_KEY = "motionscope.lastJobId";

export function parseRoute(hash: string): Route {
  const split = hash.indexOf("?");
  const path = split === -1 ? hash : hash.slice(0, split);
  const query = split === -1 ? "" : hash.slice(split + 1);
  const match = /^#\/jobs\/([^/?#]+)(\/annotate)?$/.exec(path);
  if (match) {
    const jobId = decodeURIComponent(match[1]);
    if (match[2]) return { page: "annotate", jobId };
    const raw = new URLSearchParams(query).get("t");
    const t = raw === null ? NaN : Number(raw);
    return { page: "job", jobId, startTimeS: Number.isFinite(t) && t >= 0 ? t : null };
  }
  const camera = /^#\/cameras\/([^/?#]+)$/.exec(path);
  if (camera) return { page: "camera", cameraId: decodeURIComponent(camera[1]) };
  if (path === "#/alerts") return { page: "alerts", query };
  if (path === "#/compare") return { page: "compare", jobId: new URLSearchParams(query).get("job") || null };
  if (path === "#/study") return { page: "study" };
  if (path === "#/errors") return { page: "errors" };
  if (path === "#/recent") return { page: "upload", recent: true };
  const alert = /^#\/alerts\/([^/?#]+)$/.exec(path);
  if (alert) return { page: "alert", alertId: decodeURIComponent(alert[1]), query };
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

/** DIP-62: open a job at a source time (seconds). */
export function openJobAt(jobId: string, seconds: number): void {
  rememberLastJob(jobId);
  window.location.hash = `#/jobs/${encodeURIComponent(jobId)}?t=${seconds}`;
}

/** DIP-62: alert log with filters as a query string (without "?"). */
export function openAlertLog(query = ""): void {
  window.location.hash = query ? `#/alerts?${query}` : "#/alerts";
}

/** DIP-62: one alert; the log filters are kept for "back". */
export function openAlert(alertId: string, query = ""): void {
  window.location.hash = `#/alerts/${encodeURIComponent(alertId)}${query ? `?${query}` : ""}`;
}

/** DIP-76: comparison of two independent label files, optionally with a job's video and FPS. */
export function openComparison(jobId: string | null = null): void {
  window.location.hash = jobId ? `#/compare?job=${encodeURIComponent(jobId)}` : "#/compare";
}

/** DIP-75: search-time study. */
export function openStudy(): void {
  window.location.hash = "#/study";
}

/** DIP-77: review of missed events and false alerts. */
export function openErrorReview(): void {
  window.location.hash = "#/errors";
}

/** DIP-62 usability fix (D1): the list of processed videos on the upload page. */
export function openRecentAnalyses(): void {
  window.location.hash = "#/recent";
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
