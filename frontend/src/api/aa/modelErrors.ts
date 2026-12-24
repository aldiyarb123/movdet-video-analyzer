// DIP-77: reviewed model errors (format "motionscope-model-errors-v1").
// The file is written by src/evaluation/aa_evidence.py (write_evidence) as
// validation-errors.json and linked to application jobs by link_cases as
// review-errors.json. There is no backend endpoint for it: the screen imports
// the file, and local review edits are exported as a file of the same format.
// Unknown fields are kept so an export never drops what the producer wrote.

export const MODEL_ERRORS_FORMAT = "motionscope-model-errors-v1";

export type ErrorKind = "missed_event" | "false_alert";
export const ERROR_KINDS: readonly ErrorKind[] = ["missed_event", "false_alert"];

export interface ErrorCase {
  kind: ErrorKind;
  source_video_id: string;
  object_track_id: number;
  person_track_ids: number[];
  action: string;
  time_s: number;
  clip_start_s: number;
  clip_end_s: number;
  clip_url: string | null;
  viewer_url: string | null;
  review_status: string;
  observed_cause: string | null;
  [extra: string]: unknown;
}

export interface ModelErrorsReport {
  format: typeof MODEL_ERRORS_FORMAT;
  run_id: string | null;
  purpose: string | null;
  split: string | null;
  operating_point: string | null;
  horizons: Record<string, ErrorCase[]>;
  [extra: string]: unknown;
}

export type ParseResult = { ok: true; report: ModelErrorsReport } | { ok: false; errors: string[] };

type Json = Record<string, unknown>;

function isObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const isTrackId = (value: unknown): value is number => isNumber(value) && Number.isInteger(value);
const nullableString = (value: unknown) => value === null || typeof value === "string";

/** Same-origin path only (as link_cases writes it), so an imported file cannot load or open another site. */
export function isLocalPath(value: string): boolean {
  return value.startsWith("/") && !value.startsWith("//") && !value.includes("\\");
}

function isViewerLink(value: string): boolean {
  return value.startsWith("#/") || (value.startsWith("/#/") && isLocalPath(value));
}

function checkCase(raw: unknown, path: string, errors: string[]): ErrorCase | null {
  if (!isObject(raw)) {
    errors.push(`${path} must be an object.`);
    return null;
  }
  const before = errors.length;
  const need = (ok: boolean, field: string, expected: string) => {
    if (!ok) errors.push(`${path}.${field} must be ${expected}.`);
  };
  need(raw.kind === "missed_event" || raw.kind === "false_alert", "kind", '"missed_event" or "false_alert"');
  need(typeof raw.source_video_id === "string" && raw.source_video_id !== "", "source_video_id", "a non-empty string");
  need(isTrackId(raw.object_track_id), "object_track_id", "an integer track ID");
  need(Array.isArray(raw.person_track_ids) && raw.person_track_ids.every(isTrackId), "person_track_ids", "a list of integer track IDs");
  need(typeof raw.action === "string" && raw.action !== "", "action", "a non-empty string");
  for (const field of ["time_s", "clip_start_s", "clip_end_s"]) {
    need(isNumber(raw[field]) && (raw[field] as number) >= 0, field, "a non-negative number of seconds");
  }
  need(nullableString(raw.clip_url) && (raw.clip_url === null || isLocalPath(raw.clip_url as string)), "clip_url",
    'null or a same-origin path such as "/api/jobs/<id>/video#t=2.000,6.000"');
  need(nullableString(raw.viewer_url) && (raw.viewer_url === null || isViewerLink(raw.viewer_url as string)), "viewer_url",
    'null or an application link such as "/#/jobs/<id>?t=4.000"');
  need(typeof raw.review_status === "string" && raw.review_status !== "", "review_status", "a non-empty string");
  need(nullableString(raw.observed_cause), "observed_cause", "a string or null");
  if (errors.length > before) return null;

  const c = raw as unknown as ErrorCase;
  if (!(c.clip_start_s <= c.time_s && c.time_s <= c.clip_end_s && c.clip_start_s < c.clip_end_s)) {
    errors.push(`${path}: expected clip_start_s ≤ time_s ≤ clip_end_s with a non-empty interval.`);
    return null;
  }
  return { ...c, person_track_ids: [...c.person_track_ids] };
}

/** Reads review-errors.json / validation-errors.json; every problem is reported with its path. */
export function parseModelErrors(text: string): ParseResult {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch (err) {
    return { ok: false, errors: [`The file is not valid JSON: ${err instanceof Error ? err.message : String(err)}`] };
  }
  if (!isObject(data)) return { ok: false, errors: ["The file must contain a JSON object."] };
  if (data.format !== MODEL_ERRORS_FORMAT) {
    const found = typeof data.format === "string" ? `"${data.format}"` : "missing";
    return {
      ok: false,
      errors: [`Unsupported file: format is ${found}, expected "${MODEL_ERRORS_FORMAT}" (validation-errors.json or review-errors.json).`],
    };
  }
  const errors: string[] = [];
  for (const field of ["run_id", "purpose", "split", "operating_point"]) {
    if (field in data && !nullableString(data[field])) errors.push(`${field} must be a string.`);
  }
  if (!isObject(data.horizons)) {
    errors.push("horizons must be an object mapping each horizon (seconds) to a list of cases.");
    return { ok: false, errors };
  }
  const horizons: Record<string, ErrorCase[]> = {};
  for (const [key, list] of Object.entries(data.horizons)) {
    if (!Number.isFinite(Number(key)) || key.trim() === "") errors.push(`horizons["${key}"]: the key must be a horizon in seconds.`);
    if (!Array.isArray(list)) {
      errors.push(`horizons["${key}"] must be a list of cases.`);
      continue;
    }
    horizons[key] = list
      .map((item, index) => checkCase(item, `horizons["${key}"][${index}]`, errors))
      .filter((item): item is ErrorCase => item !== null);
  }
  if (errors.length > 0) return { ok: false, errors };
  const str = (value: unknown) => (typeof value === "string" ? value : null);
  return {
    ok: true,
    report: {
      ...data,
      format: MODEL_ERRORS_FORMAT,
      run_id: str(data.run_id),
      purpose: str(data.purpose),
      split: str(data.split),
      operating_point: str(data.operating_point),
      horizons,
    },
  };
}

/** Horizon keys in numeric order ("0.5", "1", "2"). */
export function horizonKeys(report: ModelErrorsReport): string[] {
  return Object.keys(report.horizons).sort((a, b) => Number(a) - Number(b));
}

export function countKinds(cases: readonly ErrorCase[]): Record<ErrorKind, number> {
  return {
    missed_event: cases.filter((c) => c.kind === "missed_event").length,
    false_alert: cases.filter((c) => c.kind === "false_alert").length,
  };
}

export interface ErrorFilters {
  kind: ErrorKind | "";
  action: string;
  source: string;
}

export const NO_FILTERS: ErrorFilters = { kind: "", action: "", source: "" };

/** Values present in the file, for the filter menus. */
export function filterOptions(report: ModelErrorsReport): { actions: string[]; sources: string[] } {
  const all = Object.values(report.horizons).flat();
  const unique = (values: string[]) => [...new Set(values)].sort();
  return { actions: unique(all.map((c) => c.action)), sources: unique(all.map((c) => c.source_video_id)) };
}

/** Cases with their index in the file, so edits stay bound to the original case. */
export function filterCases(cases: readonly ErrorCase[], filters: ErrorFilters): { index: number; item: ErrorCase }[] {
  return cases
    .map((item, index) => ({ index, item }))
    .filter(
      ({ item }) =>
        (!filters.kind || item.kind === filters.kind) &&
        (!filters.action || item.action === filters.action) &&
        (!filters.source || item.source_video_id === filters.source)
    );
}

export interface CaseEdit {
  review_status: string;
  observed_cause: string | null;
}

export const editKey = (horizon: string, index: number) => `${horizon}#${index}`;

export function applyEdits(report: ModelErrorsReport, edits: Readonly<Record<string, CaseEdit>>): ModelErrorsReport {
  const horizons: Record<string, ErrorCase[]> = {};
  for (const [key, cases] of Object.entries(report.horizons)) {
    horizons[key] = cases.map((item, index) => {
      const edit = edits[editKey(key, index)];
      return edit ? { ...item, review_status: edit.review_status, observed_cause: edit.observed_cause } : item;
    });
  }
  return { ...report, horizons };
}

/** Same layout as the Python writer (indent 2, trailing newline). */
export function serializeModelErrors(report: ModelErrorsReport): string {
  return JSON.stringify(report, null, 2) + "\n";
}

/** A free-text cause field: blank means unknown (null), never an invented cause. */
export function causeFromInput(text: string): string | null {
  const trimmed = text.trim();
  return trimmed === "" ? null : trimmed;
}

export function describeCause(cause: string | null): string {
  return cause ?? "Cause unknown";
}

export interface ClipSource {
  /** Video URL without the media fragment. */
  src: string;
  startS: number;
  endS: number;
}

/** "/api/jobs/<id>/video#t=2.000,6.000" → playable source and interval; the case interval is the fallback. */
export function parseClipUrl(item: ErrorCase): ClipSource | null {
  if (item.clip_url === null) return null;
  const hash = item.clip_url.indexOf("#");
  const src = hash === -1 ? item.clip_url : item.clip_url.slice(0, hash);
  let startS = item.clip_start_s;
  let endS = item.clip_end_s;
  const fragment = hash === -1 ? null : /(?:^|&)t=([0-9.]*)(?:,([0-9.]+))?/.exec(item.clip_url.slice(hash + 1));
  if (fragment) {
    const a = fragment[1] === "" ? 0 : Number(fragment[1]);
    const b = fragment[2] === undefined ? NaN : Number(fragment[2]);
    if (Number.isFinite(a)) startS = a;
    if (Number.isFinite(b)) endS = b;
  }
  if (!(endS > startS)) endS = item.clip_end_s > startS ? item.clip_end_s : startS + 1;
  return { src, startS, endS };
}

export type ClipProbe = { kind: "ok" } | { kind: "http"; status: number } | { kind: "network"; message: string };

export type ClipState =
  | { kind: "missing"; reason: string }
  | { kind: "checking" }
  | { kind: "error"; reason: string }
  | { kind: "playable"; clip: ClipSource };

/** Evidence state of one case from its URL, the server check and the media element's own error. */
export function clipState(item: ErrorCase, probe: ClipProbe | null, mediaError: string | null): ClipState {
  const clip = parseClipUrl(item);
  if (!clip) {
    return {
      kind: "missing",
      reason: `clip_url is null: no application job is linked to source ${item.source_video_id} (see link_cases in DIP-70/71).`,
    };
  }
  if (!probe) return { kind: "checking" };
  if (probe.kind === "network") return { kind: "error", reason: `The API server is not reachable (${probe.message}).` };
  if (probe.kind === "http") {
    if (probe.status === 404) {
      return { kind: "missing", reason: "The linked video was not found on the server (HTTP 404). The job may be deleted or mapped to the wrong source." };
    }
    return { kind: "missing", reason: `The server refused the linked video (HTTP ${probe.status}).` };
  }
  if (mediaError) return { kind: "missing", reason: `The video cannot be played: ${mediaError}` };
  return { kind: "playable", clip };
}

/** Requests one byte of the video: enough to tell 404 from a playable file without downloading it. */
export async function probeClip(src: string, signal?: AbortSignal): Promise<ClipProbe> {
  try {
    const response = await fetch(src, { headers: { Range: "bytes=0-0" }, signal });
    void response.body?.cancel().catch(() => undefined);
    return response.ok ? { kind: "ok" } : { kind: "http", status: response.status };
  } catch (err) {
    if (signal?.aborted) throw err;
    return { kind: "network", message: err instanceof Error ? err.message : String(err) };
  }
}

export function exportFileNameFor(original: string): string {
  const stem = original.replace(/\.json$/i, "");
  return `${stem.endsWith("-reviewed") ? stem : `${stem}-reviewed`}.json`;
}
