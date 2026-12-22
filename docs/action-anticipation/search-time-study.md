# DIP-75: search time in a basic player and MotionScope

Issue: [DIP-75](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-75) (part of DIP-66).
Owner: Asylkhan (coordinates usability; all members help run sessions).
Branch: `DIP-75-search-time-study`.

Purpose: measure how long people need to find and identify an interaction in recorded
footage, and whether they answer correctly, with a basic video player and with
MotionScope. This follows the comparison task in
[problem-validation.md](../orchestration/problem-validation.md) and the team playbook.

**Status: not yet conducted.** The result tables at the end are templates. Results are
recorded only after real sessions, in a separate commit. Do not fill in expected or
invented values.

## Honest limits

- **Item search (DIP-74) is not available yet.** The MotionScope condition uses the current
  results viewer only: video with track boxes, the track list (moving/stationary), and
  forecast panels if the job has forecasts. Results of this study therefore describe
  MotionScope without item search and must be reported that way.
- No trained GRU is installed yet, so jobs normally have no forecasts or alerts; the
  MotionScope condition then relies on tracks and boxes.
- 5–8 participants give a pilot result. Report counts, mean/median times, correct shares
  and individual results; do not claim statistical significance.
- The basic player stands in for a simple NVR/file player (play, pause, seek, speed). It is
  not a specific commercial NVR product.

## Conditions

| Condition (`condition` in CSV) | What the participant sees |
|---|---|
| `basic_player` | Only the browser's video player for the recording: play/pause, timeline, time display. No boxes, track list, forecasts, search or job details |
| `motionscope` | The MotionScope results viewer for the same kind of recording: video with track boxes, frame stepping, track list, forecast panels when present. Navigation that leaves the task is hidden |

## Recordings and tasks (prepared by the facilitator)

1. Choose **two different, comparable recordings** (set A and set B): similar length,
   number of people, objects, camera view and difficulty. Use team recordings with
   consent; do not commit videos. Process both as finished jobs with `person` and the
   target object classes so the MotionScope condition has tracks.
2. Independently confirm the ground truth for both recordings (ideally with the DIP-76
   label comparison), including the exact times.
3. Write the same three kinds of task for each set. Task text, recording and correct answer
   are entered in the study screen (not hard-coded), so comparable but different recordings
   can be used for the two conditions.

| # | Kind | Draft question (proposal — adapt to the recording) | Correct answer format |
|---|---|---|---|
| 1 | Event and time | "Find the moment when someone picks up (or hands over) the backpack. Answer with the video time." | Time with tolerance, e.g. `00:42 ± 2 s` |
| 2 | Participant and object | "Who took the laptop, and which object did the person at the door carry? Describe them by position or clothing colour." | Description that identifies the person/object, e.g. `left person, dark jacket; suitcase` |
| 3 | Hard negative | "Was the suitcase handed over to another person? If yes, give the time." | `No event` (the recording contains no completed handover, e.g. an offer that is taken back) |

Agree before the sessions how strictly answers are judged (time tolerance, which
descriptions identify a person). Do not change the rule between participants.

## Counterbalancing

Each participant does one set in each condition. The order of conditions and the
recording used with each condition follow a 2×2 Latin square that repeats every four
participants:

| Participant | First block | Second block |
|---|---|---|
| P01, P05 | Basic player · set A | MotionScope · set B |
| P02, P06 | MotionScope · set A | Basic player · set B |
| P03, P07 | Basic player · set B | MotionScope · set A |
| P04, P08 | MotionScope · set B | Basic player · set A |

With 5–8 participants the design is fully balanced at 4 or 8; with 5–7 report the
imbalance.

## Running a session (about 20 minutes)

Software: backend from `main` with both jobs finished; frontend `npm run dev`;
open `#/study` (header link "Search study"). The study screen hides the main navigation.

1. **Setup (before the first participant).** In "1. Setup": time limit (default 300 s),
   for set A and set B the job, the recording label written to the CSV (e.g. `S002_R03`, no
   names), and the three tasks (ID, kind, question, correct answer). The "Check" list must
   be empty of errors. Export the configuration as a backup; import it on the computer
   used for the sessions.
2. **Introduction (2 min).** "We are testing the software, not you." Explain the task: read
   the question, find the answer in the video, type it and press "Submit answer". There is a
   time limit; "Give up" is allowed. Let the participant try both players for one minute
   on a different, unrelated clip if available; do not show the study recordings.
3. **Run.** In "2. Run" choose the participant code (P01 …). The screen shows the order.
   For each task:
   - "Prepare next task": the player loads hidden, so loading is not timed.
   - "Start task": the question and player appear and the timer starts.
   - The participant answers and presses "Submit answer" — the time stops here. "Give up"
     records an empty answer, not correct. When the time limit is reached the task stops
     automatically: `elapsed_s` = limit, `timeout = yes`, `correct = no`, and the text
     typed so far is kept as the answer.
   - The facilitator presses "Show correct answer" (out of the participant's view) and marks
     "Correct" or "Not correct". Marking time is not measured.
4. **Debrief (2 min).** "What helped? What was missing?" Write notes without names.
5. After all participants: "3. Results" → check that no trial is unmarked → "Export CSV".

Do not help during a task. If you must intervene, let the task time out or record "Give
up", and note the reason.

## Exported data (`search-time-study.csv`)

| Column | Meaning |
|---|---|
| `participant_id` | Anonymous code P01 … P12; no names are stored anywhere |
| `condition` | `basic_player` or `motionscope` |
| `task_id` | Task ID from the configuration (e.g. `A1`, `B3`) |
| `video` | Recording label from the configuration |
| `elapsed_s` | Seconds from "Start task" to "Submit answer" (one decimal); the time limit on timeout |
| `answer` | Answer as typed (empty on give-up) |
| `correct` | `yes` / `no`; empty if not marked yet; always `no` on timeout or give-up |
| `timeout` | `yes` if the time limit was reached, otherwise `no` |

Trials and the configuration are kept in this browser's local storage until exported.
Export the CSV after every session.

The "Results" tab summarises per condition: trials, participants, mean and median
`elapsed_s` over all trials (timeouts count with the limit), correct answers / marked
trials, timeouts, give-ups and unmarked trials; and per participant the total time and
correct answers in each condition.

## Results (to be filled after the sessions)

Footage: set A ______ (length ____ s), set B ______ (length ____ s). Time limit: ____ s.
Date(s): ______. Answer judging rule: ______.

### Per condition

| Condition | Participants | Trials | Mean time (s) | Median time (s) | Correct / marked | Timeouts | Gave up |
|---|---|---|---|---|---|---|---|
| Basic player | | | | | | | |
| MotionScope (without item search) | | | | | | | |

### Per participant

| Participant | Order | Basic player: total time (s) · correct | MotionScope: total time (s) · correct | Notes |
|---|---|---|---|---|
| P01 | Basic A → MotionScope B | | | |
| P02 | MotionScope A → Basic B | | | |
| P03 | Basic B → MotionScope A | | | |
| P04 | MotionScope B → Basic A | | | |
| P05 | Basic A → MotionScope B | | | |
| P06 | MotionScope A → Basic B | | | |
| P07 | Basic B → MotionScope A | | | |
| P08 | MotionScope B → Basic A | | | |

### Observations

| Participant | Task | What happened (quote, difficulty) | Condition |
|---|---|---|---|
| | | | |

## Code

| Path | Purpose |
|---|---|
| `frontend/src/api/study/searchStudy.ts` | Configuration, counterbalancing, timer helpers, summary, CSV, storage |
| `frontend/src/components/study/SearchStudyScreen.tsx` | Setup, run and results screen (`#/study`) |
| `frontend/src/components/ResultsViewer.tsx` | Navigation callbacks optional so it can be embedded in the study |

Verification: [DIP-75 verification](../evidence/dip-75-verification.md).
