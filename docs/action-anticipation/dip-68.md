# DIP-68: search object events by item and video time

Issue: [DIP-68](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-68). Owner: Alikhan.
Parent: DIP-66. Required for: DIP-74 (Asylkhan: searchable object-event timeline in the viewer).
Uses: [DIP-52](dip-52.md) features, [DIP-60](dip-60.md) alerts and clips, DIP-47/DIP-50 annotations.

## Purpose

One endpoint returns the touches, pickups and handovers of an item (object track and/or category)
in a source-video time interval. Each event has source timestamps, participant track IDs with roles
where known, and a clip reference. Three different kinds of evidence are merged into one model. The
`source` and `review_state` fields always say which kind it is, so a forecast is never presented as
a confirmed event.

| Source | Meaning | Kinds | Requires |
|---|---|---|---|
| `annotation` | Human label from the DIP-50 label file stored for the job. Ground truth only when `review_state = confirmed`. | pickup, handover | `PUT /api/jobs/{id}/annotations` |
| `alert` | DIP-60 model **forecast** (anticipation). `contact_s` is always null; the predicted window, model score and manual review state are given instead. | pickup, handover | job run with `alerts.enabled` |
| `contact` | Touch **detected** from DIP-52 wrist-to-object distances by the rule below. Not reviewed. | touch | job run with `features.enabled` |

If a source is missing for a job, its events are absent, `sources_available.<source>` is `false`,
and `notes` says why. Nothing is inferred from other sources.

## Event model (`ObjectEvent`)

| Field | Type | Meaning |
|---|---|---|
| `event_id` | string | Stable within the job: `annotation-<index>`, `alert-<alert_id>`, `contact-<object>-<person>-<first frame>` |
| `job_id` | string | Job (file analysis) ID |
| `kind` | `touch` \| `pickup` \| `handover` | Event kind (definitions: [event-definitions.md](event-definitions.md)) |
| `source` | `annotation` \| `alert` \| `contact` | Where the event comes from (table above) |
| `review_state` | string | annotation: `confirmed`, `ambiguous`, `review_required`, `review_pending` (draft file); alert: `unreviewed`, `confirmed`, `rejected`, `uncertain` (DIP-62 review); contact: `detected` |
| `object` | `{object_id, object_class}` | Tracker ID of the item in this job and its class (`laptop`, `backpack`, `suitcase`) |
| `participants` | `[{person_id, role}]` | Person tracker IDs. Role `actor` (touch, pickup), `giver`/`receiver` (annotated handover), `null` when unknown (handover forecasts) |
| `time_s` | number | **The time the interval filter uses**: annotation `contact_s`, touch `start_s`, alert `predicted_window.from_s` |
| `start_s` | number \| null | annotation: first contact (the giver's for a handover); touch: first contact sample; alert: null |
| `contact_s` | number \| null | pickup: first contact; handover: **receiver's first contact**; touch: = `start_s`; alert: **always null** |
| `end_s` | number \| null | annotation: completion time; touch: last contact sample; alert: null |
| `start_frame_id`, `end_frame_id` | int \| null | touch: first/last contact frame; alert: first/last forecast frame; annotation: null |
| `predicted_window` | `{from_s, to_s, horizon_s}` \| null | alerts only: the forecast was made at `from_s` and predicts the action before `to_s` |
| `model_score` | number \| null | alerts only: softmax **model score, not a probability** (`score_kind`) |
| `score_kind` | string \| null | `softmax_score_not_verified_probability` for alerts |
| `model_version` | string \| null | alerts only |
| `alert_id` | string \| null | alerts only; open with `GET /api/alerts/{alert_id}` or the UI route `#/alerts/<alert_id>` |
| `clip` | `{state, url}` \| null | alerts with recorded evidence: DIP-60 clip state and `GET /api/alerts/{id}/clip` once `ready`/`partial` (`url` null while `pending`/`encoding`); null when recording was disabled and for annotations/contacts |
| `viewer_url` | string | UI route opening the job viewer at `time_s`: `#/jobs/<job_id>?t=<seconds>` |

All times are seconds of the source video (the job's frame timestamps).

## Interval rule

An event is included when `start_s <= time_s <= end_s`, **both edges inclusive**. A missing
`start_s` or `end_s` leaves that side open (default: the whole video). `time_s` depends on the source:

- annotated pickup: `contact_s`, the first contact;
- annotated handover: `contact_s`, the receiver's first contact (the DIP-47 anticipation target);
- touch: `start_s`;
- alert: the forecast time `predicted_window.from_s`.

A touch that starts before the interval and continues into it is therefore **not** included.

## Touch rule (source `contact`)

A touch is reported when **one person's visible wrist** stays within `touch_max_distance` of the object
box for at least `touch_min_samples` **consecutive** sampled feature frames:

- distance = `person_a_left/right_wrist_distance` (DIP-52): wrist point to object box, divided by the
  image diagonal, 0 when the wrist is inside the box; either wrist may make contact;
- only values whose mask is `true` count; a masked or missing wrist and an absent candidate break the run;
- only single-person candidates are used, so the touch has exactly one known `actor`;
- qualifying runs of the same person and object separated by at most `touch_max_gap_samples`
  non-contact samples are merged into one touch.

| Parameter | Default | Range | Meaning |
|---|---|---|---|
| `touch_max_distance` | 0.02 | 0..0.5 | max wrist-to-box distance / image diagonal (≈ 30 px at 1280×720) |
| `touch_min_samples` | 3 | 1..100 | K consecutive samples (≈ 0.3 s at the default 10 Hz) |
| `touch_max_gap_samples` | 2 | 0..50 | gaps merged into one touch (≈ 0.2 s) |

## Endpoints

### `GET /api/jobs/{job_id}/object-events` (tag `search`)

| Parameter | Default | Meaning |
|---|---|---|
| `object_class` | none | `laptop` \| `backpack` \| `suitcase` |
| `object_id` | none | object tracker ID; give `object_class`, `object_id` or both (both must match) |
| `start_s`, `end_s` | whole video | interval in source seconds, `>= 0`, `start_s <= end_s` |
| `kinds` | `touch,pickup,handover` | comma-separated subset |
| `sources` | `annotation,alert,contact` | comma-separated subset |
| `include_unreviewed` | `false` | also return annotations that are not `confirmed` (marked by `review_state`) |
| `touch_*` | see touch rule | touch rule parameters |

Response: `{job_id, query, events, counts: {by_kind, by_source}, sources_available, notes}`.
Events are sorted by `time_s`, then by kind and source. No file system paths are returned.

| Status | When |
|---|---|
| 200 | Always for a finished job, including an empty `events` list |
| 404 | Unknown job |
| 409 | Job is not finished (queued, running, failed, cancelled) |
| 422 | No `object_class`/`object_id`, `start_s > end_s`, negative times, invalid `kinds`/`sources`, out-of-range touch parameters |

### `PUT` / `GET /api/jobs/{job_id}/annotations` (tag `annotations`)

`PUT` accepts the label file exported by the DIP-50 annotation screen (DIP-47 annotations + `track_ids`):

- it is validated with the DIP-53 `parse_label_file` (schema, times, giver ≠ receiver, every ID mapped);
- every `track_ids` value must be a track in this job's `tracks.json`;
- the file is saved atomically as `data/jobs/<id>/annotations.json`, and a new `PUT` replaces it;
- a file with `"reviewed": false` is stored as a draft, and all its events are `review_pending`.

`GET` returns the stored file.

| Status | When |
|---|---|
| 200 | Stored: `{job_id, annotations, reviewed}` / the stored file |
| 404 | Unknown job; `GET` without stored annotations (`annotations_not_found`) |
| 409 | Job is not finished |
| 413 | Body larger than 2 MiB |
| 422 | `{"code": "invalid_label_file", "errors": [...]}`; the previous file is kept |

Only `pickup` and `handover` annotations with outcome `completed` or `ambiguous` become events.
`no_event` and `cancelled` are not object events.

## Acceptance criteria

| # | Criterion | Implementation | Tests (`tests/test_object_event_search.py`) |
|---|---|---|---|
| 1 | API by item category or object and time interval | `object_event_api.py`, `select()` | `test_filter_by_kinds_sources_and_class`, `test_all_sources_sorted_by_time_with_counts` |
| 2 | Touches, pickups and handovers with source timestamps, participant IDs and clip references | `annotation_events`, `alert_events`, `detect_touches` → `ObjectEvent` | `test_k_close_samples_are_one_touch_with_actor_and_times`, `test_forecasts_stay_alerts_with_review_state_and_no_contact_time`, `test_clip_reference_only_for_alerts_with_a_clip` |
| 3 | Range boundaries | inclusive interval on `time_s` | `test_range_edges_are_inclusive` (both edges, just inside, zero-length, open-ended) |
| 4 | Empty results | 200 with `[]` and zero counts | `test_empty_results_are_200_with_an_empty_list`, `test_missing_sources_are_reported_not_invented` |
| 5 | More than one participant | handover giver/receiver from annotations; `contact_s` = receiver contact | `test_handover_annotation_has_giver_receiver_and_receiver_contact`, `test_forecasts_stay_alerts_with_review_state_and_no_contact_time` (two-person forecast, roles null) |
| 6 | Forecasts never shown as confirmed events | `source`, `review_state`, `contact_s = null`, `predicted_window`, `score_kind` | `test_forecasts_stay_alerts_with_review_state_and_no_contact_time`, `test_unreviewed_annotations_only_on_request_and_marked`, `test_draft_label_file_events_are_review_pending` |
| 7 | Explainable touch rule | `detect_touches` | `test_k_minus_one_close_samples_are_not_a_touch`, `test_masked_wrist_and_absent_candidate_never_count`, `test_short_gaps_merge_and_long_gaps_split_touches`, `test_pair_candidates_and_custom_thresholds` |
| 8 | Annotation store | `validate_label_file`, `save_annotations` | `test_annotations_round_trip`, `test_invalid_label_files_are_rejected`, `test_track_ids_must_exist_in_this_job`, `test_overwrite_keeps_one_valid_file` |
| 9 | Validation and job state | 422 / 404 / 409 | `test_query_validation`, `test_unknown_and_unfinished_jobs`, `test_responses_contain_no_file_system_paths` |
| 10 | Documented example response for Asylkhan | [examples/object-events.example.json](examples/object-events.example.json), generated from the real endpoint | `test_example_response_matches_the_model` (validates it against `ObjectEventResponse`) |

## Example request

```bash
curl -s "http://127.0.0.1:8000/api/jobs/3f9a1c2b7d4e/object-events?object_class=backpack&start_s=0&end_s=30"
```

## Example response

From [examples/object-events.example.json](examples/object-events.example.json) (synthetic data). It contains:

- a detected touch;
- a pickup **forecast** with a ready clip;
- a confirmed **two-person handover** annotation with giver, receiver and the receiver's first contact;
- a two-person handover forecast whose roles are unknown.

The annotated laptop pickup in the same job is not returned, because the query asks for `backpack`.

```json
{
  "job_id": "3f9a1c2b7d4e",
  "query": {
    "object_class": "backpack",
    "object_id": null,
    "start_s": 0.0,
    "end_s": 30.0,
    "kinds": [
      "touch",
      "pickup",
      "handover"
    ],
    "sources": [
      "annotation",
      "alert",
      "contact"
    ],
    "include_unreviewed": false,
    "touch_max_distance": 0.02,
    "touch_min_samples": 3,
    "touch_max_gap_samples": 2
  },
  "events": [
    {
      "event_id": "contact-3-1-150",
      "job_id": "3f9a1c2b7d4e",
      "kind": "touch",
      "source": "contact",
      "review_state": "detected",
      "object": {
        "object_id": 3,
        "object_class": "backpack"
      },
      "participants": [
        {
          "person_id": 1,
          "role": "actor"
        }
      ],
      "time_s": 5.0,
      "start_s": 5.0,
      "contact_s": 5.0,
      "end_s": 5.3,
      "start_frame_id": 150,
      "end_frame_id": 159,
      "predicted_window": null,
      "model_score": null,
      "score_kind": null,
      "model_version": null,
      "alert_id": null,
      "clip": null,
      "viewer_url": "#/jobs/3f9a1c2b7d4e?t=5"
    },
    {
      "event_id": "alert-d29d18bf840f52d9b5f70b195ff93362",
      "job_id": "3f9a1c2b7d4e",
      "kind": "pickup",
      "source": "alert",
      "review_state": "unreviewed",
      "object": {
        "object_id": 3,
        "object_class": "backpack"
      },
      "participants": [
        {
          "person_id": 1,
          "role": "actor"
        }
      ],
      "time_s": 9.0,
      "start_s": null,
      "contact_s": null,
      "end_s": null,
      "start_frame_id": 90,
      "end_frame_id": 90,
      "predicted_window": {
        "from_s": 9.0,
        "to_s": 10.0,
        "horizon_s": 1.0
      },
      "model_score": 0.8,
      "score_kind": "softmax_score_not_verified_probability",
      "model_version": "diagnostic-v1",
      "alert_id": "d29d18bf840f52d9b5f70b195ff93362",
      "clip": {
        "state": "ready",
        "url": "/api/alerts/d29d18bf840f52d9b5f70b195ff93362/clip"
      },
      "viewer_url": "#/jobs/3f9a1c2b7d4e?t=9"
    },
    {
      "event_id": "annotation-1",
      "job_id": "3f9a1c2b7d4e",
      "kind": "handover",
      "source": "annotation",
      "review_state": "confirmed",
      "object": {
        "object_id": 3,
        "object_class": "backpack"
      },
      "participants": [
        {
          "person_id": 1,
          "role": "giver"
        },
        {
          "person_id": 2,
          "role": "receiver"
        }
      ],
      "time_s": 11.5,
      "start_s": 10.0,
      "contact_s": 11.5,
      "end_s": 12.2,
      "start_frame_id": null,
      "end_frame_id": null,
      "predicted_window": null,
      "model_score": null,
      "score_kind": null,
      "model_version": null,
      "alert_id": null,
      "clip": null,
      "viewer_url": "#/jobs/3f9a1c2b7d4e?t=11.5"
    },
    {
      "event_id": "alert-3a4a4d8aed22500aa56b23c025a639ff",
      "job_id": "3f9a1c2b7d4e",
      "kind": "handover",
      "source": "alert",
      "review_state": "unreviewed",
      "object": {
        "object_id": 3,
        "object_class": "backpack"
      },
      "participants": [
        {
          "person_id": 1,
          "role": null
        },
        {
          "person_id": 2,
          "role": null
        }
      ],
      "time_s": 14.0,
      "start_s": null,
      "contact_s": null,
      "end_s": null,
      "start_frame_id": 140,
      "end_frame_id": 140,
      "predicted_window": {
        "from_s": 14.0,
        "to_s": 15.0,
        "horizon_s": 1.0
      },
      "model_score": 0.8,
      "score_kind": "softmax_score_not_verified_probability",
      "model_version": "diagnostic-v1",
      "alert_id": "3a4a4d8aed22500aa56b23c025a639ff",
      "clip": null,
      "viewer_url": "#/jobs/3f9a1c2b7d4e?t=14"
    }
  ],
  "counts": {
    "by_kind": {
      "touch": 1,
      "pickup": 1,
      "handover": 2
    },
    "by_source": {
      "annotation": 1,
      "alert": 2,
      "contact": 1
    }
  },
  "sources_available": {
    "annotation": true,
    "alert": true,
    "contact": true
  },
  "notes": []
}
```

Empty result (`object_class=suitcase&start_s=30&end_s=40`): still 200.

```json
{
  "job_id": "3f9a1c2b7d4e",
  "query": {
    "object_class": "suitcase",
    "object_id": null,
    "start_s": 30.0,
    "end_s": 40.0,
    "kinds": [
      "touch",
      "pickup",
      "handover"
    ],
    "sources": [
      "annotation",
      "alert",
      "contact"
    ],
    "include_unreviewed": false,
    "touch_max_distance": 0.02,
    "touch_min_samples": 3,
    "touch_max_gap_samples": 2
  },
  "events": [],
  "counts": {
    "by_kind": {
      "touch": 0,
      "pickup": 0,
      "handover": 0
    },
    "by_source": {
      "annotation": 0,
      "alert": 0,
      "contact": 0
    }
  },
  "sources_available": {
    "annotation": true,
    "alert": true,
    "contact": true
  },
  "notes": []
}
```

## Limitations

- **Per job only.** Camera sessions and cross-job search are not covered.
- **Touch rule.** It is a geometric proxy in 2D image space. A wrist in front of the object
  (depth) also counts, and the default thresholds are not tuned on labelled data.
- **Two-person forecasts.** Handover forecasts carry two person IDs without roles; roles come only
  from annotations.
- **Annotation tracker IDs.** Annotations map labels to this job's tracker IDs through
  `track_ids`. Re-running a video gives new tracker IDs, so labels are stored per job.
- **Features are read on every request.** `features.jsonl` is scanned per request; a long video
  makes the first query slower (a cache is a follow-up).

## Follow-up for Asylkhan (DIP-50/DIP-74)

- **DIP-50:** switch the annotation screen from `localStorage` to the new endpoint.
  `frontend/src/api/aa/annotations.ts` already reserves an `"api"` store; it should `PUT` the
  exported label file to `/api/jobs/{job_id}/annotations` and `GET` it back.
- **DIP-74:** build the searchable object-event timeline from the example response:
  - one lane per `source`;
  - mark forecasts as predictions, using `predicted_window` and `model_score`, and never as observed events;
  - jump with `viewer_url`;
  - play `clip.url` when present.

## Follow-ups (backend)

- Cross-job and camera-run search: alerts can reuse `AlertStore.page`; touches need stored
  features for camera runs.
- Cache detected touches per job and parameter set.
