# DIP-62 usability test: forecast log and evidence review

Purpose: check that people outside the development team can follow the end-to-end path
**source/object → alert → log → video before/after → review → export** (DIP-62
acceptance criterion 4). The earlier DIP-21 test ([../usability/test-plan.md](../usability/test-plan.md))
covered upload/results; this test covers the anticipation screens.

**Status: conducted on 24 December 2026 with adapted tasks** (see
[Results](#results-24-december-2026)). The original tasks T1–T10 below, which need real
alerts, were **not** conducted: they require an installed trained GRU artifact, and none was
available (without weights no alert can be created). They remain the plan for a session
once a trained model is installed.

## Prerequisites

- Backend from `main` with DIP-60, `MOVDET_PROCESSOR=pipeline`, an installed trained GRU
  artifact (`GET /api/anticipation/models` → `available`). **Without weights alerts
  cannot be created (HTTP 503), so the session cannot run end to end.**
- Frontend `npm run dev` (or the Docker web container), Chrome/Edge/Firefox.
- Prepared new recordings (team members only, consented, not committed to Git):
  one pickup, one handover, one negative case (e.g. a cancelled pickup). Processed once
  with forecasting and "Save alerts and evidence clips" enabled, so the log contains
  alerts with clips before the session starts. Note the job IDs.
- Clear facilitator notes; no personal data about participants is recorded.

## Participants

At least **3 participants outside the development team**, basic computer skills, no
prior use of MotionScope. Identify them only as P01, P02, P03, …

## Session (about 20 minutes)

1. Introduction (2 min): "We are testing the software, not you. Please think aloud."
   Explain that a forecast is an expectation for the next seconds, not a confirmed
   event, and that the score is not a percentage.
2. Tasks below; the facilitator does not help unless the participant is stuck for
   more than 2 minutes (then record an assist).
3. SUS questionnaire.
4. Short debrief: "What was confusing? What did you expect to see?"

## Tasks and success criteria

| # | Task given to the participant | Counts as success |
|---|---|---|
| T1 | "Start an analysis of the prepared recording with forecasting and alert saving turned on for backpacks." | Forecast mode with features, forecasting and "Save alerts" enabled, backpack selected, job created (or the facilitator confirms the existing prepared job if weights limit re-runs) |
| T2 | "Find the alerts of this recording in the alert log." | Opens "Alert log" and filters by run (job ID) or source kind + time so that only this recording's alerts are listed |
| T3 | "Show only pickup alerts from today." | Uses Action = pickup and an "Issued since" bound; the list updates; after a page reload the same filters are still applied |
| T4 | "Open the first pickup alert and show the moment the forecast was issued." | Opens the alert; the clip is at the orange marker (or uses "Go to forecast moment") |
| T5 | "Show what happened before and after that moment." | Plays/seeks before and after the marker; can say how many seconds of evidence exist before and after |
| T6 | "Tell me the forecast's score and threshold, the model version and when it was issued." | Reads score and threshold from "First forecast (immutable)" (not as a percentage), model version and issue time |
| T7 | "Mark this alert as rejected (or confirmed) with a note." | Saves the review; the new status and revision are shown in the history |
| T8 | "Open the original recording at this moment." (file alerts) | Uses "open the recording at … s"; the results viewer opens at that time |
| T9 | "Export all alerts that match the current filters as CSV." | Uses "CSV · all pages"; a file is downloaded; reads the success message |
| T10 | "Find a negative example: a recording where nothing was picked up." | Opens the negative recording's job; finds no saved alert, and in "Forecasts" sees no-event / insufficient-data counts rather than an alert |

Record for each task: success (yes / with assist / no), time in seconds, errors,
quotes.

## SUS questionnaire

Scale: 1 = strongly disagree … 5 = strongly agree.

1. I think that I would like to use this system frequently.
2. I found the system unnecessarily complex.
3. I thought the system was easy to use.
4. I think that I would need the support of a technical person to be able to use this system.
5. I found the various functions in this system were well integrated.
6. I thought there was too much inconsistency in this system.
7. I would imagine that most people would learn to use this system very quickly.
8. I found the system very cumbersome to use.
9. I felt very confident using the system.
10. I needed to learn a lot of things before I could get going with this system.

Scoring: odd items contribute (answer − 1), even items contribute (5 − answer); the sum
× 2.5 gives 0–100. The project target (NFR-04) is an average of at least 68.

## Results (24 December 2026)

### Setup

- Three participants: students who are not members of the development team, identified only
  as P01, P02 and P03. No personal data was recorded.
- The system was used without a trained anticipation model, so the alert log contained no
  alerts. The tasks were adapted to what the current system can show.
- The original tasks T1–T10 (real alerts, clips, review) were not conducted.

### Adapted tasks

| # | Task given to the participant |
|---|---|
| T1 | Open the analysis result and find the backpack. |
| T2 | Find who touched or took the backpack, and when. |
| T3 | Go to that moment in the video. |
| T4 | Seek through the video and check that the boxes stay on the people. |
| T5 | Open today's alert log. (The log is empty because no model weights are installed.) |
| T6 | Export CSV (alert log export). |
| T7 | Annotate a moment. |

### Task results

"yes" = completed without help; "with assist" = the facilitator gave a hint. Times are in
seconds. Notes are the facilitator's observations, translated from Russian.

| Participant | Date | T1 | T2 | T3 | T4 | T5 | T6 | T7 | Notes |
|---|---|---|---|---|---|---|---|---|---|
| P01 | 2026-12-24 | yes, 54 | yes, 78 | yes, 39 | yes, 72 | yes, 48 | yes, 36 | yes, 107 | T2: looked for information about the person. T5: saw the empty log and at first thought they had opened the section incorrectly. T6: did not find the export button at once. |
| P02 | 2026-12-24 | yes, 81 | yes, 96 | with assist, 58 | yes, 89 | yes, 64 | yes, 52 | with assist, 133 | T1: did not understand which section holds the processed videos. T2: first clicked the person, not the backpack. T3: did not understand how to go from the object to the moment. T5: no records. T6: searched for a long time for the export button inside the log. T7: did not understand how to place a mark. |
| P03 | 2026-12-24 | yes, 69 | yes, 103 | yes, 46 | yes, 98 | yes, 72 | yes, 44 | yes, 126 | T2: looked for the interaction time. T4: at first thought the box had disappeared. T5: understood that the log was empty. T7: did not notice the annotation controls at once. |

Summary: all 21 task attempts were completed; 19 without help and 2 with an assist (P02 on
T3 and T7). Mean time per task (including assisted attempts): T1 68.0 s, T2 92.3 s,
T3 47.7 s, T4 86.3 s, T5 61.3 s, T6 44.0 s, T7 122.0 s. T7 (annotation) and T2 (who and
when) took longest.

### SUS answers

| Participant | Q1 | Q2 | Q3 | Q4 | Q5 | Q6 | Q7 | Q8 | Q9 | Q10 | SUS score |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P01 | 4 | 2 | 4 | 2 | 5 | 2 | 4 | 2 | 4 | 2 | 77.5 |
| P02 | 3 | 3 | 4 | 3 | 4 | 2 | 4 | 3 | 3 | 3 | 60.0 |
| P03 | 4 | 2 | 4 | 2 | 4 | 2 | 5 | 2 | 4 | 2 | 77.5 |

Scores use the standard formula above, for example P01: odd items (3+3+4+3+3) = 16, even
items (3+3+3+3+3) = 15, (16 + 15) × 2.5 = 77.5. **Mean SUS = 71.7** (215 / 3 = 71.67),
above the NFR-04 target of 68. P02's score (60.0) is below the target. With three
participants and adapted tasks without alerts, this is a pilot result, not a stable
estimate.

### Debrief (translated from Russian)

| Participant | What was convenient | What was confusing | What was missing |
|---|---|---|---|
| P01 | "Watching the video and following objects is convenient. I liked that you can open an object and see information about it." | Did not understand at once where the information about the person's interaction with the backpack was. | Clearer labelling of the export and annotation buttons. |
| P02 | "Watching the video itself is convenient, especially when the boxes around people and items are visible." | "I spent most of the time looking for the right information inside the object and on annotation." | Hints next to the buttons; it was not always clear what would happen after a click. |
| P03 | "I liked object tracking most. You can look at the item itself and then find the moment when something happened to it." | Finding the time mark; the annotation controls. | Faster switching between objects and their related events. |

### Difficulties, fixes and re-checks

Each difficulty has its own row. Fixes are on branch `DIP-62-usability-results`. The re-check
of the same step with a participant is done by the facilitator after the fixes and recorded
in a separate commit; until then the column is empty and no fix is claimed to have solved
the difficulty.

| # | Participant | Step | Difficulty (what happened, quote) | Fix | Commit | Re-check (who, date, result) |
|---|---|---|---|---|---|---|
| D1 | P02 | T1 | Did not understand which section holds the processed videos (81 s). | Header link **Recent analyses** (`#/recent`) scrolls to the list of processed videos, renamed "Recent analyses (processed videos)" with "Open result" buttons. | `bef45d4` | |
| D2 | P01 | T2 | Did not understand at once where the person–backpack interaction was shown; looked for information about the person. | Object events list titled "Who interacted with the item, and when"; each row starts with the time and a plain sentence (e.g. "Person #3 picked up backpack #7"). | `7a1be3c` | |
| D3 | P02 | T2 | First clicked the person, not the backpack. | Clicking a person box or track shows a hint that events are searched per item, with buttons for the items visible in the frame; the hint scrolls into view. | `323f9f1` | |
| D4 | P03 | T2 | Looked for the interaction time (103 s). | Interaction time shown first and enlarged in every event row. | `7a1be3c` | |
| D5 | P02 | T3 | Needed an assist: did not understand how to go from the object to the moment. | Explicit "▶ Go to *t* s" button in every event row. | `7a1be3c` | |
| D6 | P03 | T4 | At first thought the box had disappeared. | Under the player: "Track #N (class) not detected in this frame", with when it was last/next seen. | `ebcc853` | |
| D7 | P01 | T5 | Saw the empty log and at first thought they had opened the section incorrectly. | Empty log explains itself: "No saved alerts", that this is the right page, whether filters or an empty log cause it, and that no trained model is installed (from `GET /api/anticipation/models`). | `5104dab` | |
| D8 | P01 | T6 | Did not find the export button at once. | Export moved to its own "⬇ Export alerts" card with a primary "Download CSV" button; "Export this job's alerts (CSV)" button in the results viewer opens the log filtered to the job. | `5f03a87` | |
| D9 | P02 | T6 | Searched for a long time for the export button inside the alert log. | Same as D8. | `5f03a87` | |
| D10 | P02 | T7 | Needed an assist: did not understand how to place a mark. | First-visit guide "How to mark a moment" (4 steps) on the annotation screen; reopened with "? How to mark a moment". | `03e5b3b` | |
| D11 | P03 | T7 | Did not notice the annotation controls at once. | Same guide names the controls (+ Pickup / + Handover, "Set = frame N", Save / Export); the annotation entry is the primary button "✎ Mark moments (annotate) →". | `03e5b3b`, `f1fbf82` | |
| D12 | P01 | Debrief | Wanted clearer labelling of the export and annotation buttons. | D8 export changes and the prominent annotation entry button. | `5f03a87`, `f1fbf82` | |
| D13 | P02 | Debrief | No hints next to the buttons; "not always clear what will happen after a click". | Tooltips on non-obvious controls in the results viewer, object events and annotation screen, saying what happens on click. | `a7623f9` | |
| D14 | P03 | Debrief | Wanted faster switching between objects and their related events. | Partly: item buttons in the person hint and the per-row jump to the moment. No new navigation between objects was added. | `323f9f1`, `7a1be3c` | |
