// DIP-62 usability fixes in the results viewer (difficulties D3–D6 in usability-test.md).
import { describe, expect, it } from "vitest";
import type { ObjectEvent } from "../../api/aa/objectEvents";
import { parseRoute } from "../../navigation";
import { trackAbsenceNote } from "../trackPresence";
import { eventSentence, personSelectionHint } from "./objectEventTimeline";

describe("person selection hint (D3)", () => {
  it("points to the visible items", () => {
    expect(personSelectionHint(3, [{ id: 7, class: "backpack" }])).toBe(
      "#3 is a person. Events are searched per item: to see who touched an item and when, click the item's box on the video or pick it here:"
    );
  });

  it("points to the Item menu when no item is in the frame", () => {
    expect(personSelectionHint(3, [])).toMatch(/choose the item under “Item” below \(no laptop, backpack or suitcase is visible/);
  });
});

describe("event sentence (D2, D4, D5)", () => {
  const object = { object_id: 7, object_class: "backpack" } as ObjectEvent["object"];
  const person = (id: number, role: string | null) => ({ person_id: id, role }) as ObjectEvent["participants"][number];

  it("says who picked up or touched which item", () => {
    expect(eventSentence({ kind: "pickup", source: "annotation", object, participants: [person(3, "actor")] })).toBe(
      "Person #3 picked up backpack #7"
    );
    expect(eventSentence({ kind: "touch", source: "contact", object, participants: [person(3, null)] })).toBe(
      "Person #3 touched backpack #7 (detected)"
    );
    expect(eventSentence({ kind: "pickup", source: "annotation", object, participants: [] })).toBe("Unknown person picked up backpack #7");
  });

  it("names giver and receiver of a handover", () => {
    expect(
      eventSentence({ kind: "handover", source: "annotation", object, participants: [person(2, "giver"), person(5, "receiver")] })
    ).toBe("Person #2 handed backpack #7 to person #5");
    expect(eventSentence({ kind: "handover", source: "annotation", object, participants: [person(2, null)] })).toBe(
      "Person #2 handed over backpack #7"
    );
  });

  it("keeps forecasts worded as predictions", () => {
    expect(eventSentence({ kind: "pickup", source: "alert", object, participants: [person(3, "actor")] })).toBe(
      "Forecast: pickup of backpack #7 by person #3 (prediction, not observed)"
    );
  });
});

describe("recent analyses route (D1)", () => {
  it("opens the upload page at the list of processed videos", () => {
    expect(parseRoute("#/recent")).toEqual({ page: "upload", recent: true });
    expect(parseRoute("#/")).toEqual({ page: "upload" });
  });
});

describe("track absence note (D6)", () => {
  const track = {
    id: 4, class: "person", first_frame: 10, last_frame: 30, moving: true, displacement_px: 50,
    boxes: [10, 11, 12, 20, 30].map((f) => [f, 0, 0, 1, 1] as [number, number, number, number, number]),
  };

  it("is silent when the box is in the frame", () => {
    expect(trackAbsenceNote(track, 11, 10)).toBeNull();
  });

  it("explains before, inside a gap and after the track", () => {
    expect(trackAbsenceNote(track, 2, 10)).toBe("Track #4 (person) not detected in this frame — it first appears at 1.00 s.");
    expect(trackAbsenceNote(track, 15, 10)).toBe(
      "Track #4 (person) not detected in this frame — the detector missed it here (for example, hidden or blurred). " +
        "Last seen at 1.20 s, seen again at 2.00 s."
    );
    expect(trackAbsenceNote(track, 40, 10)).toBe("Track #4 (person) not detected in this frame — it was last seen at 3.00 s.");
  });

  it("falls back to frame numbers without FPS", () => {
    expect(trackAbsenceNote(track, 40, 0)).toMatch(/last seen at frame 30/);
  });
});
