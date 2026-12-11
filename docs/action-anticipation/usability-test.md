# DIP-62 usability test: forecast log and evidence review

Purpose: check that people outside the development team can follow the end-to-end path
**source/object → alert → log → video before/after → review → export** (DIP-62
acceptance criterion 4). The earlier DIP-21 test ([../usability/test-plan.md](../usability/test-plan.md))
covered upload/results; this test covers the anticipation screens.

**Status: not yet conducted.** The tables below are templates. Results are recorded
only after real sessions, in a separate commit "DIP-62: Record usability test results".
Do not fill in expected or invented values.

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

## Results (to be filled after the sessions)

### Task results

| Participant | Date | T1 | T2 | T3 | T4 | T5 | T6 | T7 | T8 | T9 | T10 | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| P01 | | | | | | | | | | | | |
| P02 | | | | | | | | | | | | |
| P03 | | | | | | | | | | | | |

### SUS answers

| Participant | Q1 | Q2 | Q3 | Q4 | Q5 | Q6 | Q7 | Q8 | Q9 | Q10 | SUS score |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P01 | | | | | | | | | | | |
| P02 | | | | | | | | | | | |
| P03 | | | | | | | | | | | |

### Difficulties, fixes and re-checks

Record every difficulty; link the fix commit; re-check the same step with a participant
(or the next participant) after the fix.

| Participant | Step | Difficulty (what happened, quote) | Fix | Commit | Re-check (who, date, result) |
|---|---|---|---|---|---|
| | | | | | |
| | | | | | |
| | | | | | |
