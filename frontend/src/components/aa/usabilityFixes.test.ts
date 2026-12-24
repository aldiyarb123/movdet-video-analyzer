// DIP-62 usability fixes in the results viewer (difficulties D3–D6 in usability-test.md).
import { describe, expect, it } from "vitest";
import { personSelectionHint } from "./objectEventTimeline";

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
