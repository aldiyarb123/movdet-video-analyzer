// Fixtures follow alert.schema.json and runtime-forecast.schema.json.
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import schemaCopy from "./alert.schema.json";
import {
  DEFAULT_ALERT_SETTINGS,
  alertQuery,
  asAlertPage,
  getAlert,
  isValidAlert,
  listAlerts,
} from "./alerts";
import { alertFixture, forecastFixture } from "../../test/alertFixtures";

const DOCS_SCHEMA = new URL("../../../../docs/schemas/action-anticipation/alert.schema.json", import.meta.url);

describe("alert schema copy", () => {
  it("is identical to docs/schemas/action-anticipation/alert.schema.json", () => {
    expect(schemaCopy).toEqual(JSON.parse(readFileSync(DOCS_SCHEMA, "utf8")));
  });
});

describe("alert validation", () => {
  it("accepts a schema-conformant alert", () => {
    expect(isValidAlert(alertFixture())).toBe(true);
  });

  it("rejects unknown enums, missing fields and invalid first forecasts", () => {
    expect(isValidAlert({ ...alertFixture(), source_kind: "stream" })).toBe(false);
    const { clip: _clip, ...withoutClip } = alertFixture();
    void _clip;
    expect(isValidAlert(withoutClip)).toBe(false);
    expect(isValidAlert(alertFixture({ forecast: { ...forecastFixture(), score: 81 } }))).toBe(false);
    expect(isValidAlert(alertFixture({ policy: { ...DEFAULT_ALERT_SETTINGS, max_clip_s: 99 } }))).toBe(false);
  });

  it("reads a page and its cursor", () => {
    const page = asAlertPage({ schema_version: "alerts-v1", alerts: [alertFixture()], next_cursor: "c2" });
    expect(page.alerts[0].forecast.score).toBe(0.81);
    expect(page.next_cursor).toBe("c2");
    expect(() => asAlertPage({ schema_version: "alerts-v2", alerts: [], next_cursor: null })).toThrow();
  });
});

describe("requests", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("builds query strings and omits empty filters", () => {
    expect(alertQuery({ source_kind: "file", run_id: "job1", action: undefined, model_version: "" }, 50, "abc")).toBe(
      "?source_kind=file&run_id=job1&limit=50&cursor=abc"
    );
    expect(alertQuery({ since: "2026-12-10T00:00:00+05:00" })).toBe("?since=2026-12-10T00%3A00%3A00%2B05%3A00");
    expect(alertQuery({})).toBe("");
  });

  it("lists alerts of a run and reports 404/422 details", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ schema_version: "alerts-v1", alerts: [alertFixture()], next_cursor: null })))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Alert not found." }), { status: 404 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Timestamp must include a timezone" }), { status: 422 }));
    vi.stubGlobal("fetch", fetchMock);
    const page = await listAlerts({ source_kind: "file", run_id: "job1" });
    expect(fetchMock.mock.calls[0][0]).toBe("/api/alerts?source_kind=file&run_id=job1&limit=50");
    expect(page.alerts).toHaveLength(1);
    await expect(getAlert("missing")).rejects.toMatchObject({ status: 404, message: "Alert not found." });
    await expect(listAlerts({ since: "2026-12-10T00:00:00" })).rejects.toMatchObject({ status: 422 });
  });
});
