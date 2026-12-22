import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import schemaCopy from "./annotation.schema.json";
import { normalizeLabelFile, parseLabelFile, serializeLabelFile, exportFileName } from "./labelFile";
import { frameToSeconds, secondsToFrame } from "./time";
import type { Annotation, LabelFile } from "./types";
import { hasErrors, schemaErrors, validateLabelFile } from "./validation";

const DOCS_SCHEMA = new URL(
  "../../../../docs/schemas/action-anticipation/annotation.schema.json",
  import.meta.url
);

const base = { source_video_id: "S001_R01", session_id: "S001" };

const pickup: Annotation = {
  ...base,
  participant_ids: ["person_01"],
  object_id: "laptop_01",
  object_category: "laptop",
  action: "pickup",
  contact_time: 3.2,
  receiver_contact_time: null,
  completion_time: 4.04,
  visibility: "clear",
  outcome: "completed",
  annotation_status: "confirmed",
  giver_id: null,
  receiver_id: null,
};

const handover: Annotation = {
  ...base,
  participant_ids: ["person_01", "person_02"],
  object_id: "backpack_01",
  object_category: "backpack",
  action: "handover",
  contact_time: 10,
  receiver_contact_time: 11.48,
  completion_time: 12.2,
  visibility: "partial_occlusion",
  outcome: "completed",
  annotation_status: "review_required",
  giver_id: "person_01",
  receiver_id: "person_02",
  notes: "Receiver's hand partly hidden; receiver contact is a best estimate.",
};

const cancelled: Annotation = {
  ...base,
  participant_ids: ["person_02"],
  object_id: "laptop_01",
  object_category: "laptop",
  action: "no_event",
  contact_time: null,
  receiver_contact_time: null,
  completion_time: null,
  visibility: "clear",
  outcome: "cancelled",
  annotation_status: "confirmed",
  giver_id: null,
  receiver_id: null,
  notes: "Touches the laptop and leaves it on the desk.",
};

const ambiguous: Annotation = {
  ...cancelled,
  object_id: "backpack_01",
  object_category: "backpack",
  visibility: "full_occlusion",
  outcome: "ambiguous",
  annotation_status: "ambiguous",
  notes: "Backpack hidden behind person_02; lift cannot be established.",
};

const example: LabelFile = {
  ...base,
  track_ids: { person_01: 1, person_02: 2, laptop_01: 3, backpack_01: 5 },
  annotations: [pickup, handover, cancelled, ambiguous],
};

const errorsOf = (file: LabelFile, context = {}) =>
  validateLabelFile(file, context).filter((issue) => issue.level === "error").map((issue) => issue.message);

const withAnnotation = (annotation: Partial<Annotation> & Record<string, unknown>): LabelFile => ({
  ...example,
  annotations: [{ ...pickup, ...annotation } as Annotation],
});

describe("schema copy", () => {
  it("is identical to docs/schemas/action-anticipation/annotation.schema.json", () => {
    expect(schemaCopy).toEqual(JSON.parse(readFileSync(DOCS_SCHEMA, "utf8")));
  });
});

describe("valid annotations", () => {
  it("accepts pickup, handover, cancelled and ambiguous episodes", () => {
    for (const annotation of example.annotations) expect(schemaErrors(annotation)).toEqual([]);
    expect(errorsOf(example, { durationS: 30 })).toEqual([]);
  });
});

describe("schema errors", () => {
  it("rejects values outside the enums", () => {
    expect(hasErrors(validateLabelFile(withAnnotation({ visibility: "occluded" as never })))).toBe(true);
    expect(hasErrors(validateLabelFile(withAnnotation({ object_category: "phone" as never })))).toBe(true);
  });

  it("rejects negative times", () => {
    expect(errorsOf(withAnnotation({ contact_time: -0.5 })).join()).toMatch(/contact_time/);
  });

  it("rejects fields outside the schema", () => {
    expect(errorsOf(withAnnotation({ annotator: "asylkhan" }))).toContain("unknown field 'annotator'");
  });

  it("requires completed outcome for pickup and times for positives", () => {
    expect(errorsOf(withAnnotation({ outcome: "cancelled" })).length).toBeGreaterThan(0);
    expect(errorsOf(withAnnotation({ contact_time: null })).length).toBeGreaterThan(0);
  });

  it("requires null times for no_event", () => {
    expect(errorsOf(withAnnotation({ ...cancelled, contact_time: 2 })).length).toBeGreaterThan(0);
  });

  it("requires giver and receiver for handover", () => {
    expect(errorsOf(withAnnotation({ ...handover, receiver_id: null })).length).toBeGreaterThan(0);
  });
});

describe("training-loader rules (src/data/aa_labels.py)", () => {
  it("checks time order", () => {
    expect(errorsOf(withAnnotation({ contact_time: 5, completion_time: 4 }))).toContain(
      "contact_time must be <= completion_time."
    );
    expect(errorsOf(withAnnotation({ ...handover, receiver_contact_time: 9 }))).toContain(
      "Handover needs contact_time <= receiver_contact_time <= completion_time."
    );
  });

  it("requires distinct giver and receiver among the participants", () => {
    expect(errorsOf(withAnnotation({ ...handover, receiver_id: "person_01" })).join()).toMatch(/Giver and receiver/);
    expect(errorsOf(withAnnotation({ ...handover, receiver_id: "person_03" })).join()).toMatch(/Giver and receiver/);
  });

  it("requires a tracker ID for every participant and object", () => {
    expect(errorsOf(withAnnotation({ participant_ids: ["person_09"] }))).toContain("No tracker ID bound for person_09.");
  });

  it("requires annotation IDs to match the file", () => {
    expect(errorsOf(withAnnotation({ session_id: "S002" }))).toContain("source_video_id/session_id differ from the file.");
  });

  it("requires integer tracker IDs", () => {
    expect(errorsOf({ ...example, track_ids: { ...example.track_ids, person_01: 1.5 } })).toContain(
      "track_ids must map annotation IDs to integer tracker IDs."
    );
  });
});

describe("checks against the annotated job", () => {
  it("rejects times after the end of the video", () => {
    expect(errorsOf(example, { durationS: 11 }).join()).toMatch(/after the end of the video/);
  });

  it("warns about tracker IDs that are not in the job", () => {
    const issues = validateLabelFile(example, { trackClasses: new Map([[1, "person"], [2, "person"], [3, "laptop"]]) });
    expect(issues.some((issue) => issue.level === "warning" && /tracker ID 5/.test(issue.message))).toBe(true);
    expect(hasErrors(issues)).toBe(false);
  });
});

describe("normalisation, export and import", () => {
  it("clears times and roles that do not apply and copies recording IDs", () => {
    const draft: LabelFile = {
      ...example,
      annotations: [{ ...handover, action: "no_event", outcome: "completed", source_video_id: "old" }],
    };
    const [annotation] = normalizeLabelFile(draft).annotations;
    expect(annotation).toMatchObject({
      source_video_id: "S001_R01",
      contact_time: null,
      receiver_contact_time: null,
      completion_time: null,
      giver_id: null,
      receiver_id: null,
      outcome: "cancelled",
    });
  });

  it("round-trips through export and import", () => {
    const text = serializeLabelFile(normalizeLabelFile(example));
    const parsed = parseLabelFile(text);
    expect(parsed.ok).toBe(true);
    if (parsed.ok) {
      expect(parsed.file).toEqual(normalizeLabelFile(example));
      expect(errorsOf(parsed.file)).toEqual([]);
    }
  });

  it("produces the fixture checked by tests/test_frontend_label_export.py", async () => {
    await expect(serializeLabelFile(normalizeLabelFile(example))).toMatchFileSnapshot(
      "./__fixtures__/label-file.example.json"
    );
  });

  it("refuses files that cannot be opened", () => {
    expect(parseLabelFile("not json")).toEqual({ ok: false, error: "The file is not valid JSON." });
    expect(parseLabelFile("[]").ok).toBe(false);
    expect(parseLabelFile(JSON.stringify({ ...example, track_ids: undefined })).ok).toBe(false);
  });

  it("suggests a file name with the annotator", () => {
    expect(exportFileName(example, "Asylkhan K")).toBe("S001_R01.Asylkhan_K.json");
    expect(exportFileName(example, "")).toBe("S001_R01.json");
  });
});

describe("time conversion", () => {
  it("round-trips marked frames through stored seconds", () => {
    for (const fps of [10, 24, 25, 29.97, 30, 60]) {
      for (const frame of [0, 1, 7, 299, 1799]) {
        expect(secondsToFrame(frameToSeconds(frame, fps), fps)).toBe(frame);
      }
    }
  });
});

describe("binding check at marked frames (DIP-76)", () => {
  const file: LabelFile = {
    ...base,
    track_ids: { person_01: 1, person_02: 2, backpack_01: 5 },
    annotations: [handover],
  };
  // handover at 30 FPS: giver contact frame 300, receiver contact frame 344, completion frame 366.
  const warningsOf = (spans: Map<number, { first_frame: number; last_frame: number }>) =>
    validateLabelFile(file, { fps: 30, trackSpans: spans })
      .filter((issue) => issue.level === "warning" && issue.message.includes("is not tracked"))
      .map((issue) => issue.message);

  it("reports a receiver whose track ends before the receiver's first contact", () => {
    const spans = new Map([
      [1, { first_frame: 0, last_frame: 400 }],
      [2, { first_frame: 0, last_frame: 340 }],
      [5, { first_frame: 0, last_frame: 400 }],
    ]);
    expect(warningsOf(spans)).toEqual([
      "person_02 (#2) is not tracked at receiver first contact (frame 344; track #2 spans frames 0–340). Check the binding or a tracker ID switch.",
      "person_02 (#2) is not tracked at completion (frame 366; track #2 spans frames 0–340). Check the binding or a tracker ID switch.",
    ]);
  });

  it("does not require the receiver at the giver's contact and accepts boundary frames", () => {
    const spans = new Map([
      [1, { first_frame: 300, last_frame: 366 }],
      [2, { first_frame: 344, last_frame: 366 }],
      [5, { first_frame: 300, last_frame: 366 }],
    ]);
    expect(warningsOf(spans)).toEqual([]);
  });

  it("is skipped without fps or track spans", () => {
    const issues = validateLabelFile(file, { trackSpans: new Map([[2, { first_frame: 0, last_frame: 1 }]]) });
    expect(issues.some((issue) => issue.message.includes("is not tracked"))).toBe(false);
  });
});

describe("review status (DIP-76)", () => {
  const file = (annotation: Annotation): LabelFile => ({
    ...base,
    track_ids: { person_01: 1, laptop_01: 3 },
    annotations: [annotation],
  });
  const notesWarnings = (annotation: Annotation) =>
    validateLabelFile(file(annotation)).filter((issue) => issue.message.startsWith("Explain in notes"));

  it("treats review_required without notes as the normal unreviewed state", () => {
    expect(notesWarnings({ ...pickup, annotation_status: "review_required" })).toEqual([]);
  });

  it("asks for a reason when an episode is ambiguous", () => {
    expect(notesWarnings({ ...pickup, annotation_status: "ambiguous" }).map((issue) => issue.message)).toEqual([
      "Explain in notes why the annotation is ambiguous.",
    ]);
  });
});
