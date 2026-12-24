// DIP-75: search-time study. The facilitator sets up two comparable task sets,
// runs each participant through both conditions in the counterbalanced order and
// exports anonymised results. Basic player = the plain video only; MotionScope =
// the current results viewer (tracks, boxes, forecasts). Item search (DIP-74) is
// not available yet, so the MotionScope condition runs without it.

import { useEffect, useMemo, useRef, useState } from "react";
import {
  CONDITION_LABELS,
  TASK_KINDS,
  checkConfig,
  elapsedSeconds,
  hasConfigErrors,
  isTimedOut,
  loadConfig,
  loadResults,
  parseConfig,
  participantIds,
  participantRows,
  remainingTrials,
  resultsCsv,
  saveConfig,
  saveResults,
  scheduleFor,
  serializeConfig,
  summarize,
  type Block,
  type SetId,
  type StudyConfig,
  type StudyTask,
  type TaskKind,
  type TrialResult,
} from "../../api/study/searchStudy";
import { jobVideoUrl, listJobs, type Job } from "../../api/jobs";
import { openUpload } from "../../navigation";
import ResultsViewer from "../ResultsViewer";
import "../aa/AnnotationScreen.css";
import "./SearchStudy.css";

type Tab = "setup" | "run" | "results";

type Trial = { block: Block; blockIndex: number; task: StudyTask };

type Phase =
  | { kind: "idle" }
  | { kind: "ready"; trial: Trial }
  | { kind: "running"; trial: Trial; startMs: number; startedAt: string }
  | { kind: "marking"; result: TrialResult; task: StudyTask };

const KIND_LABELS: Record<TaskKind, string> = {
  event_time: "Event and time",
  participant_object: "Participant and object",
  hard_negative: "Hard negative (no event)",
  other: "Other",
};

function download(text: string, fileName: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  link.click();
  URL.revokeObjectURL(url);
}

function seconds(value: number | null): string {
  return value === null ? "—" : `${value.toFixed(1)} s`;
}

function share(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

function clock(totalSeconds: number): string {
  const s = Math.max(0, Math.ceil(totalSeconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// ---- setup ------------------------------------------------------------------

function TaskSetEditor({
  id,
  config,
  jobs,
  onChange,
}: {
  id: SetId;
  config: StudyConfig;
  jobs: Job[];
  onChange: (config: StudyConfig) => void;
}) {
  const set = config.sets[id];
  const update = (changes: Partial<typeof set>) => onChange({ ...config, sets: { ...config.sets, [id]: { ...set, ...changes } } });
  const updateTask = (index: number, changes: Partial<StudyTask>) =>
    update({ tasks: set.tasks.map((task, i) => (i === index ? { ...task, ...changes } : task)) });
  const knownJob = jobs.some((job) => job.id === set.job_id);

  return (
    <section className="resultsCard">
      <h2>Task set {id}</h2>
      <div className="fieldGrid">
        <label>
          Recording (finished job)
          <select value={set.job_id} onChange={(event) => update({ job_id: event.target.value })}>
            <option value="">Choose…</option>
            {set.job_id && !knownJob && <option value={set.job_id}>{set.job_id} (not in the job list)</option>}
            {jobs.map((job) => (
              <option key={job.id} value={job.id}>
                {job.filename} · {job.id}
              </option>
            ))}
          </select>
        </label>
        <label>
          Recording label in CSV
          <input value={set.video} onChange={(event) => update({ video: event.target.value })} placeholder="S002_R03" />
        </label>
      </div>
      {set.tasks.map((task, index) => (
        <div key={index} className="studyTaskEditor">
          <div className="fieldGrid">
            <label>
              Task ID
              <input value={task.task_id} onChange={(event) => updateTask(index, { task_id: event.target.value })} />
            </label>
            <label>
              Kind
              <select value={task.kind} onChange={(event) => updateTask(index, { kind: event.target.value as TaskKind })}>
                {TASK_KINDS.map((kind) => (
                  <option key={kind} value={kind}>
                    {KIND_LABELS[kind]}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label className="notesLabel">
            Question shown to the participant
            <textarea
              rows={2}
              value={task.question}
              onChange={(event) => updateTask(index, { question: event.target.value })}
              placeholder="e.g. Find the moment when the backpack is handed over. Answer with the video time."
            />
          </label>
          <label className="notesLabel">
            Correct answer (facilitator only)
            <input
              value={task.correct_answer}
              onChange={(event) => updateTask(index, { correct_answer: event.target.value })}
              placeholder="e.g. 00:42 ± 2 s"
            />
          </label>
          <button
            type="button"
            className="linkButton dangerLink"
            onClick={() => update({ tasks: set.tasks.filter((_, i) => i !== index) })}
          >
            Remove task
          </button>
        </div>
      ))}
      <button
        type="button"
        className="secondaryButton"
        onClick={() =>
          update({ tasks: [...set.tasks, { task_id: `${id}${set.tasks.length + 1}`, kind: "other", question: "", correct_answer: "" }] })
        }
      >
        + Task
      </button>
    </section>
  );
}

// ---- run --------------------------------------------------------------------

function ConditionPlayer({ condition, jobId }: { condition: Block["condition"]; jobId: string }) {
  if (condition === "basic_player") {
    return (
      <div className="basicPlayer">
        <video src={jobVideoUrl(jobId)} controls preload="auto" playsInline />
      </div>
    );
  }
  return <ResultsViewer jobId={jobId} />;
}

export default function SearchStudyScreen() {
  const [tab, setTab] = useState<Tab>("setup");
  const [config, setConfig] = useState<StudyConfig>(loadConfig);
  const [results, setResults] = useState<TrialResult[]>(loadResults);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [jobsError, setJobsError] = useState("");
  const [participant, setParticipant] = useState("P01");
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [answer, setAnswer] = useState("");
  const [now, setNow] = useState(0);
  const [revealed, setRevealed] = useState(false);
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const importRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let active = true;
    listJobs().then(
      (list) => active && setJobs(list.filter((job) => job.status === "done")),
      (error: unknown) => active && setJobsError(error instanceof Error ? error.message : "The job list is unavailable.")
    );
    return () => {
      active = false;
    };
  }, []);

  const issues = useMemo(() => checkConfig(config), [config]);
  const configReady = !hasConfigErrors(config);
  const remaining = useMemo(() => (configReady ? remainingTrials(config, participant, results) : []), [config, participant, results, configReady]);
  const summary = useMemo(() => summarize(results), [results]);
  const perParticipant = useMemo(() => participantRows(results), [results]);

  function changeConfig(next: StudyConfig) {
    setConfig(next);
    saveConfig(next);
  }

  function storeResults(next: TrialResult[]) {
    setResults(next);
    try {
      saveResults(next);
    } catch (error) {
      setMessage({ kind: "error", text: error instanceof Error ? error.message : "Results could not be saved." });
    }
  }

  function finish(kind: "submit" | "timeout" | "give_up") {
    if (phase.kind !== "running") return;
    const { trial, startMs, startedAt } = phase;
    const set = config.sets[trial.block.set];
    const end = performance.now();
    const timeout = kind === "timeout";
    const result: TrialResult = {
      participant_id: participant,
      condition: trial.block.condition,
      set: trial.block.set,
      task_id: trial.task.task_id,
      video: set.video,
      job_id: set.job_id,
      started_at: startedAt,
      elapsed_s: timeout ? config.time_limit_s : elapsedSeconds(startMs, end, config.time_limit_s),
      answer: kind === "give_up" ? "" : answer.trim(),
      correct: kind === "submit" ? null : false,
      timeout,
      gave_up: kind === "give_up",
    };
    storeResults([...results, result]);
    setAnswer("");
    setRevealed(false);
    setPhase({ kind: "marking", result, task: trial.task });
  }

  // The timer only drives the countdown and the timeout; elapsed time is
  // measured from performance.now() at start and submit.
  const finishRef = useRef(finish);
  useEffect(() => {
    finishRef.current = finish;
  });
  useEffect(() => {
    if (phase.kind !== "running") return;
    const timer = setInterval(() => {
      const current = performance.now();
      setNow(current);
      if (isTimedOut(phase.startMs, current, config.time_limit_s)) finishRef.current("timeout");
    }, 200);
    return () => clearInterval(timer);
  }, [phase, config.time_limit_s]);

  function mark(correct: boolean) {
    if (phase.kind !== "marking") return;
    const target = phase.result;
    storeResults(
      results.map((r) =>
        r.participant_id === target.participant_id && r.task_id === target.task_id ? { ...r, correct } : r
      )
    );
    setPhase({ kind: "idle" });
  }

  function setCorrect(row: TrialResult, correct: boolean | null) {
    storeResults(
      results.map((r) => (r.participant_id === row.participant_id && r.task_id === row.task_id ? { ...r, correct } : r))
    );
  }

  async function importConfig(input: File | undefined) {
    if (importRef.current) importRef.current.value = "";
    if (!input) return;
    const parsed = parseConfig(await input.text());
    if (!parsed.ok) {
      setMessage({ kind: "error", text: `${input.name} was not imported: ${parsed.error}` });
      return;
    }
    changeConfig(parsed.config);
    setMessage({ kind: "ok", text: `Imported ${input.name}.` });
  }

  function deleteParticipant(id: string) {
    if (!window.confirm(`Delete all recorded trials of ${id}? Export the CSV first if you need them.`)) return;
    storeResults(results.filter((r) => r.participant_id !== id));
  }

  const running = phase.kind === "running" || phase.kind === "ready";
  const schedule = scheduleFor(participant);
  const next = remaining[0];

  return (
    <div className="annotationPage studyPage">
      <div className="resultsHeading">
        <div>
          <h1>Search-time study</h1>
          <p>
            Basic player versus MotionScope on comparable recordings. Anonymous participants (P01…), counterbalanced
            order. Item search (DIP-74) is not available yet; the MotionScope condition runs without it.
          </p>
        </div>
      </div>

      <div className="sourceTabs" role="tablist">
        {(["setup", "run", "results"] as const).map((value) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={tab === value}
            className={tab === value ? "sourceTab active" : "sourceTab"}
            disabled={running && value !== "run"}
            onClick={() => setTab(value)}
          >
            {value === "setup" ? "1. Setup (facilitator)" : value === "run" ? "2. Run" : "3. Results"}
          </button>
        ))}
      </div>

      {message && (
        <p className={message.kind === "error" ? "errorText" : "okText"} role="status">
          {message.text}
        </p>
      )}

      {tab === "setup" && (
        <>
          <section className="resultsCard">
            <h2>Study</h2>
            <div className="fieldGrid">
              <label>
                Time limit per task (s)
                <input
                  type="number"
                  min="10"
                  step="10"
                  value={config.time_limit_s}
                  onChange={(event) => changeConfig({ ...config, time_limit_s: Number(event.target.value) })}
                />
              </label>
            </div>
            <div className="fileActions">
              <button
                type="button"
                className="secondaryButton"
                onClick={() => download(serializeConfig(config), "search-study-config.json", "application/json")}
              >
                Export configuration
              </button>
              <button type="button" className="secondaryButton" onClick={() => importRef.current?.click()}>
                Import configuration…
              </button>
              <input
                ref={importRef}
                type="file"
                accept=".json,application/json"
                className="hiddenInput"
                onChange={(event) => void importConfig(event.target.files?.[0])}
              />
              <button type="button" className="linkButton" onClick={openUpload}>
                Leave the study screen
              </button>
            </div>
            {jobsError && <p className="errorText">Job list unavailable: {jobsError}</p>}
            <p className="hint">
              Use two different, comparable recordings (similar length, people and events) with the same kinds of
              tasks. Each participant does set A in one condition and set B in the other. The configuration is kept in
              this browser; export it to move it to another computer.
            </p>
          </section>

          <div className="studySets">
            <TaskSetEditor id="A" config={config} jobs={jobs} onChange={changeConfig} />
            <TaskSetEditor id="B" config={config} jobs={jobs} onChange={changeConfig} />
          </div>

          <section className="resultsCard">
            <h2>Check</h2>
            {issues.length === 0 && <p className="okText">The study is ready to run.</p>}
            <ul className="issueList">
              {issues.map((issue) => (
                <li key={issue.message} className={issue.level}>
                  {issue.message}
                </li>
              ))}
            </ul>
          </section>
        </>
      )}

      {tab === "run" && (
        <>
          {!configReady && <p className="errorText">Complete the setup first (see the Check list in Setup).</p>}
          {configReady && phase.kind === "idle" && (
            <section className="resultsCard">
              <h2>Participant</h2>
              <div className="fieldGrid">
                <label>
                  Anonymous ID
                  <select value={participant} onChange={(event) => setParticipant(event.target.value)}>
                    {participantIds().map((id) => (
                      <option key={id} value={id}>
                        {id}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <p>
                Order for {participant}:{" "}
                {schedule.map((block, index) => (
                  <span key={index}>
                    {index > 0 && " → "}
                    <strong>{CONDITION_LABELS[block.condition]}</strong> with set {block.set} ({config.sets[block.set].video})
                  </span>
                ))}
              </p>
              {next ? (
                <>
                  <p className="hint">
                    {remaining.length} task(s) left. Next: block {next.blockIndex + 1}, {CONDITION_LABELS[next.block.condition]},
                    task {next.task.task_id}.
                  </p>
                  <button type="button" className="primaryButton compact" onClick={() => setPhase({ kind: "ready", trial: next })}>
                    Prepare next task
                  </button>
                </>
              ) : (
                <p className="okText">All tasks of {participant} are recorded.</p>
              )}
              <p className="hint">Do not type names anywhere. Answers are exported as typed.</p>
            </section>
          )}

          {(phase.kind === "ready" || phase.kind === "running") && (
            <section className="resultsCard studyTask">
              <div className="studyTaskHeading">
                <div>
                  <strong>
                    {participant} · block {phase.trial.blockIndex + 1} · {CONDITION_LABELS[phase.trial.block.condition]}
                  </strong>{" "}
                  · task {phase.trial.task.task_id}
                </div>
                {phase.kind === "running" && (
                  <span className="studyTimer" aria-live="off">
                    {clock(config.time_limit_s - Math.max(0, now - phase.startMs) / 1000)} left
                  </span>
                )}
              </div>

              {phase.kind === "ready" ? (
                <>
                  <p>The recording is loading in the background. Start when the participant is ready.</p>
                  <div className="rowActions">
                    <button
                      type="button"
                      className="primaryButton compact"
                      onClick={() => {
                        const start = performance.now();
                        setNow(start);
                        setAnswer("");
                        setPhase({ kind: "running", trial: phase.trial, startMs: start, startedAt: new Date().toISOString() });
                      }}
                    >
                      Start task
                    </button>
                    <button type="button" className="linkButton" onClick={() => setPhase({ kind: "idle" })}>
                      Cancel
                    </button>
                  </div>
                </>
              ) : (
                <>
                  <p className="studyQuestion">{phase.trial.task.question}</p>
                  <form
                    className="studyAnswer"
                    onSubmit={(event) => {
                      event.preventDefault();
                      if (answer.trim()) finish("submit");
                    }}
                  >
                    <input value={answer} onChange={(event) => setAnswer(event.target.value)} placeholder="Your answer" aria-label="Answer" />
                    <button type="submit" className="primaryButton compact" disabled={!answer.trim()}>
                      Submit answer
                    </button>
                    <button type="button" className="linkButton" onClick={() => finish("give_up")}>
                      Give up
                    </button>
                  </form>
                </>
              )}

              {/* Mounted while "ready" (hidden) so loading is not timed; a new player per task. */}
              <div className={phase.kind === "ready" ? "studyPlayer preloading" : "studyPlayer"} aria-hidden={phase.kind === "ready"}>
                <ConditionPlayer
                  key={`${participant}-${phase.trial.task.task_id}`}
                  condition={phase.trial.block.condition}
                  jobId={config.sets[phase.trial.block.set].job_id}
                />
              </div>
            </section>
          )}

          {phase.kind === "marking" && (
            <section className="resultsCard">
              <h2>
                {phase.result.participant_id} · task {phase.result.task_id} recorded
              </h2>
              <p>
                Time: <strong>{phase.result.elapsed_s.toFixed(1)} s</strong>
                {phase.result.timeout && " · time limit reached"}
                {phase.result.gave_up && " · gave up"}
              </p>
              <p>
                Answer: <strong>{phase.result.answer || "—"}</strong>
              </p>
              {phase.result.correct === false ? (
                <>
                  <p className="hint">Recorded as not correct.</p>
                  <button type="button" className="primaryButton compact" onClick={() => setPhase({ kind: "idle" })}>
                    Continue
                  </button>
                </>
              ) : (
                <>
                  {revealed ? (
                    <p>
                      Correct answer: <strong>{phase.task.correct_answer}</strong>
                    </p>
                  ) : (
                    <button type="button" className="secondaryButton" onClick={() => setRevealed(true)}>
                      Show correct answer (facilitator)
                    </button>
                  )}
                  <div className="rowActions">
                    <button type="button" className="primaryButton compact" disabled={!revealed} onClick={() => mark(true)}>
                      Correct
                    </button>
                    <button type="button" className="secondaryButton" disabled={!revealed} onClick={() => mark(false)}>
                      Not correct
                    </button>
                  </div>
                </>
              )}
            </section>
          )}
        </>
      )}

      {tab === "results" && (
        <>
          <section className="resultsCard">
            <h2>Summary by condition</h2>
            {results.length === 0 && <p className="emptyText">No trials recorded yet.</p>}
            <table className="studyTable">
              <thead>
                <tr>
                  <th>Condition</th>
                  <th>Participants</th>
                  <th>Trials</th>
                  <th>Mean time</th>
                  <th>Median time</th>
                  <th>Correct</th>
                  <th>Timeouts</th>
                  <th>Gave up</th>
                  <th>Unmarked</th>
                </tr>
              </thead>
              <tbody>
                {summary.map((row) => (
                  <tr key={row.condition}>
                    <td>{CONDITION_LABELS[row.condition]}</td>
                    <td>{row.participants}</td>
                    <td>{row.trials}</td>
                    <td>{seconds(row.meanElapsedS)}</td>
                    <td>{seconds(row.medianElapsedS)}</td>
                    <td>
                      {row.correct}/{row.decided} ({share(row.correctShare)})
                    </td>
                    <td>{row.timeouts}</td>
                    <td>{row.gaveUp}</td>
                    <td>{row.unmarked}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="hint">
              Times include every recorded trial; a timeout counts with the time limit. With 5–8 participants this is a
              pilot: report the numbers and individual results, not statistical significance.
            </p>
            <div className="fileActions">
              <button
                type="button"
                className="primaryButton compact"
                disabled={results.length === 0}
                onClick={() => download(resultsCsv(results), "search-time-study.csv", "text/csv")}
              >
                Export CSV
              </button>
              {summary.some((row) => row.unmarked > 0) && <span className="errorText">Some trials are not marked yet.</span>}
            </div>
          </section>

          <section className="resultsCard">
            <h2>By participant</h2>
            <table className="studyTable">
              <thead>
                <tr>
                  <th>Participant</th>
                  <th>Basic player: total time · correct</th>
                  <th>MotionScope: total time · correct</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {perParticipant.map((row) => (
                  <tr key={row.participant_id}>
                    <td>{row.participant_id}</td>
                    {(["basic_player", "motionscope"] as const).map((condition) => {
                      const cell = row.byCondition[condition];
                      return (
                        <td key={condition}>
                          {cell.trials ? `${cell.totalElapsedS.toFixed(1)} s · ${cell.correct}/${cell.decided} (${cell.trials} task(s))` : "—"}
                        </td>
                      );
                    })}
                    <td>
                      <button type="button" className="linkButton dangerLink" onClick={() => deleteParticipant(row.participant_id)}>
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          <section className="resultsCard">
            <h2>All trials</h2>
            <table className="studyTable">
              <thead>
                <tr>
                  <th>Participant</th>
                  <th>Condition</th>
                  <th>Task</th>
                  <th>Video</th>
                  <th>Time</th>
                  <th>Answer</th>
                  <th>Correct</th>
                  <th>Timeout</th>
                </tr>
              </thead>
              <tbody>
                {results.map((row) => (
                  <tr key={`${row.participant_id}-${row.task_id}`}>
                    <td>{row.participant_id}</td>
                    <td>{CONDITION_LABELS[row.condition]}</td>
                    <td>{row.task_id}</td>
                    <td>{row.video}</td>
                    <td>{row.elapsed_s.toFixed(1)} s</td>
                    <td>{row.gave_up ? "(gave up)" : row.answer}</td>
                    <td>
                      {row.timeout || row.gave_up ? (
                        "no"
                      ) : (
                        <select
                          value={row.correct === null ? "" : row.correct ? "yes" : "no"}
                          onChange={(event) => setCorrect(row, event.target.value === "" ? null : event.target.value === "yes")}
                          aria-label={`Correct for ${row.participant_id} ${row.task_id}`}
                        >
                          <option value="">not marked</option>
                          <option value="yes">yes</option>
                          <option value="no">no</option>
                        </select>
                      )}
                    </td>
                    <td>{row.timeout ? "yes" : "no"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </>
      )}
    </div>
  );
}
