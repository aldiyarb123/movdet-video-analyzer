import { afterEach, describe, expect, it, vi } from "vitest";
import { listAlerts, type ClipInfo } from "../../api/aa/alerts";
import { alertFixture } from "../../test/alertFixtures";
import { parseRoute } from "../../navigation";
import {
  checkFilters,
  filtersFromQuery,
  isoToLocalInput,
  localInputToIso,
  queryFromFilters,
  timezoneLabel,
} from "./alertFilters";
import { emptyLogText, firstIssue } from "./alertFormat";
import { forecastMomentInClip, sourceTimeAt } from "./clipTiming";

describe("filters <-> URL", () => {
  it("round-trips every contract filter through the query string", () => {
    const filters = {
      source_kind: "camera" as const, run_id: "cam7", source_id: "cam7/connection-2", action: "handover" as const,
      object_class: "backpack" as const, model_version: "v1", min_score: 0.6, confirmation: "uncertain" as const,
      clip_state: "partial" as const, since: "2026-12-10T09:00:00+05:00", until: "2026-12-10T18:00:00+05:00",
    };
    const query = queryFromFilters(filters);
    expect(filtersFromQuery(query)).toEqual(filters);
    expect(filtersFromQuery(`?${query}`)).toEqual(filters);
  });

  it("survives a reload: the route keeps the query and yields the same filters", () => {
    const query = queryFromFilters({ action: "pickup", since: "2026-12-10T09:00:00+05:00" });
    const route = parseRoute(`#/alerts?${query}`);
    expect(route).toEqual({ page: "alerts", query });
    if (route.page === "alerts") expect(filtersFromQuery(route.query)).toEqual({ action: "pickup", since: "2026-12-10T09:00:00+05:00" });
  });

  it("drops unknown or invalid values", () => {
    expect(filtersFromQuery("action=wave&source_kind=tv&min_score=abc&clip_state=lost&run_id=%20")).toEqual({});
  });
});

describe("timezones", () => {
  it("sends local input with an explicit offset and reads it back", () => {
    expect(localInputToIso("2026-12-10T09:30", 300)).toBe("2026-12-10T09:30:00+05:00");
    expect(localInputToIso("2026-12-10T09:30", -150)).toBe("2026-12-10T09:30:00-02:30");
    expect(isoToLocalInput("2026-12-10T04:30:00Z", 300)).toBe("2026-12-10T09:30");
    expect(timezoneLabel(0)).toBe("UTC+00:00");
    expect(localInputToIso("bad", 0)).toBeNull();
  });

  it("checks bounds before sending", () => {
    expect(checkFilters({ since: "2026-12-10T10:00:00+00:00", until: "2026-12-10T09:00:00+00:00" })).toEqual(["since must be before until."]);
    expect(checkFilters({ since: "2026-12-10T10:00:00" })).toEqual(["since must be a date-time with a timezone."]);
    expect(checkFilters({ min_score: 1.5 })).toEqual(["Minimum score must be between 0 and 1."]);
    expect(checkFilters({ since: "2026-12-10T09:00:00+05:00", until: "2026-12-10T09:00:00+04:00" })).toEqual([]);
  });
});

describe("routes", () => {
  it("parse alert details and job start times", () => {
    expect(parseRoute("#/alerts/a%201?action=pickup")).toEqual({ page: "alert", alertId: "a 1", query: "action=pickup" });
    expect(parseRoute("#/alerts")).toEqual({ page: "alerts", query: "" });
    expect(parseRoute("#/jobs/j1?t=12.4")).toEqual({ page: "job", jobId: "j1", startTimeS: 12.4 });
    expect(parseRoute("#/jobs/j1")).toEqual({ page: "job", jobId: "j1", startTimeS: null });
    expect(parseRoute("#/jobs/j1?t=-3")).toEqual({ page: "job", jobId: "j1", startTimeS: null });
  });
});

describe("forecast moment in the clip", () => {
  const clip = (overrides: Partial<ClipInfo> = {}): ClipInfo => ({ ...alertFixture().clip, ...overrides });

  it("opens on the first output frame that shows the forecast sample", () => {
    // Samples observed at 10.0, 10.3, 10.5 (a gap), output at 10 FPS from 10.0.
    const moment = forecastMomentInClip(
      clip({ start_s: 10, end_s: 13, fps: 10, frames: 31, sample_timestamps_s: [10, 10.3, 10.5, 11, 13] }),
      10.4
    );
    // Latest sample at or before 10.4 is 10.3 -> output frame 3.
    expect(moment.clipTimeS).toBeCloseTo(0.325);
    expect(moment).toMatchObject({ inCoverage: true, durationS: 3.1 });
    expect(moment.beforeS).toBeCloseTo(0.4);
    expect(moment.afterS).toBeCloseTo(2.6);
  });

  it("uses start_s when no samples are listed and reports partial coverage honestly", () => {
    const moment = forecastMomentInClip(clip({ start_s: 0, end_s: 6.4, fps: 10, frames: 65 }), 2.4);
    expect(moment.clipTimeS).toBeCloseTo(2.425);
    expect(moment.beforeS).toBeCloseTo(2.4); // less than the requested 3 s pre-roll
  });

  it("has no seek target outside the coverage or without a clip", () => {
    expect(forecastMomentInClip(clip({ start_s: 5, end_s: 8 }), 2.4)).toMatchObject({ clipTimeS: null, inCoverage: false });
    expect(forecastMomentInClip(clip({ start_s: null, end_s: null, fps: null, frames: 0 }), 2.4).clipTimeS).toBeNull();
  });

  it("maps a clip position back to source time", () => {
    expect(sourceTimeAt(clip({ start_s: 10, fps: 10 }), 0.35)).toBeCloseTo(10.3);
  });
});

describe("immutable first issue (AC3)", () => {
  it("refreshing an alert with later observations keeps the shown issue time, frame and score", () => {
    const before = alertFixture();
    const after = alertFixture({
      last_forecast: { ...before.last_forecast, observation_time_s: 9.9, frame_id: 99, score: 0.99 },
      forecast_count: 12,
      peak_score: 0.99,
      updated_at: "2026-12-10T12:00:00+00:00",
      confirmation: { status: "confirmed", revision: 3, reviewed_at: "2026-12-10T12:00:00+00:00", reviewer: "P2", note: null },
    });
    expect(firstIssue(after)).toEqual(firstIssue(before));
    expect(firstIssue(after)).toEqual({
      issuedAt: "2026-12-10T10:00:00+00:00", observationTimeS: 2.4, frameId: 24, score: 0.81, threshold: 0.7, horizonS: 1,
    });
  });

  it("seeking the clip changes only the playback position, not the forecast moment", () => {
    const alert = alertFixture();
    const moment = forecastMomentInClip(alert.clip, alert.forecast.observation_time_s);
    for (const position of [0, 1.7, 6.3]) {
      expect(sourceTimeAt(alert.clip, position)).not.toBeNull();
      expect(forecastMomentInClip(alert.clip, alert.forecast.observation_time_s)).toEqual(moment);
    }
    expect(alert.forecast.observation_time_s).toBe(2.4);
  });
});

describe("pagination", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("requests the next page with the same filters and the cursor", async () => {
    const page = (cursor: string | null) =>
      new Response(JSON.stringify({ schema_version: "alerts-v1", alerts: [alertFixture()], next_cursor: cursor }));
    const fetchMock = vi.fn().mockResolvedValueOnce(page("c2")).mockResolvedValueOnce(page(null));
    vi.stubGlobal("fetch", fetchMock);
    const filters = filtersFromQuery("action=pickup&since=2026-12-10T09%3A00%3A00%2B05%3A00");
    const first = await listAlerts(filters, 50);
    const second = await listAlerts(filters, 50, first.next_cursor);
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([
      "/api/alerts?action=pickup&since=2026-12-10T09%3A00%3A00%2B05%3A00&limit=50",
      "/api/alerts?action=pickup&since=2026-12-10T09%3A00%3A00%2B05%3A00&limit=50&cursor=c2",
    ]);
    expect(second.next_cursor).toBeNull();
  });
});

describe("empty log explanation (DIP-62 usability D7)", () => {
  it("says the page is right and names a missing model", () => {
    const text = emptyLogText({ filtered: false, logHasAlerts: false, modelState: "model_unavailable" });
    expect(text.title).toBe("No saved alerts");
    expect(text.lines[0]).toMatch(/right page/);
    expect(text.lines[1]).toMatch(/No trained anticipation model is installed/);
  });

  it("with a model installed points to forecasting and Save alerts", () => {
    const text = emptyLogText({ filtered: false, logHasAlerts: false, modelState: "available" });
    expect(text.lines[1]).toMatch(/A model is installed/);
  });

  it("separates an empty log from filters that exclude everything", () => {
    expect(emptyLogText({ filtered: true, logHasAlerts: true, modelState: "available" }).title).toBe("No alerts match these filters");
    const empty = emptyLogText({ filtered: true, logHasAlerts: false, modelState: "model_unavailable" });
    expect(empty.title).toBe("No saved alerts");
    expect(empty.lines[0]).toMatch(/not caused by the filters/);
  });

  it("does not guess when the model status is unknown", () => {
    const text = emptyLogText({ filtered: true, logHasAlerts: null, modelState: null });
    expect(text.lines[0]).toMatch(/could not be checked/);
    expect(text.lines[1]).toMatch(/could not be checked/);
  });
});
