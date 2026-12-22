import { describe, expect, it } from "vitest";
import { parseRoute } from "../../navigation";
import {
  compareLabelFiles,
  comparisonRecord,
  csvCell,
  frameDiffStats,
  serializeComparisonCsv,
  sha256Hex,
  type CompareOptions,
  type LabelSource,
} from "./labelComparison";
import type { Annotation, LabelFile } from "./types";

const FPS = 30;
const options: CompareOptions = { fps: FPS, identity: "tracker", maxPairGapS: 2, toleranceFrames: 0 };
const base = { source_video_id: "S001_R01", session_id: "S001" };

const pickup: Annotation = {
  ...base,
  participant_ids: ["person_01"],
  object_id: "laptop_01",
  object_category: "laptop",
  action: "pickup",
  contact_time: 3.2, // frame 96
  receiver_contact_time: null,
  completion_time: 4.0, // frame 120
  visibility: "clear",
  outcome: "completed",
  annotation_status: "review_required",
  giver_id: null,
  receiver_id: null,
};

const handover: Annotation = {
  ...base,
  participant_ids: ["person_01", "person_02"],
  object_id: "backpack_01",
  object_category: "backpack",
  action: "handover",
  contact_time: 10, // frame 300
  receiver_contact_time: 11.5, // frame 345
  completion_time: 12.2, // frame 366
  visibility: "clear",
  outcome: "completed",
  annotation_status: "review_required",
  giver_id: "person_01",
  receiver_id: "person_02",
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
  annotation_status: "review_required",
  giver_id: null,
  receiver_id: null,
  notes: "Touches the laptop and leaves it.",
};

const trackIds = { person_01: 1, person_02: 2, laptop_01: 3, backpack_01: 5 };
const labelFile = (annotations: Annotation[], track_ids: Record<string, number> = trackIds): LabelFile => ({
  ...base,
  track_ids,
  annotations,
});

function ok(result: ReturnType<typeof compareLabelFiles>) {
  if (!result.ok) throw new Error(result.error);
  return result;
}

function deepFreeze<T>(value: T): T {
  if (value && typeof value === "object") {
    Object.values(value).forEach(deepFreeze);
    Object.freeze(value);
  }
  return value;
}

describe("episode matching", () => {
  it("pairs identical files completely and reports full agreement", () => {
    const file = labelFile([pickup, handover, cancelled]);
    const { pairs, summary } = ok(compareLabelFiles(file, structuredClone(file), options));
    expect(pairs.map((pair) => [pair.status, pair.a?.episode, pair.b?.episode])).toEqual([
      ["matched", 1, 1],
      ["matched", 2, 2],
      ["matched", 3, 3],
    ]);
    expect(pairs.every((pair) => pair.disagreements.length === 0)).toBe(true);
    expect(summary).toMatchObject({ matched: 3, onlyA: 0, onlyB: 0, agreedPairs: 3, fullAgreement: true });
  });

  it("pairs episodes in a different order and with different ID names bound to the same trackers", () => {
    const a = labelFile([pickup, handover]);
    const renamed: Annotation = {
      ...handover,
      participant_ids: ["giver", "receiver"],
      object_id: "bag",
      giver_id: "giver",
      receiver_id: "receiver",
    };
    const b = labelFile([renamed, pickup], { person_01: 1, giver: 1, receiver: 2, laptop_01: 3, bag: 5 });
    const { pairs } = ok(compareLabelFiles(a, b, options));
    expect(pairs.map((pair) => [pair.a?.episode, pair.b?.episode, pair.disagreements])).toEqual([
      [1, 2, []],
      [2, 1, []],
    ]);
  });

  it("can match by annotation ID when the files come from different tracking runs", () => {
    const a = labelFile([pickup]);
    const b = labelFile([pickup], { person_01: 11, laptop_01: 13 });
    const byTracker = ok(compareLabelFiles(a, b, options));
    expect(byTracker.pairs.map((pair) => pair.status)).toEqual(["only_a", "only_b"]);
    expect(byTracker.warnings.join(" ")).toContain("compare by annotation ID");
    const byId = ok(compareLabelFiles(a, b, { ...options, identity: "annotation_id" }));
    expect(byId.pairs.map((pair) => pair.status)).toEqual(["matched"]);
  });

  it("pairs the closest target times when one object has several episodes", () => {
    const early = { ...pickup, contact_time: 3.2, completion_time: 4 };
    const late = { ...pickup, contact_time: 20, completion_time: 21 };
    const a = labelFile([early, late]);
    const b = labelFile([{ ...late, contact_time: 20.1 }, { ...early, contact_time: 3.3 }]);
    const { pairs } = ok(compareLabelFiles(a, b, options));
    expect(pairs.map((pair) => [pair.a?.episode, pair.b?.episode, pair.targetDiffFrames])).toEqual([
      [1, 2, 3],
      [2, 1, 3],
    ]);
  });

  it("leaves episodes unmatched when the object differs or the target times are too far apart", () => {
    const a = labelFile([pickup]);
    const far = labelFile([{ ...pickup, contact_time: 6, completion_time: 7 }]); // 2.8 s > 2 s
    expect(ok(compareLabelFiles(a, far, options)).pairs.map((pair) => pair.status)).toEqual(["only_a", "only_b"]);

    const otherObject = labelFile([{ ...pickup, object_id: "backpack_01", object_category: "backpack" }]);
    const { pairs, summary } = ok(compareLabelFiles(a, otherObject, options));
    expect(pairs.map((pair) => pair.status)).toEqual(["only_a", "only_b"]);
    expect(summary).toMatchObject({ matched: 0, onlyA: 1, onlyB: 1, fullAgreement: false });
  });

  it("prefers a timed pair over pairing with an untimed no_event episode", () => {
    const a = labelFile([pickup]);
    const b = labelFile([cancelled, { ...pickup, contact_time: 3.4 }]);
    const { pairs } = ok(compareLabelFiles(a, b, options));
    expect(pairs.map((pair) => [pair.status, pair.a?.episode ?? null, pair.b?.episode ?? null])).toEqual([
      ["matched", 1, 2],
      ["only_b", null, 1],
    ]);
  });

  it("rejects files of different recordings and a missing frame rate", () => {
    const other = { ...labelFile([pickup]), source_video_id: "S002_R01" };
    expect(compareLabelFiles(labelFile([pickup]), other, options)).toEqual({
      ok: false,
      error: 'The files describe different recordings: A is "S001_R01", B is "S002_R01".',
    });
    expect(compareLabelFiles(labelFile([pickup]), labelFile([pickup]), { ...options, fps: 0 }).ok).toBe(false);
  });

  it("warns when the session IDs differ", () => {
    const b = { ...labelFile([pickup]), session_id: "S009" };
    expect(ok(compareLabelFiles(labelFile([pickup]), b, options)).warnings).toEqual([
      'session_id differs: A is "S001", B is "S009".',
    ]);
  });
});

describe("frame differences", () => {
  it("reports B minus A in frames of the original recording", () => {
    const b = labelFile([{ ...pickup, contact_time: 3.1, completion_time: 4.1 }]); // frames 93 and 123
    const [pair] = ok(compareLabelFiles(labelFile([pickup]), b, options)).pairs;
    expect(pair.targetDiffFrames).toBe(-3);
    expect(pair.diffFrames).toEqual({ contact_time: -3, receiver_contact_time: null, completion_time: 3 });
    expect(pair.disagreements).toEqual(["target_time", "contact_time", "completion_time"]);
  });

  it("uses frames, not raw seconds, so millisecond rounding is not a difference", () => {
    // 1/30 s stored with 1 ms rounding by two tools: 3.233 and 3.2333 are both frame 97.
    const a = labelFile([{ ...pickup, contact_time: 3.233 }]);
    const b = labelFile([{ ...pickup, contact_time: 3.2333 }]);
    const [pair] = ok(compareLabelFiles(a, b, options)).pairs;
    expect(pair.targetDiffFrames).toBe(0);
    expect(pair.disagreements).toEqual([]);
  });

  it("does not report differences within the tolerance", () => {
    const b = labelFile([{ ...pickup, contact_time: 3.1, completion_time: 4.1 }]);
    const [pair] = ok(compareLabelFiles(labelFile([pickup]), b, { ...options, toleranceFrames: 3 })).pairs;
    expect(pair.targetDiffFrames).toBe(-3);
    expect(pair.disagreements).toEqual([]);
  });

  it("converts with the given frame rate", () => {
    const b = labelFile([{ ...pickup, contact_time: 3.3 }]);
    const [at25] = ok(compareLabelFiles(labelFile([pickup]), b, { ...options, fps: 25 })).pairs;
    expect(at25.targetDiffFrames).toBe(83 - 80);
  });

  it("summarizes absolute target differences", () => {
    expect(frameDiffStats([-3, 1, null, 0, 4], 1)).toEqual({
      count: 4,
      withinTolerance: 2,
      meanAbs: 2,
      medianAbs: 2,
      maxAbs: 4,
    });
    expect(frameDiffStats([null], 0)).toEqual({ count: 0, withinTolerance: 0, meanAbs: null, medianAbs: null, maxAbs: null });
  });
});

describe("handover target is the receiver's first contact", () => {
  it("compares receiver_contact_time as the target, not the giver's contact", () => {
    // Same receiver contact, giver contact 9 frames apart.
    const b = labelFile([{ ...handover, contact_time: 10.3 }]);
    const [pair] = ok(compareLabelFiles(labelFile([handover]), b, { ...options, toleranceFrames: 2 })).pairs;
    expect(pair.a?.targetField).toBe("receiver_contact_time");
    expect(pair.a?.targetFrame).toBe(345);
    expect(pair.targetDiffFrames).toBe(0);
    expect(pair.diffFrames.contact_time).toBe(9);
    expect(pair.disagreements).toEqual(["contact_time"]);
  });

  it("reports a receiver contact difference as a target disagreement", () => {
    const b = labelFile([{ ...handover, receiver_contact_time: 11.7 }]); // frame 351
    const [pair] = ok(compareLabelFiles(labelFile([handover]), b, options)).pairs;
    expect(pair.targetDiffFrames).toBe(6);
    expect(pair.disagreements).toEqual(["target_time", "receiver_contact_time"]);
  });

  it("pairs handovers by receiver contact time and summarizes them separately", () => {
    const b = labelFile([{ ...handover, receiver_contact_time: 11.6, contact_time: 9 }, pickup]);
    const { summary } = ok(compareLabelFiles(labelFile([pickup, handover]), b, options));
    expect(summary.targetByAction.handover).toMatchObject({ count: 1, meanAbs: 3 });
    expect(summary.targetByAction.pickup).toMatchObject({ count: 1, meanAbs: 0 });
  });

  it("reports swapped giver and receiver", () => {
    const swapped = labelFile([{ ...handover, giver_id: "person_02", receiver_id: "person_01" }]);
    const [pair] = ok(compareLabelFiles(labelFile([handover]), swapped, options)).pairs;
    expect(pair.disagreements).toEqual(["giver", "receiver"]);
  });
});

describe("disagreements", () => {
  it("reports an action disagreement without per-field noise", () => {
    const b = labelFile([{ ...cancelled, participant_ids: ["person_01"], notes: "Not lifted." }]);
    const { pairs, summary } = ok(compareLabelFiles(labelFile([pickup]), b, options));
    expect(pairs[0].status).toBe("matched");
    expect(pairs[0].disagreements).toEqual(["action", "outcome"]);
    expect(pairs[0].targetDiffFrames).toBeNull();
    expect(summary).toMatchObject({ actionDisagreements: 1, outcomeDisagreements: 1, agreedPairs: 0, fullAgreement: false });
  });

  it("reports pickup versus handover with the difference between their own targets", () => {
    const asHandover: Annotation = {
      ...handover,
      object_id: "laptop_01",
      object_category: "laptop",
      contact_time: 3.0,
      receiver_contact_time: 3.3, // frame 99 vs pickup contact frame 96
      completion_time: 4,
    };
    const [pair] = ok(compareLabelFiles(labelFile([pickup]), labelFile([asHandover]), options)).pairs;
    expect(pair.disagreements).toEqual(["action", "participants", "target_time"]);
    expect(pair.targetDiffFrames).toBe(3);
  });

  it("reports outcome, status, visibility, category and participants", () => {
    const a = labelFile([cancelled]);
    const b = labelFile([
      {
        ...cancelled,
        outcome: "ambiguous",
        annotation_status: "ambiguous",
        visibility: "partial_occlusion",
        object_category: "backpack",
        participant_ids: ["person_01"],
      },
    ]);
    const [pair] = ok(compareLabelFiles(a, b, options)).pairs;
    expect(pair.disagreements).toEqual(["outcome", "annotation_status", "visibility", "object_category", "participants"]);
  });
});

describe("inputs are preserved", () => {
  it("does not modify either label file", () => {
    const a = deepFreeze(labelFile([pickup, handover, cancelled]));
    const b = deepFreeze(labelFile([{ ...handover, receiver_contact_time: 11.7 }, pickup]));
    const before = JSON.stringify([a, b]);
    expect(() => compareLabelFiles(a, b, options)).not.toThrow();
    expect(JSON.stringify([a, b])).toBe(before);
  });
});

describe("export", () => {
  const a = labelFile([pickup, handover]);
  const b = labelFile([{ ...handover, receiver_contact_time: 11.7 }]);
  const source = (file: LabelFile, name: string): LabelSource => ({
    name,
    sha256: "0".repeat(64),
    file,
    validationErrors: 0,
    validationWarnings: 1,
  });
  const result = ok(compareLabelFiles(a, b, options));
  const record = comparisonRecord(source(a, "S001_R01.alikhan.json"), source(b, "S001_R01.aldiyar.json"), options, {
    reviewer: "Asylkhan",
    createdAt: new Date("2026-12-22T10:00:00Z"),
    fpsSource: "job_tracks",
    jobId: "job-1",
  }, result);

  it("records who compared, both files, settings and whether the labels agree", () => {
    expect(record).toMatchObject({
      format: "motionscope-label-comparison-v1",
      created_at: "2026-12-22T10:00:00.000Z",
      reviewer: "Asylkhan",
      source_video_id: "S001_R01",
      labels: {
        a: { file_name: "S001_R01.alikhan.json", annotations: 2, validation_warnings: 1 },
        b: { file_name: "S001_R01.aldiyar.json", annotations: 1 },
      },
      settings: { fps: 30, fps_source: "job_tracks", job_id: "job-1", tolerance_frames: 0, handover_target: "receiver_contact_time" },
      summary: { matched: 1, only_a: 1, only_b: 0, full_agreement: false },
    });
    expect(record.pairs[0]).toMatchObject({
      pair: 1,
      status: "only_a",
      a_episode: 1,
      b_episode: null,
      a_target_field: "contact_time",
      a_target_frame: 96,
    });
    expect(record.pairs[1]).toMatchObject({
      status: "matched",
      a_target_field: "receiver_contact_time",
      a_target_frame: 345,
      b_target_frame: 351,
      target_diff_frames: 6,
      a_participant_ids: "person_01;person_02",
      disagreements: "target_time;receiver_contact_time",
    });
  });

  it("writes one CSV header and one row per pair", () => {
    const lines = serializeComparisonCsv(record.pairs).trimEnd().split("\r\n");
    expect(lines).toHaveLength(3);
    expect(lines[0].split(",").slice(0, 5)).toEqual(["pair", "status", "object_key", "a_episode", "b_episode"]);
    expect(lines[0].split(",")).toHaveLength(Object.keys(record.pairs[0]).length);
    expect(lines[2]).toContain(",345,351,6,");
  });

  it("escapes CSV cells and neutralizes formulas", () => {
    expect(csvCell(null)).toBe("");
    expect(csvCell(-3)).toBe("-3");
    expect(csvCell("=HYPERLINK(1)")).toBe("'=HYPERLINK(1)");
    expect(csvCell('a,"b"')).toBe('"a,""b"""');
  });

  it("hashes the exact bytes", async () => {
    expect(await sha256Hex("abc")).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    expect(await sha256Hex(new TextEncoder().encode("abc").buffer as ArrayBuffer)).toBe(await sha256Hex("abc"));
  });
});

describe("route", () => {
  it("opens the comparison with or without a job", () => {
    expect(parseRoute("#/compare")).toEqual({ page: "compare", jobId: null });
    expect(parseRoute("#/compare?job=j%201")).toEqual({ page: "compare", jobId: "j 1" });
  });
});
