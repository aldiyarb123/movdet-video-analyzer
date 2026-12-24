// DIP-77: synthetic fixture in the layout written by src/evaluation/aa_evidence.py
// (write_evidence + link_cases). It is not Aldiyar's reviewed error list.
import { afterEach, describe, expect, it, vi } from "vitest";
import { parseRoute } from "../../navigation";
import {
  applyEdits,
  causeFromInput,
  clipState,
  countKinds,
  describeCause,
  editKey,
  exportFileNameFor,
  filterCases,
  filterOptions,
  horizonKeys,
  parseClipUrl,
  parseModelErrors,
  probeClip,
  serializeModelErrors,
  type ErrorCase,
  type ModelErrorsReport,
} from "./modelErrors";

const falseAlert = {
  kind: "false_alert",
  source_video_id: "take",
  object_track_id: 9,
  person_track_ids: [1],
  action: "pickup",
  time_s: 2.0,
  clip_start_s: 0.0,
  clip_end_s: 4.0,
  clip_url: "/api/jobs/job1/video#t=0.000,4.000",
  viewer_url: "/#/jobs/job1?t=2.000",
  review_status: "needs_review",
  observed_cause: null,
};
const missed = {
  ...falseAlert,
  kind: "missed_event",
  object_track_id: 3,
  time_s: 4.0,
  clip_start_s: 2.0,
  clip_end_s: 6.0,
  clip_url: "/api/jobs/job1/video#t=2.000,6.000",
  viewer_url: "/#/jobs/job1?t=4.000",
  observed_cause: "obscured wrist",
};
const unlinked = {
  ...falseAlert,
  source_video_id: "other",
  action: "handover",
  person_track_ids: [4, 5],
  clip_url: null,
  viewer_url: null,
};

function file(horizons: Record<string, unknown>, extra: Record<string, unknown> = {}) {
  return JSON.stringify({
    format: "motionscope-model-errors-v1",
    run_id: "run-1",
    purpose: "fixture",
    split: "val",
    operating_point: "GRU artifact's per-action thresholds",
    horizons,
    ...extra,
  });
}

function parsed(text: string): ModelErrorsReport {
  const result = parseModelErrors(text);
  if (!result.ok) throw new Error(result.errors.join("\n"));
  return result.report;
}

describe("parseModelErrors", () => {
  it("reads the producer layout and keeps unknown fields", () => {
    const report = parsed(file({ "2": [unlinked], "1": [falseAlert, { ...missed, reviewer_note: "x" }] }, { extra: 1 }));
    expect(horizonKeys(report)).toEqual(["1", "2"]);
    expect(report.run_id).toBe("run-1");
    expect(report.extra).toBe(1);
    expect(report.horizons["1"][1].reviewer_note).toBe("x");
    expect(countKinds(report.horizons["1"])).toEqual({ missed_event: 1, false_alert: 1 });
    expect(filterOptions(report)).toEqual({ actions: ["handover", "pickup"], sources: ["other", "take"] });
  });

  it("rejects invalid JSON, a different format and missing horizons", () => {
    const notJson = parseModelErrors("{");
    expect(notJson.ok).toBe(false);
    expect(!notJson.ok && notJson.errors[0]).toMatch(/not valid JSON/);
    const wrong = parseModelErrors(JSON.stringify({ format: "motionscope-labels-v1", horizons: {} }));
    expect(!wrong.ok && wrong.errors[0]).toMatch(/format is "motionscope-labels-v1"/);
    const array = parseModelErrors("[]");
    expect(!array.ok && array.errors[0]).toMatch(/JSON object/);
    const noHorizons = parseModelErrors(JSON.stringify({ format: "motionscope-model-errors-v1" }));
    expect(!noHorizons.ok && noHorizons.errors[0]).toMatch(/horizons must be an object/);
  });

  it("names the path of every invalid case field", () => {
    const result = parseModelErrors(
      file({
        "1": [
          { ...falseAlert, kind: "late_alert", object_track_id: "9" },
          { ...missed, person_track_ids: [1.5], observed_cause: 3 },
          { ...missed, time_s: 9 },
        ],
        x: "nope",
      })
    );
    expect(result.ok).toBe(false);
    const errors = result.ok ? [] : result.errors;
    expect(errors).toContain('horizons["1"][0].kind must be "missed_event" or "false_alert".');
    expect(errors).toContain('horizons["1"][0].object_track_id must be an integer track ID.');
    expect(errors).toContain('horizons["1"][1].person_track_ids must be a list of integer track IDs.');
    expect(errors).toContain('horizons["1"][1].observed_cause must be a string or null.');
    expect(errors.some((e) => e.startsWith('horizons["1"][2]: expected clip_start_s ≤ time_s ≤ clip_end_s'))).toBe(true);
    expect(errors).toContain('horizons["x"]: the key must be a horizon in seconds.');
    expect(errors).toContain('horizons["x"] must be a list of cases.');
  });

  it("accepts only same-origin clip and viewer links", () => {
    const external = parseModelErrors(file({ "1": [{ ...falseAlert, clip_url: "https://example.org/v.mp4" }] }));
    expect(!external.ok && external.errors[0]).toMatch(/clip_url must be null or a same-origin path/);
    const protocolRelative = parseModelErrors(file({ "1": [{ ...falseAlert, clip_url: "//example.org/v.mp4" }] }));
    expect(protocolRelative.ok).toBe(false);
    const script = parseModelErrors(file({ "1": [{ ...falseAlert, viewer_url: "javascript:alert(1)" }] }));
    expect(!script.ok && script.errors[0]).toMatch(/viewer_url must be null or an application link/);
  });
});

describe("empty lists", () => {
  it("an empty horizon map and an empty horizon are valid", () => {
    expect(horizonKeys(parsed(file({})))).toEqual([]);
    const report = parsed(file({ "1": [] }));
    expect(report.horizons["1"]).toEqual([]);
    expect(countKinds(report.horizons["1"])).toEqual({ missed_event: 0, false_alert: 0 });
    expect(filterCases(report.horizons["1"], { kind: "", action: "", source: "" })).toEqual([]);
  });
});

describe("filters", () => {
  const report = parsed(file({ "1": [falseAlert, missed, unlinked] }));
  const cases = report.horizons["1"];
  it("filters by kind, action and source and keeps file indices", () => {
    expect(filterCases(cases, { kind: "missed_event", action: "", source: "" }).map((c) => c.index)).toEqual([1]);
    expect(filterCases(cases, { kind: "", action: "handover", source: "" }).map((c) => c.index)).toEqual([2]);
    expect(filterCases(cases, { kind: "false_alert", action: "", source: "take" }).map((c) => c.index)).toEqual([0]);
    expect(filterCases(cases, { kind: "missed_event", action: "handover", source: "" })).toEqual([]);
  });
});

describe("cause and review edits", () => {
  it("shows a null cause as unknown and never invents one", () => {
    expect(describeCause(null)).toBe("Cause unknown");
    expect(describeCause("broken track identity")).toBe("broken track identity");
    expect(causeFromInput("   ")).toBeNull();
    expect(causeFromInput(" quick motion ")).toBe("quick motion");
  });

  it("exports the same format with only status and cause changed", () => {
    const text = file({ "1": [falseAlert, missed] }, { extra: { kept: true } });
    const report = parsed(text);
    const edited = applyEdits(report, {
      [editKey("1", 0)]: { review_status: "reviewed", observed_cause: "obscured wrist" },
    });
    const out = JSON.parse(serializeModelErrors(edited));
    const original = JSON.parse(text);
    expect(out.horizons["1"][0]).toEqual({ ...original.horizons["1"][0], review_status: "reviewed", observed_cause: "obscured wrist" });
    expect(out.horizons["1"][1]).toEqual(original.horizons["1"][1]);
    expect({ ...out, horizons: null }).toEqual({ ...original, horizons: null });
    expect(parseModelErrors(serializeModelErrors(edited)).ok).toBe(true);
    expect(report.horizons["1"][0].review_status).toBe("needs_review");
  });

  it("names the export after the imported file", () => {
    expect(exportFileNameFor("review-errors.json")).toBe("review-errors-reviewed.json");
    expect(exportFileNameFor("review-errors-reviewed.json")).toBe("review-errors-reviewed.json");
  });
});

describe("clip evidence", () => {
  const report = parsed(file({ "1": [falseAlert, missed, unlinked] }));
  const [alertCase, missCase, noJob] = report.horizons["1"] as ErrorCase[];

  it("reads the interval from the clip URL fragment", () => {
    expect(parseClipUrl(missCase)).toEqual({ src: "/api/jobs/job1/video", startS: 2, endS: 6 });
    expect(parseClipUrl({ ...missCase, clip_url: "/api/jobs/job1/video" })).toEqual({ src: "/api/jobs/job1/video", startS: 2, endS: 6 });
    expect(parseClipUrl(noJob)).toBeNull();
  });

  it("is playable when the server returns the video", () => {
    expect(clipState(alertCase, null, null)).toEqual({ kind: "checking" });
    expect(clipState(alertCase, { kind: "ok" }, null)).toEqual({
      kind: "playable",
      clip: { src: "/api/jobs/job1/video", startS: 0, endS: 4 },
    });
  });

  it("reports missing evidence with its reason", () => {
    const nullUrl = clipState(noJob, null, null);
    expect(nullUrl.kind).toBe("missing");
    expect(nullUrl.kind === "missing" && nullUrl.reason).toMatch(/clip_url is null.*source other/);
    const notFound = clipState(missCase, { kind: "http", status: 404 }, null);
    expect(notFound.kind === "missing" && notFound.reason).toMatch(/not found on the server \(HTTP 404\)/);
    const refused = clipState(missCase, { kind: "http", status: 500 }, null);
    expect(refused.kind === "missing" && refused.reason).toMatch(/HTTP 500/);
    const undecodable = clipState(missCase, { kind: "ok" }, "the browser could not decode the video.");
    expect(undecodable.kind === "missing" && undecodable.reason).toMatch(/cannot be played/);
    expect(clipState(missCase, { kind: "network", message: "Failed to fetch" }, null).kind).toBe("error");
  });
});

describe("probeClip", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("asks for one byte and maps the response", async () => {
    const fetchMock = vi.fn(async () => new Response("x", { status: 206 }));
    vi.stubGlobal("fetch", fetchMock);
    expect(await probeClip("/api/jobs/job1/video")).toEqual({ kind: "ok" });
    expect(fetchMock).toHaveBeenCalledWith("/api/jobs/job1/video", expect.objectContaining({ headers: { Range: "bytes=0-0" } }));

    vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 404 })));
    expect(await probeClip("/api/jobs/gone/video")).toEqual({ kind: "http", status: 404 });

    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    expect(await probeClip("/api/jobs/job1/video")).toEqual({ kind: "network", message: "Failed to fetch" });
  });
});

describe("route", () => {
  it("opens the error review", () => {
    expect(parseRoute("#/errors")).toEqual({ page: "errors" });
  });
});
