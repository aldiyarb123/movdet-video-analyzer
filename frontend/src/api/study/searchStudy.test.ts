import { describe, expect, it } from "vitest";
import { parseRoute } from "../../navigation";
import {
  CSV_COLUMNS,
  DEFAULT_TIME_LIMIT_S,
  checkConfig,
  csvCell,
  elapsedSeconds,
  emptyConfig,
  hasConfigErrors,
  isTimedOut,
  parseConfig,
  participantIds,
  participantRows,
  remainingTrials,
  resultsCsv,
  scheduleFor,
  serializeConfig,
  summarize,
  type StudyConfig,
  type TrialResult,
} from "./searchStudy";

function readyConfig(): StudyConfig {
  const config = emptyConfig();
  for (const id of ["A", "B"] as const) {
    config.sets[id].job_id = `job-${id}`;
    config.sets[id].video = `REC_${id}`;
    config.sets[id].tasks = config.sets[id].tasks.map((task) => ({
      ...task,
      question: `Question ${task.task_id}`,
      correct_answer: task.correct_answer || `Answer ${task.task_id}`,
    }));
  }
  return config;
}

function trial(overrides: Partial<TrialResult>): TrialResult {
  return {
    participant_id: "P01",
    condition: "basic_player",
    set: "A",
    task_id: "A1",
    video: "REC_A",
    job_id: "job-A",
    started_at: "2026-12-22T10:00:00.000Z",
    elapsed_s: 10,
    answer: "00:42",
    correct: true,
    timeout: false,
    gave_up: false,
    ...overrides,
  };
}

describe("counterbalancing", () => {
  it("alternates condition order and recording assignment in a 2x2 Latin square", () => {
    const rows = participantIds(8).map((id) =>
      scheduleFor(id).map((block) => `${block.condition}/${block.set}`).join(" → ")
    );
    expect(rows).toEqual([
      "basic_player/A → motionscope/B",
      "motionscope/A → basic_player/B",
      "basic_player/B → motionscope/A",
      "motionscope/B → basic_player/A",
      "basic_player/A → motionscope/B",
      "motionscope/A → basic_player/B",
      "basic_player/B → motionscope/A",
      "motionscope/B → basic_player/A",
    ]);
  });

  it("gives every participant both conditions and both recordings", () => {
    for (const id of participantIds()) {
      const [first, second] = scheduleFor(id);
      expect(first.condition).not.toBe(second.condition);
      expect(first.set).not.toBe(second.set);
    }
  });

  it("is balanced over any four consecutive participants", () => {
    const blocks = participantIds(4).flatMap((id) => scheduleFor(id));
    const firstBlocks = participantIds(4).map((id) => scheduleFor(id)[0]);
    expect(firstBlocks.filter((b) => b.condition === "basic_player")).toHaveLength(2);
    expect(blocks.filter((b) => b.condition === "motionscope" && b.set === "A")).toHaveLength(2);
    expect(blocks.filter((b) => b.condition === "motionscope" && b.set === "B")).toHaveLength(2);
  });

  it("rejects IDs that are not anonymous codes", () => {
    expect(() => scheduleFor("Alice")).toThrow("Invalid participant ID");
    expect(() => scheduleFor("P00")).toThrow();
    expect(participantIds(3)).toEqual(["P01", "P02", "P03"]);
  });
});

describe("configuration", () => {
  it("starts with three tasks per set, a 5-minute limit and empty questions", () => {
    const config = emptyConfig();
    expect(config.time_limit_s).toBe(DEFAULT_TIME_LIMIT_S);
    expect(DEFAULT_TIME_LIMIT_S).toBe(300);
    expect(config.sets.A.tasks.map((t) => t.kind)).toEqual(["event_time", "participant_object", "hard_negative"]);
    expect(config.sets.B.tasks.map((t) => t.task_id)).toEqual(["B1", "B2", "B3"]);
    expect(config.sets.A.tasks.every((t) => t.question === "")).toBe(true);
    expect(hasConfigErrors(config)).toBe(true);
  });

  it("accepts a complete configuration", () => {
    expect(checkConfig(readyConfig())).toEqual([]);
  });

  it("requires recordings, labels, questions, answers and unique task IDs", () => {
    const config = readyConfig();
    config.sets.A.job_id = "";
    config.sets.B.video = " ";
    config.sets.B.tasks[0].task_id = "A1";
    config.sets.B.tasks[1].question = "";
    config.sets.B.tasks[2].correct_answer = "";
    config.time_limit_s = 0;
    expect(checkConfig(config).map((issue) => issue.message)).toEqual([
      "The time limit must be a positive number of seconds.",
      "Set A: choose the recording (job).",
      "Set B: enter the recording label for the CSV.",
      'Set B, task 1: task ID "A1" is used twice.',
      "Set B, task 2: the question is empty.",
      "Set B, task 3: the correct answer is empty.",
    ]);
  });

  it("refuses the same recording for both conditions and warns about non-comparable sets", () => {
    const config = readyConfig();
    config.sets.B.job_id = "job-A";
    config.sets.B.tasks = config.sets.B.tasks.slice(0, 2);
    const issues = checkConfig(config);
    expect(issues).toContainEqual({
      level: "error",
      message: "Sets A and B use the same recording; each condition needs a different, comparable recording.",
    });
    expect(issues).toContainEqual({
      level: "warning",
      message: "Set A has 3 task(s) and set B 2; comparable sets should have the same tasks.",
    });
  });

  it("round-trips through the exported file and rejects other files", () => {
    const config = readyConfig();
    config.time_limit_s = 180;
    expect(parseConfig(serializeConfig(config))).toEqual({ ok: true, config });
    expect(parseConfig("{").ok).toBe(false);
    expect(parseConfig(JSON.stringify({ format: "other" })).ok).toBe(false);
    expect(parseConfig(JSON.stringify({ format: "motionscope-search-study-config-v1", sets: {} })).ok).toBe(false);
  });
});

describe("timer", () => {
  it("measures from start to submit in seconds, capped at the time limit", () => {
    expect(elapsedSeconds(1000, 43_500, 300)).toBe(42.5);
    expect(elapsedSeconds(0, 400_000, 300)).toBe(300);
    expect(elapsedSeconds(5000, 4000, 300)).toBe(0);
  });

  it("times out when the limit is reached", () => {
    expect(isTimedOut(0, 299_999, 300)).toBe(false);
    expect(isTimedOut(0, 300_000, 300)).toBe(true);
  });
});

describe("trial order", () => {
  it("runs the first block's tasks, then the second block's, skipping recorded ones", () => {
    const config = readyConfig();
    const order = (results: TrialResult[]) =>
      remainingTrials(config, "P02", results).map((t) => `${t.block.condition}:${t.task.task_id}`);
    expect(order([])).toEqual([
      "motionscope:A1", "motionscope:A2", "motionscope:A3",
      "basic_player:B1", "basic_player:B2", "basic_player:B3",
    ]);
    const done = [trial({ participant_id: "P02", task_id: "A1" }), trial({ participant_id: "P01", task_id: "A2" })];
    expect(order(done)[0]).toBe("motionscope:A2");
    expect(order(done)).toHaveLength(5);
  });
});

describe("summary", () => {
  const results = [
    trial({ participant_id: "P01", condition: "basic_player", task_id: "A1", elapsed_s: 60, correct: true }),
    trial({ participant_id: "P01", condition: "basic_player", task_id: "A2", elapsed_s: 300, correct: false, timeout: true, answer: "" }),
    trial({ participant_id: "P01", condition: "basic_player", task_id: "A3", elapsed_s: 90, correct: false }),
    trial({ participant_id: "P01", condition: "motionscope", set: "B", task_id: "B1", elapsed_s: 20, correct: true }),
    trial({ participant_id: "P02", condition: "motionscope", task_id: "A1", elapsed_s: 40, correct: null }),
    trial({ participant_id: "P02", condition: "motionscope", task_id: "A2", elapsed_s: 30, correct: false, gave_up: true, answer: "" }),
  ];

  it("reports mean and median time, correct share, timeouts and unmarked trials per condition", () => {
    const [basic, motionscope] = summarize(results);
    expect(basic).toEqual({
      condition: "basic_player",
      trials: 3,
      participants: 1,
      meanElapsedS: 150,
      medianElapsedS: 90,
      correct: 1,
      decided: 3,
      correctShare: 1 / 3,
      timeouts: 1,
      gaveUp: 0,
      unmarked: 0,
    });
    expect(motionscope).toMatchObject({
      trials: 3,
      participants: 2,
      meanElapsedS: 30,
      medianElapsedS: 30,
      correct: 1,
      decided: 2,
      correctShare: 0.5,
      gaveUp: 1,
      unmarked: 1,
    });
  });

  it("reports empty conditions without inventing values", () => {
    expect(summarize([])[0]).toMatchObject({ trials: 0, meanElapsedS: null, medianElapsedS: null, correctShare: null });
  });

  it("keeps per-participant results for both conditions", () => {
    expect(participantRows(results)).toEqual([
      {
        participant_id: "P01",
        byCondition: {
          basic_player: { trials: 3, totalElapsedS: 450, correct: 1, decided: 3 },
          motionscope: { trials: 1, totalElapsedS: 20, correct: 1, decided: 1 },
        },
      },
      {
        participant_id: "P02",
        byCondition: {
          basic_player: { trials: 0, totalElapsedS: 0, correct: 0, decided: 0 },
          motionscope: { trials: 2, totalElapsedS: 70, correct: 0, decided: 1 },
        },
      },
    ]);
  });
});

describe("CSV export", () => {
  it("has exactly the anonymised columns, including timeout", () => {
    expect([...CSV_COLUMNS]).toEqual(["participant_id", "condition", "task_id", "video", "elapsed_s", "answer", "correct", "timeout"]);
    const csv = resultsCsv([
      trial({ elapsed_s: 42.46 }),
      trial({ task_id: "A2", elapsed_s: 300, answer: "", correct: false, timeout: true }),
      trial({ condition: "motionscope", task_id: "B1", answer: "No event", correct: null }),
    ]);
    expect(csv).toBe(
      "participant_id,condition,task_id,video,elapsed_s,answer,correct,timeout\r\n" +
        "P01,basic_player,A1,REC_A,42.5,00:42,yes,no\r\n" +
        "P01,basic_player,A2,REC_A,300.0,,no,yes\r\n" +
        "P01,motionscope,B1,REC_A,10.0,No event,,no\r\n"
    );
    expect(csv).not.toContain("job-A");
    expect(csv).not.toContain("2026-12-22");
  });

  it("escapes answers and neutralizes formulas", () => {
    expect(csvCell('person 1, "red bag"')).toBe('"person 1, ""red bag"""');
    expect(csvCell("=1+1")).toBe("'=1+1");
    expect(csvCell("-5 s")).toBe("'-5 s");
  });
});

describe("route", () => {
  it("opens the study", () => {
    expect(parseRoute("#/study")).toEqual({ page: "study" });
  });
});
