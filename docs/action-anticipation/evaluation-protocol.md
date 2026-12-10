
# Action Anticipation Evaluation Protocol

## 1. Purpose

This document defines the evaluation protocol for the Action Anticipation task.

The system predicts two target actions:

- Pickup: a participant picks up an object.
- Handover: an object is transferred from one participant to another.

The evaluation focuses on whether the system predicts an action before the first relevant contact occurs.

## 2. Prediction Horizons

The model must be evaluated at three prediction horizons:

| Horizon | Purpose |
|---|---|
| 0.5 seconds | Short-term anticipation |
| 1.0 second | Primary evaluation horizon |
| 2.0 seconds | Longer-term anticipation |

The 1.0-second horizon is the primary benchmark.

Results for 0.5 and 2.0 seconds must be reported separately.

A forecast with observation_time = t and horizon_s = H asserts
that the target event timestamp falls within the interval
(t, t + H]. The event must occur strictly after the observation
time and no later than the end of the prediction horizon.

The target event timestamp is defined by the action-specific
contact rules in Section 4.

A prediction is considered correct only when the predicted action matches the annotated event and the prediction satisfies the selected temporal evaluation rule.

## 3. Evaluation Metrics

### 3.1 Event Recall

Event Recall measures the proportion of annotated events that were correctly anticipated.

Formula:

Event Recall = TP / (TP + FN)

Where:

- TP: correctly anticipated events.
- FN: annotated events that were not anticipated.

Pickup and Handover recall must be reported separately, as well as together.

### 3.2 False Alerts per Hour

This metric measures how frequently the system produces incorrect action alerts during negative video segments.

Formula:

False Alerts per Hour = Number of False Alerts / Negative Video Duration in Hours

Long recordings without Pickup or Handover events must be included.

Repeated alerts referring to the same event must be grouped using the alert deduplication rule.

### 3.3 Video Lead Time

Video Lead Time measures the time remaining before the annotated target event
on the source video's timeline when a forecast is generated.

Formula:

Video Lead Time = Contact Time - Forecast Issue Time

Where:

- Contact Time: annotated video timestamp of the target event.
- Forecast Issue Time: `issued_at`, the video timestamp when the forecast was generated.

A positive value means the forecast was generated before the target event.

A non-positive value means the forecast was generated at or after the target event.

Report the mean and median Video Lead Time for correctly anticipated events.

Video Lead Time is calculated exclusively on the source video's timeline.
End-to-End System Latency must not be subtracted from this metric because
it is measured using real elapsed time.

### 3.4 End-to-End System Latency

End-to-End System Latency measures the real elapsed time between the Frontend
submitting an observation to the Backend and receiving the corresponding forecast.

Measurement procedure:

1. The Frontend records the start time immediately before sending the observation.
2. The Frontend records the end time immediately after receiving the forecast response.
3. The elapsed duration is calculated using the browser's monotonic
   `performance.now()` timer.

Formula:

System Latency (ms) = Response Received Time - Request Start Time

The measurement includes request transfer, Backend processing, and response
transfer. It excludes time spent capturing or preparing the observation before
the request is submitted and processing the forecast after the response is received.

The Frontend must associate each latency measurement with its corresponding
forecast using a forecast ID or request ID. Latency is recorded separately
from the Backend forecast response because the Frontend only knows the final
elapsed duration after receiving that response.

Report the mean, median, and 95th percentile End-to-End System Latency.
Report latency in milliseconds. Failed and timed-out requests must be counted
and reported separately rather than treated as successful forecast measurements.

### 3.5 Precision

Precision measures how many generated alerts correspond to real annotated events.

Formula:

Precision = TP / (TP + FP)

Where:

- TP: alerts matched to real events.
- FP: alerts that cannot be matched to an annotated event.

### 3.6 F1-score

F1-score combines Precision and Recall.

Formula:

F1 = 2 * Precision * Recall / (Precision + Recall)

If both Precision and Recall are zero, F1 is reported as zero.

## 4. Temporal Matching Rules

Each prediction must be associated with:

- Source video ID.
- Predicted action.
- Participant track IDs.
- Object track ID.
- Prediction horizon.
- Prediction issue timestamp.

A prediction can match an annotated event only if:

1. The predicted action matches the annotated action.
2. The source video matches.
3. The relevant object and participant tracks are consistent when available.
4. The prediction is issued before the annotated first contact.
5. The prediction satisfies the selected prediction-horizon rule.

The first relevant contact is the target event timestamp.

For Pickup, this is the first contact between the participant and the object.

For Handover, this is the first contact between the receiver and the transferred object. The giver's initial contact is not the target timestamp for handover anticipation.

The exact temporal tolerance and event-matching policy must be fixed before final test evaluation.

## 5. Alert Deduplication

Repeated predictions for the same action, object, and participant combination must not be counted as independent events.

The evaluation implementation must define an alert grouping window and document its value.

A grouped alert can match at most one annotated event.

An annotated event can be counted as successfully anticipated only once.

The grouping rule must be identical across all evaluated models.

## 6. Dataset Splitting

Data must be divided into training, validation, and test sets.

The split must be performed by participant, recording session, or original recording before generating frame windows.

Frames from the same original recording must not appear in multiple splits.

The test set must remain excluded from model selection, threshold tuning, and other development decisions.

Long negative recordings must be represented in the evaluation set to measure false alerts per hour.

## 7. Reporting Requirements

The final evaluation report must include:

- Event Recall for Pickup.
- Event Recall for Handover.
- Combined Event Recall.
- Precision.
- F1-score.
- False Alerts per Hour.
- Mean Video Lead Time.
- Median Video Lead Time.
- Mean End-to-End System Latency.
- Median End-to-End System Latency.
- 95th percentile End-to-End System Latency.
- Number of failed and timed-out requests.
- Number of annotated events.
- Number of false alerts.
- Total evaluated video duration.
- Results for each prediction horizon.

All primary metrics must be reported separately for 0.5, 1.0, and 2.0-second horizons.

The 1.0-second results must be highlighted as the primary benchmark.

## 8. Reproducibility

Every evaluation run must record:

- Model version.
- Dataset version.
- Evaluation configuration.
- Prediction threshold.
- Alert deduplication window.
- Prediction horizon.
- Software version or Git commit.
- Evaluation timestamp.

The same evaluation configuration must be used when comparing different models.

## 9. Open Decisions

The following decisions must be agreed upon by the team before final evaluation:

- Exact temporal tolerance for matching predictions to events.
- Prediction score threshold.
- Alert deduplication window.
- Whether matching is performed online or offline.
- Treatment of ambiguous and partially occluded events.
