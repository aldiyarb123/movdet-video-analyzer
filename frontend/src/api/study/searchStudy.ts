// DIP-75: search-time study — a basic player versus MotionScope.
//
// The facilitator prepares two comparable task sets (A and B), each on its own
// recording (a finished job). Every participant does one set in each condition;
// a 2x2 Latin square alternates both the condition order and which recording is
// used with which condition. Nothing here invents results: trials are recorded
// only when a participant actually runs them. Procedure:
// docs/action-anticipation/search-time-study.md.

export const STUDY_CONFIG_FORMAT = "motionscope-search-study-config-v1";
export const DEFAULT_TIME_LIMIT_S = 300;
export const MAX_PARTICIPANTS = 12;

export const CONDITIONS = ["basic_player", "motionscope"] as const;
export type Condition = (typeof CONDITIONS)[number];

export const CONDITION_LABELS: Record<Condition, string> = {
  basic_player: "Basic player",
  motionscope: "MotionScope",
};

export type SetId = "A" | "B";

/** Labels only; the task text and correct answer are always written by the facilitator. */
export const TASK_KINDS = ["event_time", "participant_object", "hard_negative", "other"] as const;
export type TaskKind = (typeof TASK_KINDS)[number];

export interface StudyTask {
  task_id: string;
  kind: TaskKind;
  question: string;
  /** Shown to the facilitator only, after the answer is submitted. */
  correct_answer: string;
}

export interface TaskSet {
  /** Finished analysis job whose video is shown. */
  job_id: string;
  /** Recording label written to the CSV (no personal data). */
  video: string;
  tasks: StudyTask[];
}

export interface StudyConfig {
  format: typeof STUDY_CONFIG_FORMAT;
  time_limit_s: number;
  sets: Record<SetId, TaskSet>;
}

export interface Block {
  condition: Condition;
  set: SetId;
}

export interface TrialResult {
  participant_id: string;
  condition: Condition;
  set: SetId;
  task_id: string;
  video: string;
  job_id: string;
  /** Wall-clock start (ISO 8601), for the facilitator's log; not exported to the CSV. */
  started_at: string;
  elapsed_s: number;
  answer: string;
  /** Facilitator's decision; null until marked. Always false on timeout or give-up. */
  correct: boolean | null;
  timeout: boolean;
  gave_up: boolean;
}

function emptySet(prefix: SetId): TaskSet {
  return {
    job_id: "",
    video: "",
    tasks: [
      { task_id: `${prefix}1`, kind: "event_time", question: "", correct_answer: "" },
      { task_id: `${prefix}2`, kind: "participant_object", question: "", correct_answer: "" },
      { task_id: `${prefix}3`, kind: "hard_negative", question: "", correct_answer: "No event" },
    ],
  };
}

export function emptyConfig(): StudyConfig {
  return { format: STUDY_CONFIG_FORMAT, time_limit_s: DEFAULT_TIME_LIMIT_S, sets: { A: emptySet("A"), B: emptySet("B") } };
}

export function participantIds(count = MAX_PARTICIPANTS): string[] {
  return Array.from({ length: count }, (_, i) => `P${String(i + 1).padStart(2, "0")}`);
}

/**
 * Condition order and recording assignment for a participant (P01, P02, …).
 * The 2x2 Latin square repeats every four participants:
 *   P01 basic/A → MotionScope/B    P02 MotionScope/A → basic/B
 *   P03 basic/B → MotionScope/A    P04 MotionScope/B → basic/A
 */
export function scheduleFor(participantId: string): [Block, Block] {
  const match = /^P(\d+)$/.exec(participantId);
  if (!match || Number(match[1]) < 1) throw new Error(`Invalid participant ID "${participantId}"; use P01, P02, …`);
  const row = (Number(match[1]) - 1) % 4;
  const first: Condition = row % 2 === 0 ? "basic_player" : "motionscope";
  const second: Condition = first === "basic_player" ? "motionscope" : "basic_player";
  const firstSet: SetId = row < 2 ? "A" : "B";
  const secondSet: SetId = firstSet === "A" ? "B" : "A";
  return [
    { condition: first, set: firstSet },
    { condition: second, set: secondSet },
  ];
}

export interface ConfigIssue {
  level: "error" | "warning";
  message: string;
}

export function checkConfig(config: StudyConfig): ConfigIssue[] {
  const issues: ConfigIssue[] = [];
  const error = (message: string) => issues.push({ level: "error", message });
  const warning = (message: string) => issues.push({ level: "warning", message });

  if (!(config.time_limit_s > 0) || !Number.isFinite(config.time_limit_s)) error("The time limit must be a positive number of seconds.");
  const seen = new Set<string>();
  for (const id of ["A", "B"] as const) {
    const set = config.sets[id];
    if (!set.job_id.trim()) error(`Set ${id}: choose the recording (job).`);
    if (!set.video.trim()) error(`Set ${id}: enter the recording label for the CSV.`);
    if (set.tasks.length === 0) error(`Set ${id}: add at least one task.`);
    set.tasks.forEach((task, index) => {
      const where = `Set ${id}, task ${index + 1}`;
      const taskId = task.task_id.trim();
      if (!taskId) error(`${where}: task ID is required.`);
      else if (seen.has(taskId)) error(`${where}: task ID "${taskId}" is used twice.`);
      seen.add(taskId);
      if (!task.question.trim()) error(`${where}: the question is empty.`);
      if (!task.correct_answer.trim()) error(`${where}: the correct answer is empty.`);
    });
  }
  const { A, B } = config.sets;
  if (A.job_id && A.job_id === B.job_id) {
    error("Sets A and B use the same recording; each condition needs a different, comparable recording.");
  }
  if (A.tasks.length !== B.tasks.length) {
    warning(`Set A has ${A.tasks.length} task(s) and set B ${B.tasks.length}; comparable sets should have the same tasks.`);
  } else {
    A.tasks.forEach((task, index) => {
      if (task.kind !== B.tasks[index].kind) {
        warning(`Task ${index + 1} is '${task.kind}' in set A but '${B.tasks[index].kind}' in set B.`);
      }
    });
  }
  return issues;
}

export function hasConfigErrors(config: StudyConfig): boolean {
  return checkConfig(config).some((issue) => issue.level === "error");
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asTask(value: unknown): StudyTask | null {
  if (!isRecord(value)) return null;
  const { task_id, kind, question, correct_answer } = value;
  if (typeof task_id !== "string" || typeof question !== "string" || typeof correct_answer !== "string") return null;
  return {
    task_id,
    kind: TASK_KINDS.includes(kind as TaskKind) ? (kind as TaskKind) : "other",
    question,
    correct_answer,
  };
}

function asSet(value: unknown): TaskSet | null {
  if (!isRecord(value) || typeof value.job_id !== "string" || typeof value.video !== "string" || !Array.isArray(value.tasks)) {
    return null;
  }
  const tasks = value.tasks.map(asTask);
  if (tasks.some((task) => task === null)) return null;
  return { job_id: value.job_id, video: value.video, tasks: tasks as StudyTask[] };
}

export type ParseConfigResult = { ok: true; config: StudyConfig } | { ok: false; error: string };

/** Read an exported study configuration. */
export function parseConfig(text: string): ParseConfigResult {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return { ok: false, error: "The file is not valid JSON." };
  }
  if (!isRecord(data) || data.format !== STUDY_CONFIG_FORMAT) {
    return { ok: false, error: `The file is not a ${STUDY_CONFIG_FORMAT} configuration.` };
  }
  const sets = isRecord(data.sets) ? data.sets : {};
  const a = asSet(sets.A);
  const b = asSet(sets.B);
  if (!a || !b) return { ok: false, error: "The configuration must contain task sets A and B." };
  const limit = typeof data.time_limit_s === "number" ? data.time_limit_s : DEFAULT_TIME_LIMIT_S;
  return { ok: true, config: { format: STUDY_CONFIG_FORMAT, time_limit_s: limit, sets: { A: a, B: b } } };
}

export function serializeConfig(config: StudyConfig): string {
  return `${JSON.stringify(config, null, 2)}\n`;
}

/** Elapsed seconds between two performance.now() readings, capped at the time limit. */
export function elapsedSeconds(startMs: number, endMs: number, limitS: number): number {
  return Math.min(Math.max(0, (endMs - startMs) / 1000), limitS);
}

export function isTimedOut(startMs: number, nowMs: number, limitS: number): boolean {
  return (nowMs - startMs) / 1000 >= limitS;
}

/** Trials of one participant that are still to be run, in schedule order. */
export function remainingTrials(
  config: StudyConfig,
  participantId: string,
  results: readonly TrialResult[]
): { block: Block; blockIndex: number; task: StudyTask }[] {
  const done = new Set(results.filter((r) => r.participant_id === participantId).map((r) => r.task_id));
  return scheduleFor(participantId).flatMap((block, blockIndex) =>
    config.sets[block.set].tasks
      .filter((task) => !done.has(task.task_id))
      .map((task) => ({ block, blockIndex, task }))
  );
}

// ---- summary ---------------------------------------------------------------

export interface ConditionSummary {
  condition: Condition;
  trials: number;
  participants: number;
  meanElapsedS: number | null;
  medianElapsedS: number | null;
  /** Trials marked correct. */
  correct: number;
  /** Trials with a decision (correct is not null). */
  decided: number;
  /** correct / decided; null when nothing is decided. */
  correctShare: number | null;
  timeouts: number;
  gaveUp: number;
  /** Trials still waiting for the facilitator's decision. */
  unmarked: number;
}

function median(values: number[]): number | null {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

/**
 * Time over all recorded trials of the condition (timeouts count with the time
 * limit; unsuccessful tasks are kept), and the share of correct answers.
 */
export function summarize(results: readonly TrialResult[]): ConditionSummary[] {
  return CONDITIONS.map((condition) => {
    const rows = results.filter((r) => r.condition === condition);
    const times = rows.map((r) => r.elapsed_s);
    const decided = rows.filter((r) => r.correct !== null);
    const correct = decided.filter((r) => r.correct).length;
    return {
      condition,
      trials: rows.length,
      participants: new Set(rows.map((r) => r.participant_id)).size,
      meanElapsedS: times.length ? times.reduce((sum, t) => sum + t, 0) / times.length : null,
      medianElapsedS: median(times),
      correct,
      decided: decided.length,
      correctShare: decided.length ? correct / decided.length : null,
      timeouts: rows.filter((r) => r.timeout).length,
      gaveUp: rows.filter((r) => r.gave_up).length,
      unmarked: rows.length - decided.length,
    };
  });
}

export interface ParticipantRow {
  participant_id: string;
  byCondition: Record<Condition, { trials: number; totalElapsedS: number; correct: number; decided: number }>;
}

/** Per participant and condition, so paired differences stay visible. */
export function participantRows(results: readonly TrialResult[]): ParticipantRow[] {
  const ids = [...new Set(results.map((r) => r.participant_id))].sort();
  return ids.map((participant_id) => {
    const entry = (condition: Condition) => {
      const rows = results.filter((r) => r.participant_id === participant_id && r.condition === condition);
      return {
        trials: rows.length,
        totalElapsedS: rows.reduce((sum, r) => sum + r.elapsed_s, 0),
        correct: rows.filter((r) => r.correct === true).length,
        decided: rows.filter((r) => r.correct !== null).length,
      };
    };
    return { participant_id, byCondition: { basic_player: entry("basic_player"), motionscope: entry("motionscope") } };
  });
}

// ---- CSV -------------------------------------------------------------------

export const CSV_COLUMNS = ["participant_id", "condition", "task_id", "video", "elapsed_s", "answer", "correct", "timeout"] as const;

/** CSV cell: quoted when needed; text starting like a formula is prefixed with ' (as in the alert export). */
export function csvCell(value: string): string {
  const safe = /^\s*[=+\-@]/.test(value) ? `'${value}` : value;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

/** Anonymised results: participant code, condition, task, recording label, time and correctness only. */
export function resultsCsv(results: readonly TrialResult[]): string {
  const lines = [CSV_COLUMNS.join(",")];
  for (const r of results) {
    lines.push(
      [
        r.participant_id,
        r.condition,
        r.task_id,
        r.video,
        r.elapsed_s.toFixed(1),
        r.answer,
        r.correct === null ? "" : r.correct ? "yes" : "no",
        r.timeout ? "yes" : "no",
      ]
        .map(csvCell)
        .join(",")
    );
  }
  return `${lines.join("\r\n")}\r\n`;
}

// ---- browser storage -------------------------------------------------------

const CONFIG_KEY = "motionscope.study.config";
const RESULTS_KEY = "motionscope.study.results";

export function loadConfig(): StudyConfig {
  try {
    const raw = localStorage.getItem(CONFIG_KEY);
    if (!raw) return emptyConfig();
    const parsed = parseConfig(raw);
    return parsed.ok ? parsed.config : emptyConfig();
  } catch {
    return emptyConfig();
  }
}

export function saveConfig(config: StudyConfig): void {
  try {
    localStorage.setItem(CONFIG_KEY, JSON.stringify(config));
  } catch {
    // The configuration can still be exported as a file.
  }
}

export function loadResults(): TrialResult[] {
  try {
    const raw = localStorage.getItem(RESULTS_KEY);
    const data: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(data) ? (data as TrialResult[]) : [];
  } catch {
    return [];
  }
}

/** Throws when storage is unavailable so the screen can tell the facilitator to export now. */
export function saveResults(results: readonly TrialResult[]): void {
  try {
    localStorage.setItem(RESULTS_KEY, JSON.stringify(results));
  } catch {
    throw new Error("Results could not be saved in this browser. Export the CSV now.");
  }
}
