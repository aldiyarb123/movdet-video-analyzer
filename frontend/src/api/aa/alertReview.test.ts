import { afterEach, describe, expect, it, vi } from "vitest";
import { alertFixture, jsonResponse } from "../../test/alertFixtures";
import { ApiError } from "../http";
import {
  REVIEW_CONFLICT,
  countCsvRecords,
  describeAlertError,
  exportAllAlerts,
  isValidAlert,
  mergeCsvPages,
  mergeJsonPages,
  probeClip,
  updateConfirmation,
} from "./alerts";

afterEach(() => vi.unstubAllGlobals());

function stubFetch(...responses: Response[]) {
  const fetchMock = vi.fn();
  for (const response of responses) fetchMock.mockResolvedValueOnce(response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("fixtures", () => {
  it("validate against alert.schema.json", () => {
    expect(isValidAlert(alertFixture())).toBe(true);
  });
});

describe("manual review", () => {
  it("sends the expected revision and returns the updated alert", async () => {
    const reviewed = alertFixture({
      confirmation: { status: "confirmed", revision: 1, reviewed_at: "2026-12-10T11:00:00+00:00", reviewer: "P1", note: "ok" },
    });
    const fetchMock = stubFetch(jsonResponse(reviewed));
    const result = await updateConfirmation("a1", { status: "confirmed", expected_revision: 0, reviewer: "P1", note: "ok" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/alerts/a1/confirmation");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body)).toEqual({ status: "confirmed", expected_revision: 0, reviewer: "P1", note: "ok" });
    expect(result.confirmation.revision).toBe(1);
  });

  it("reports a stale revision as confirmation_revision_conflict", async () => {
    stubFetch(jsonResponse({ detail: { code: REVIEW_CONFLICT } }, 409));
    const error = await updateConfirmation("a1", { status: "rejected", expected_revision: 0, reviewer: "P1", note: "" }).catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe(REVIEW_CONFLICT);
    expect(describeAlertError(error)).toMatch(/changed elsewhere/);
  });
});

describe("clip states", () => {
  it("202: pending/encoding with a 1 s retry", async () => {
    stubFetch(jsonResponse({ detail: { code: "clip_pending", state: "encoding" } }, 202, { "Retry-After": "1" }));
    expect(await probeClip("a1")).toEqual({ kind: "pending", state: "encoding", retryAfterS: 1 });
  });

  it("200/206: ready or partial from X-Clip-Completeness, requesting one byte", async () => {
    const fetchMock = stubFetch(
      new Response("x", { status: 206, headers: { "X-Clip-Completeness": "partial" } }),
      new Response("x", { status: 200, headers: { "X-Clip-Completeness": "ready" } })
    );
    expect(await probeClip("a1")).toEqual({ kind: "playable", completeness: "partial" });
    expect(await probeClip("a1")).toEqual({ kind: "playable", completeness: "ready" });
    expect(fetchMock.mock.calls[0][1].headers).toEqual({ Range: "bytes=0-0" });
  });

  it("409: disabled, failed or interrupted with the code", async () => {
    stubFetch(
      jsonResponse({ detail: { code: "clip_disabled", state: "disabled" } }, 409),
      jsonResponse({ detail: { code: "clip_interrupted", state: "interrupted" } }, 409)
    );
    expect(await probeClip("a1")).toEqual({ kind: "unavailable", state: "disabled", code: "clip_disabled" });
    expect(await probeClip("a1")).toEqual({ kind: "unavailable", state: "interrupted", code: "clip_interrupted" });
  });

  it("404: a missing clip is a state; a missing alert is an error", async () => {
    stubFetch(jsonResponse({ detail: { code: "clip_missing" } }, 404), jsonResponse({ detail: "Alert not found." }, 404));
    expect(await probeClip("a1")).toEqual({ kind: "unavailable", state: "missing", code: "clip_missing" });
    await expect(probeClip("nope")).rejects.toMatchObject({ status: 404 });
  });
});

describe("exports", () => {
  const csvPage = (rows: string[]) => `schema_version,id,note\r\n${rows.join("")}`;

  it("counts CSV records with quoted line breaks", () => {
    expect(countCsvRecords(csvPage(['alerts-v1,a1,"two\r\nlines"\r\n', "alerts-v1,a2,x\r\n"]))).toBe(2);
    expect(countCsvRecords("schema_version,id\r\n")).toBe(0);
  });

  it("merges CSV pages with one header and JSON pages into one envelope", () => {
    expect(mergeCsvPages([csvPage(["alerts-v1,a1,x\r\n"]), csvPage(["alerts-v1,a2,y\r\n"])])).toBe(
      "schema_version,id,note\r\nalerts-v1,a1,x\r\nalerts-v1,a2,y\r\n"
    );
    const page = (id: string) => JSON.stringify({ schema_version: "alerts-v1", alerts: [alertFixture({ id })], next_cursor: null });
    const merged = JSON.parse(mergeJsonPages([page("a1"), page("a2")]));
    expect(merged.schema_version).toBe("alerts-v1");
    expect(merged.alerts.map((a: { id: string }) => a.id)).toEqual(["a1", "a2"]);
    expect(merged.next_cursor).toBeNull();
  });

  it("follows X-Next-Cursor with unchanged filters and reports progress", async () => {
    const fetchMock = stubFetch(
      new Response(csvPage(["alerts-v1,a1,x\r\n"]), { headers: { "X-Next-Cursor": "c2" } }),
      new Response(csvPage(["alerts-v1,a2,y\r\n"]), { headers: { "X-Next-Cursor": "" } })
    );
    const progress: number[] = [];
    const result = await exportAllAlerts("csv", { action: "pickup" }, (p) => progress.push(p.pages));
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([
      "/api/alerts/export.csv?action=pickup&limit=100",
      "/api/alerts/export.csv?action=pickup&limit=100&cursor=c2",
    ]);
    expect(progress).toEqual([1, 2]);
    expect(result).toMatchObject({ pages: 2, alerts: 2, truncated: false });
  });

  it("stops at the page limit and marks the export truncated", async () => {
    const page = () => new Response(JSON.stringify({ schema_version: "alerts-v1", alerts: [alertFixture()], next_cursor: "more" }));
    stubFetch(page(), page(), page());
    const result = await exportAllAlerts("json", {}, () => undefined, undefined, 2);
    expect(result).toMatchObject({ pages: 2, alerts: 2, truncated: true });
  });

  it("can be cancelled between pages", async () => {
    const controller = new AbortController();
    stubFetch(new Response(csvPage([]), { headers: { "X-Next-Cursor": "c2" } }));
    const promise = exportAllAlerts("csv", {}, () => controller.abort(), controller.signal);
    await expect(promise).rejects.toMatchObject({ name: "AbortError" });
  });
});

describe("error texts", () => {
  it("distinguish backend down, storage failure and invalid filters", () => {
    expect(describeAlertError(new ApiError("network", "x"))).toMatch(/backend is unavailable/);
    expect(describeAlertError(new ApiError("http", "x", 503, "alert_storage_unavailable"))).toMatch(/storage is unavailable/);
    expect(describeAlertError(new ApiError("http", "Timestamp must include a timezone", 422))).toBe(
      "Invalid filter or cursor: Timestamp must include a timezone"
    );
  });
});
