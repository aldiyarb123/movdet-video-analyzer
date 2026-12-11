# Defense scenario: action anticipation end to end

Draft walkthrough for the defense (DIP-62 acceptance criterion 5). It shows what the
implemented system does on **new recordings**, including **negative cases**, and states
the limits honestly. Every screen named here exists in `main`; behaviour that depends on
trained weights is marked.

## Before the defense

1. Record new clips with team members only (consented; not committed to Git), one
   stationary camera, laptop/backpack/suitcase:
   - **R1 pickup:** a person picks up a backpack from a chair.
   - **R2 handover:** person A hands a laptop to person B.
   - **R3 cancelled:** a person reaches for a suitcase, touches it and leaves it.
   - **R4 attempted handover:** A offers a backpack, B does not take it, A keeps it.
   - **R5 occlusion:** the object is hidden behind a person during the action.
   - **R6 walk past:** people walk past the objects without interacting.
2. Annotate them in the annotation screen (DIP-50) and export the label files.
3. If a trained GRU artifact is installed: process each recording with Forecast mode,
   forecasting and "Save alerts and evidence clips" enabled. Otherwise see
   "Without trained weights" below.

## Walkthrough (about 8 minutes)

| Step | Show | Say |
|---|---|---|
| 1 | Upload screen → Forecast mode: targets, model, horizon 1 s, Save alerts (actions, objects, pre/post-roll) | "Forecasting is opt-in. Only installed models and their trained horizons can be selected." |
| 2 | R1 results: video with tracks; "Forecasts at t" card "Pickup expected in 1 s · issued at frame N"; box highlight on the issuing frame | "A forecast is issued from past frames only. The card ends when its horizon passes; it never turns into 'happened'." |
| 3 | Seek backwards and forwards in R1 | "Seeking never reveals forecasts from later frames; the issue time and score of the first forecast stay fixed." |
| 4 | Alert log → filter by R1's job, action pickup, since today | "Filters are in the URL; times are the first UTC issue time with an explicit timezone." |
| 5 | Open the alert: clip at the orange marker, before/after, partial coverage if any | "The clip is built from frames observed before and after the forecast; gaps and partial coverage are shown, nothing is interpolated." |
| 6 | First forecast panel: score and threshold, model version, data quality; context: peak and count | "The score is a softmax output compared with a validation threshold, not a probability. Peak and repeats are context only." |
| 7 | Review: mark R1's alert confirmed with a note | "A person reviews the evidence; the review is versioned and separate from the prediction." |
| 8 | R2 handover alert: two person IDs | "For handover the target is the receiver's first contact; person IDs are tracker identities, not inferred roles." |
| 9 | Negative cases R3, R4, R6: no saved alert; forecast summary shows no-event and below-threshold counts; if an alert appears, show how review marks it rejected | "No event and a cancelled action must not produce a confirmed incident. False alerts are reviewed and counted, not hidden." |
| 10 | R5 occlusion: candidates panel "Insufficient data" with reasons (missing detection, inactive candidate, possible ID switch) | "Insufficient data is a different state from no event: the model did not run on unready windows." |
| 11 | Export CSV of the reviewed alerts | "Exports are paged with the same filters and contain the complete first forecast." |
| 12 | Live camera (DIP-59/61): frames with boxes; cover the camera → reconnecting, cards cleared | "Old data is never shown as current; a new connection drops all forecasts." |

## Without trained weights (current state)

At the time of writing no trained GRU weights are installed:

- `GET /api/anticipation/models` → `model_unavailable`; enabling forecasting or alerts
  returns **HTTP 503 `model_not_found`**, shown in readable form in the UI (show this).
- The alert log is empty ("No alerts yet …"); show the filters, URL persistence, export
  of an empty result and the error state with the backend stopped.
- Show the unit tests that cover alerts, clip states, review conflicts, exports and the
  immutable first forecast with schema-valid fixtures (`npm test`).
- Say clearly: "The pipeline, history and screens are integrated and tested; action
  quality and live alerts can only be demonstrated after the trained model is
  delivered and independently evaluated (DIP-57/DIP-63)."

## Limits to state

- Forecast scores are not calibrated probabilities (`softmax_score_not_verified_probability`).
- Evidence clips use sampled preview frames (up to 10 Hz) and may be partial; they are
  not a full-rate CCTV archive.
- Reviewer labels are typed, not authenticated; the local API has no user accounts.
- Usability results are reported only from the sessions in [usability-test.md](usability-test.md).
