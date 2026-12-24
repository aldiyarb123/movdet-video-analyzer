import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import { eventSeekFrame, searchState, timelineItem, timelineLanes } from "../../components/aa/objectEventTimeline";
import { hitTestBox, type FrameBox } from "../../components/overlayGeometry";
import type { Track } from "../jobs";
import {
  asObjectEventResponse,
  describeObjectEventError,
  eventProblem,
  eventSpan,
  formatModelScore,
  isUnconfirmedAnnotation,
  lanes,
  objectEventQuery,
  participantHighlights,
  participantsText,
  searchObjectEvents,
  type ObjectEvent,
  type ObjectEventResponse,
} from "./objectEvents";

// The reference DIP-68 responses (validated by the backend test
// test_example_response_matches_the_model): a touch, a pickup forecast, a
// two-person handover with giver/receiver, a handover forecast, and an empty result.
const EXAMPLES = JSON.parse(
  readFileSync(new URL("../../../../docs/action-anticipation/examples/object-events.example.json", import.meta.url), "utf8")
) as { examples: { events: unknown; empty: unknown } };
const EXAMPLE = EXAMPLES.examples.events;
const EMPTY = EXAMPLES.examples.empty;

function example(): ObjectEventResponse {
  return asObjectEventResponse(structuredClone(EXAMPLE));
}

const byId = (response: ObjectEventResponse, prefix: string) => response.events.filter((e) => e.event_id.startsWith(prefix));

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("response parsing", () => {
  it("accepts the documented DIP-68 example response", () => {
    const response = example();
    expect(response.job_id).toBe("3f9a1c2b7d4e");
    expect(response.events.map((e) => [e.source, e.kind, e.time_s])).toEqual([
      ["contact", "touch", 5],
      ["alert", "pickup", 9],
      ["annotation", "handover", 11.5],
      ["alert", "handover", 14],
    ]);
    expect(response.sources_available).toEqual({ annotation: true, alert: true, contact: true });
  });

  it("accepts the documented empty result", () => {
    const empty = asObjectEventResponse(structuredClone(EMPTY));
    expect(empty.events).toEqual([]);
    expect(empty.query).toMatchObject({ object_class: "suitcase", start_s: 30, end_s: 40 });
    expect(empty.counts.by_source).toEqual({ annotation: 0, alert: 0, contact: 0 });
  });

  it("keeps the server order (sorted by time_s) without re-sorting", () => {
    const data = structuredClone(EXAMPLE) as { events: Record<string, unknown>[] };
    data.events.reverse();
    const parsed = asObjectEventResponse(data);
    expect(parsed.events.map((e) => e.time_s)).toEqual([14, 11.5, 9, 5]);
    expect(timelineLanes(parsed.events, 30).alert.map((item) => item.event.time_s)).toEqual([14, 9]);
  });

  it("rejects responses that break the contract", () => {
    const broken = (change: (data: { events: Record<string, unknown>[] } & Record<string, unknown>) => void) => {
      const data = structuredClone(EXAMPLE) as { events: Record<string, unknown>[] } & Record<string, unknown>;
      change(data);
      return () => asObjectEventResponse(data);
    };
    expect(broken((d) => delete d.notes)).toThrow("notes missing");
    expect(broken((d) => (d.events[0].kind = "lift"))).toThrow("event 0: unknown kind lift");
    expect(broken((d) => (d.events[0].object = { object_id: 3, object_class: "chair" }))).toThrow("invalid object");
    expect(broken((d) => (d.events[2].participants = [{ person_id: 1, role: "owner" }]))).toThrow("invalid participants");
    expect(broken((d) => (d.events[0].time_s = null))).toThrow("time_s missing");
    expect(asObjectEventResponse.bind(null, "text")).toThrow("job_id missing");
  });

  it("rejects a forecast that looks like an observed event", () => {
    const data = structuredClone(EXAMPLE) as { events: Record<string, unknown>[] };
    data.events[1].contact_s = 9;
    expect(() => asObjectEventResponse(data)).toThrow("a forecast must have contact_s = null and a predicted_window");
    expect(eventProblem({ ...(EXAMPLE as { events: object[] }).events[1], predicted_window: null })).toBe(
      "a forecast must have contact_s = null and a predicted_window"
    );
  });
});

describe("lanes by source", () => {
  it("puts every event in the lane of its source", () => {
    const grouped = lanes(example().events);
    expect(grouped.contact.map((e) => e.event_id)).toEqual(["contact-3-1-150"]);
    expect(grouped.annotation.map((e) => e.event_id)).toEqual(["annotation-1"]);
    expect(grouped.alert).toHaveLength(2);
  });

  it("positions events in percent of the video duration with a contact tick", () => {
    const response = example();
    const timeline = timelineLanes(response.events, 30);
    const touch = timeline.contact[0];
    expect(touch.leftPct).toBeCloseTo((5 / 30) * 100);
    expect(touch.widthPct).toBeCloseTo(1); // 0.3 s of 30 s
    expect(touch.contactPct).toBeCloseTo((5 / 30) * 100);
    const handover = timeline.annotation[0];
    expect(handover.leftPct).toBeCloseTo((10 / 30) * 100);
    expect(handover.widthPct).toBeCloseTo((2.2 / 30) * 100);
    // Handover tick is the receiver's first contact.
    expect(handover.contactPct).toBeCloseTo((11.5 / 30) * 100);
  });

  it("keeps zero-length events clickable and inside the track", () => {
    const event = { ...byId(example(), "contact")[0], start_s: 30, contact_s: 30, end_s: 30, time_s: 30 };
    const item = timelineItem(event, 30);
    expect(item.widthPct).toBe(0.8);
    expect(item.leftPct + item.widthPct).toBeLessThanOrEqual(100);
  });
});

describe("forecasts are predictions", () => {
  const [pickupForecast, handoverForecast] = byId(example(), "alert");

  it("are drawn as their predicted window without a contact tick", () => {
    expect(eventSpan(pickupForecast)).toEqual({ from: 9, to: 10 });
    const item = timelineItem(pickupForecast, 30);
    expect(item.prediction).toBe(true);
    expect(item.contactPct).toBeNull();
    expect(item.leftPct).toBeCloseTo(30);
  });

  it("show the model score as a score, never as a percentage", () => {
    expect(formatModelScore(pickupForecast)).toBe("score 0.80 (softmax, not a probability)");
    expect(formatModelScore(pickupForecast)).not.toContain("%");
    expect(formatModelScore(byId(example(), "contact")[0])).toBeNull();
  });

  it("keep unknown handover roles as unknown", () => {
    expect([...participantHighlights(handoverForecast)]).toEqual([
      [3, "backpack"],
      [1, "person"],
      [2, "person"],
    ]);
  });

  it("observed events are not predictions", () => {
    expect(timelineItem(byId(example(), "annotation")[0], 30).prediction).toBe(false);
    expect(timelineItem(byId(example(), "contact")[0], 30).prediction).toBe(false);
  });
});

describe("review state", () => {
  it("marks unconfirmed annotations only", () => {
    const annotation = byId(example(), "annotation")[0];
    expect(isUnconfirmedAnnotation(annotation)).toBe(false);
    for (const state of ["review_required", "review_pending", "ambiguous"]) {
      const event: ObjectEvent = { ...annotation, review_state: state };
      expect(isUnconfirmedAnnotation(event)).toBe(true);
      expect(timelineItem(event, 30).unconfirmed).toBe(true);
    }
    expect(isUnconfirmedAnnotation(byId(example(), "alert")[0])).toBe(false);
  });
});

describe("seeking and highlighting", () => {
  it("seeks to the frame at time_s (handover: receiver's first contact; forecast: issue time)", () => {
    const response = example();
    const annotation = byId(response, "annotation")[0];
    expect(eventSeekFrame(annotation, 30, 1000)).toBe(345);
    expect(eventSeekFrame(byId(response, "alert")[0], 30, 1000)).toBe(270);
    expect(eventSeekFrame(byId(response, "contact")[0], 25, 1000)).toBe(125);
    // Clamped to the last frame of the job.
    expect(eventSeekFrame({ time_s: 99 }, 30, 100)).toBe(99);
  });

  it("names both handover participants", () => {
    const response = example();
    expect(participantsText(byId(response, "annotation")[0])).toBe("giver #1 → receiver #2");
    expect(participantsText(byId(response, "alert")[1])).toBe("#1 (role unknown), #2 (role unknown)");
    expect(participantsText(byId(response, "contact")[0])).toBe("#1 actor");
  });

  it("highlights the item and the participants with their roles", () => {
    expect([...participantHighlights(byId(example(), "annotation")[0])]).toEqual([
      [3, "backpack"],
      [1, "giver"],
      [2, "receiver"],
    ]);
  });

  it("picks the smallest item box under the pointer", () => {
    const track = (id: number, cls: string): Track => ({
      id, class: cls, first_frame: 0, last_frame: 0, moving: null, displacement_px: null, boxes: [],
    });
    const boxes: FrameBox[] = [
      { track: track(1, "person"), x: 0, y: 0, width: 100, height: 100 },
      { track: track(3, "backpack"), x: 40, y: 40, width: 20, height: 20 },
      { track: track(4, "laptop"), x: 30, y: 30, width: 50, height: 50 },
    ];
    const content = { x: 0, y: 0, width: 200, height: 200 }; // 2x display scale
    const items = (box: FrameBox) => box.track.class !== "person";
    expect(hitTestBox(boxes, 100, 100, 100, 100, content, items)?.track.id).toBe(3);
    expect(hitTestBox(boxes, 70, 70, 100, 100, content, items)?.track.id).toBe(4);
    expect(hitTestBox(boxes, 10, 10, 100, 100, content, items)).toBeNull();
    expect(hitTestBox(boxes, 10, 10, 100, 100, content)?.track.id).toBe(1);
  });
});

describe("query and requests", () => {
  it("builds the query string from the search, leaving defaults to the server", () => {
    expect(objectEventQuery({ object_class: "backpack" })).toBe("object_class=backpack");
    expect(
      objectEventQuery({
        object_class: "backpack",
        object_id: 3,
        start_s: 0,
        end_s: 30,
        kinds: ["handover", "touch"],
        sources: ["contact", "annotation"],
        include_unreviewed: true,
      })
    ).toBe("object_class=backpack&object_id=3&start_s=0&end_s=30&kinds=touch%2Chandover&sources=annotation%2Ccontact&include_unreviewed=true");
  });

  it("requests GET /api/jobs/{id}/object-events and parses the result", async () => {
    const fetch = vi.fn(async () => jsonResponse(200, EXAMPLE));
    vi.stubGlobal("fetch", fetch);
    const response = await searchObjectEvents("3f9a1c2b7d4e", { object_class: "backpack", start_s: 0, end_s: 30 });
    expect(fetch).toHaveBeenCalledWith("/api/jobs/3f9a1c2b7d4e/object-events?object_class=backpack&start_s=0&end_s=30", {
      signal: undefined,
    });
    expect(response.events).toHaveLength(4);
  });
});

describe("error states", () => {
  async function failure(status: number, detail: unknown): Promise<string> {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(status, { detail })));
    try {
      await searchObjectEvents("job", { object_class: "backpack" });
    } catch (error) {
      return describeObjectEventError(error);
    }
    throw new Error("expected a failure");
  }

  it("explains 404, 409 and 422 with the backend text", async () => {
    expect(await failure(404, "Job not found.")).toBe("Job not found. It may have been deleted.");
    expect(await failure(409, "Results are not ready: job is running.")).toBe(
      "The job is not finished, so its events cannot be searched yet. Results are not ready: job is running."
    );
    expect(await failure(422, "start_s must be <= end_s.")).toBe("Invalid search: start_s must be <= end_s.");
    expect(
      await failure(422, [{ loc: ["query", "touch_min_samples"], msg: "Input should be less than or equal to 100" }])
    ).toBe("Invalid search: Invalid request: query.touch_min_samples: Input should be less than or equal to 100");
  });

  it("explains an unavailable backend and an invalid response", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    await expect(searchObjectEvents("job", { object_class: "backpack" }).catch(describeObjectEventError)).resolves.toBe(
      "The API server is unavailable. Check that the backend is running, then retry."
    );
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(200, { job_id: "job" })));
    await expect(searchObjectEvents("job", { object_class: "backpack" }).catch(describeObjectEventError)).resolves.toBe(
      "API returned an invalid object-event response (query missing)."
    );
  });

  it("derives loading, done and error, and ignores results of older requests", () => {
    const response = example();
    const request = { id: 2, search: { object_class: "backpack" as const } };
    expect(searchState(null, null)).toEqual({ kind: "idle" });
    expect(searchState(request, null)).toEqual({ kind: "loading" });
    expect(searchState(request, { id: 1, response })).toEqual({ kind: "loading" });
    expect(searchState(request, { id: 2, response })).toEqual({ kind: "done", response });
    expect(searchState(request, { id: 2, error: "Job not found." })).toEqual({ kind: "error", text: "Job not found." });
  });
});
