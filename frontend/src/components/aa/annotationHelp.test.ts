// DIP-62 usability fix (D10, D11): first-visit guide on the annotation screen.
import { describe, expect, it } from "vitest";
import { ANNOTATION_HELP_KEY, ANNOTATION_HELP_STEPS, dismissAnnotationHelp, shouldShowAnnotationHelp } from "./annotationHelp";

function memoryStore() {
  const data = new Map<string, string>();
  return { getItem: (key: string) => data.get(key) ?? null, setItem: (key: string, value: string) => void data.set(key, value) };
}

describe("annotation help", () => {
  it("is shown on the first visit and hidden after dismissal", () => {
    const store = memoryStore();
    expect(shouldShowAnnotationHelp(store)).toBe(true);
    dismissAnnotationHelp(store);
    expect(store.getItem(ANNOTATION_HELP_KEY)).toBe("1");
    expect(shouldShowAnnotationHelp(store)).toBe(false);
  });

  it("is shown when storage is missing or throws", () => {
    expect(shouldShowAnnotationHelp(null)).toBe(true);
    const broken = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
    expect(shouldShowAnnotationHelp(broken)).toBe(true);
    expect(() => dismissAnnotationHelp(broken)).not.toThrow();
  });

  it("names the real controls in order", () => {
    expect(ANNOTATION_HELP_STEPS).toHaveLength(4);
    expect(ANNOTATION_HELP_STEPS[1]).toMatch(/Pick up an item, Hand over an item or No event/);
    expect(ANNOTATION_HELP_STEPS[2]).toMatch(/Set = frame N/);
    expect(ANNOTATION_HELP_STEPS[3]).toMatch(/Save events.*Recording details and export/);
  });
});
