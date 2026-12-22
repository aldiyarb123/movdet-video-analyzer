"""DIP-68: object event search (annotations, alerts, contacts) and the per-job annotation store."""
from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.backend.alert_models import AlertSettings
from src.backend.app import create_app
from src.backend.config import Settings
from src.backend.object_events import ObjectEventResponse, detect_touches
from src.backend.schemas import AnalysisSettings
from src.vision.interaction_features import FEATURE_NAMES

from test_alerts import forecast

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "docs/action-anticipation/examples/object-events.example.json"
LEFT = FEATURE_NAMES.index("person_a_left_wrist_distance")
RIGHT = FEATURE_NAMES.index("person_a_right_wrist_distance")
TRACKS = [{"id": 1, "class": "person"}, {"id": 2, "class": "person"},
          {"id": 3, "class": "backpack"}, {"id": 5, "class": "laptop"}]


# ---- synthetic inputs ----------------------------------------------------------------------
def candidate(object_id, person_ids, object_class="backpack", left=None, right=None, left_masked=False):
    values, mask = [0.0] * len(FEATURE_NAMES), [False] * len(FEATURE_NAMES)
    for index, value in ((LEFT, left), (RIGHT, right)):
        if value is not None:
            values[index], mask[index] = value, True
    if left_masked:  # a value is present in the array but its mask says missing
        values[LEFT], mask[LEFT] = 0.0, False
    return {"object_id": object_id, "person_ids": list(person_ids), "object_class": object_class,
            "values": values, "mask": mask, "data_quality": [], "history_count": 1, "ready": False}


def frames_for(distances, *, start=0, object_id=3, person=1, **kwargs):
    """One feature frame per sample (10 Hz); None = candidate absent, 'masked' = wrist not visible."""
    frames = []
    for i, d in enumerate(distances, start=start):
        candidates = []
        if d == "masked":
            candidates.append(candidate(object_id, (person,), left_masked=True, **kwargs))
        elif d is not None:
            candidates.append(candidate(object_id, (person,), left=d, **kwargs))
        frames.append({"record_type": "frame", "schema_version": "interaction-v1", "source_id": "job",
                       "frame_id": i * 3, "timestamp_s": round(i * 0.1, 3), "candidates": candidates})
    return frames


def write_features(path, frames):
    lines = [{"record_type": "schema", "schema_version": "interaction-v1"}, *frames,
             {"record_type": "end", "complete": True}]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")


def label_file(**changes):
    return {"source_video_id": "S001_R01", "session_id": "S001",
            "track_ids": {"person_01": 1, "person_02": 2, "backpack_01": 3, "laptop_01": 5},
            "annotations": [
                {"source_video_id": "S001_R01", "session_id": "S001", "participant_ids": ["person_01"],
                 "object_id": "laptop_01", "object_category": "laptop", "action": "pickup",
                 "contact_time": 3.2, "receiver_contact_time": None, "completion_time": 4.0,
                 "visibility": "clear", "outcome": "completed", "annotation_status": "confirmed",
                 "giver_id": None, "receiver_id": None},
                {"source_video_id": "S001_R01", "session_id": "S001", "participant_ids": ["person_01", "person_02"],
                 "object_id": "backpack_01", "object_category": "backpack", "action": "handover",
                 "contact_time": 10.0, "receiver_contact_time": 11.5, "completion_time": 12.2,
                 "visibility": "clear", "outcome": "completed", "annotation_status": "confirmed",
                 "giver_id": "person_01", "receiver_id": "person_02"},
                {"source_video_id": "S001_R01", "session_id": "S001", "participant_ids": ["person_02"],
                 "object_id": "backpack_01", "object_category": "backpack", "action": "pickup",
                 "contact_time": 20.0, "receiver_contact_time": None, "completion_time": 21.0,
                 "visibility": "partial_occlusion", "outcome": "completed", "annotation_status": "review_required",
                 "giver_id": None, "receiver_id": None},
                {"source_video_id": "S001_R01", "session_id": "S001", "participant_ids": ["person_02"],
                 "object_id": "laptop_01", "object_category": "laptop", "action": "no_event",
                 "contact_time": None, "receiver_contact_time": None, "completion_time": None,
                 "visibility": "clear", "outcome": "no_event", "annotation_status": "confirmed",
                 "giver_id": None, "receiver_id": None}],
            **changes}


ALERT_SETTINGS = {"classes": ["person", "backpack", "laptop"], "features": {"enabled": True},
                  "anticipation": {"enabled": True, "model_id": "fixture"}, "alerts": {"enabled": True}}


@pytest.fixture
def env(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "data", processor="pipeline",
                              camera_sources_path=tmp_path / "cameras.local.json"))
    with TestClient(app) as client:
        yield client, app


def make_job(app, tmp_path, *, frames=(), settings=ALERT_SETTINGS, features=True, block=None):
    manager = app.state.manager

    def processor(video, out_dir, job_settings, progress, should_stop):
        if block is not None:
            block.wait(5)
        result = {"frames": 300, "fps": 30.0, "tracks": TRACKS}
        if features:
            write_features(out_dir / "features.jsonl", list(frames))
            result["features"] = {"schema_version": "interaction-v1", "path": "features.jsonl"}
        return result

    manager.processor = processor
    upload = tmp_path / f"upload-{len(manager.list())}.mp4"
    upload.write_bytes(b"placeholder")
    job = manager.create(upload, "clip.mp4", AnalysisSettings.model_validate(settings))
    if block is None:
        assert manager.wait(job.id).status == "done"
    return job.id


def add_alert(app, job_id, t, *, save_clips=False, **changes):
    policy = AlertSettings(enabled=True, save_clips=save_clips)
    return app.state.alerts.ingest(forecast(t, source=job_id, **changes), policy, "file", job_id,
                                   _allow_test_fixture=True)["alert"]


def search(client, job_id, **params):
    response = client.get(f"/api/jobs/{job_id}/object-events", params=params)
    assert response.status_code == 200, response.text
    return response.json()


# ---- touch rule ----------------------------------------------------------------------------
def test_k_minus_one_close_samples_are_not_a_touch():
    assert detect_touches("job", frames_for([0.01, 0.0, 0.5, 0.5])) == []


def test_k_close_samples_are_one_touch_with_actor_and_times():
    (touch,) = detect_touches("job", frames_for([0.5, 0.01, 0.0, 0.02, 0.5]))
    assert touch.kind == "touch" and touch.source == "contact" and touch.review_state == "detected"
    assert (touch.start_s, touch.end_s, touch.contact_s, touch.time_s) == (0.1, 0.3, 0.1, 0.1)
    assert (touch.start_frame_id, touch.end_frame_id) == (3, 9)
    assert [p.model_dump() for p in touch.participants] == [{"person_id": 1, "role": "actor"}]
    assert touch.object.object_id == 3 and touch.object.object_class == "backpack"


def test_masked_wrist_and_absent_candidate_never_count():
    assert detect_touches("job", frames_for(["masked"] * 6)) == []
    assert detect_touches("job", frames_for([0.0, "masked", 0.0, None, 0.0, 0.0])) == []
    # the right wrist alone can make contact; a far left wrist does not prevent it
    frames = [{"record_type": "frame", "frame_id": i, "timestamp_s": i / 10,
               "candidates": [candidate(3, (1,), left=0.4, right=0.0)]} for i in range(3)]
    assert len(detect_touches("job", frames)) == 1


def test_short_gaps_merge_and_long_gaps_split_touches():
    merged = detect_touches("job", frames_for([0.0] * 3 + [0.5] * 2 + [0.0] * 3))
    assert len(merged) == 1 and merged[0].end_s == 0.7
    split = detect_touches("job", frames_for([0.0] * 3 + [0.5] * 3 + [0.0] * 3))
    assert [(t.start_s, t.end_s) for t in split] == [(0.0, 0.2), (0.6, 0.8)]


def test_pair_candidates_and_custom_thresholds():
    frames = [{"record_type": "frame", "frame_id": i, "timestamp_s": i / 10,
               "candidates": [candidate(3, (1, 2), left=0.0)]} for i in range(5)]
    assert detect_touches("job", frames) == []  # actor unknown for two-person candidates
    close = frames_for([0.04] * 3)
    assert detect_touches("job", close) == []
    assert len(detect_touches("job", close, max_distance=0.05)) == 1
    assert len(detect_touches("job", frames_for([0.0] * 2), min_samples=2)) == 1


# ---- search API ----------------------------------------------------------------------------
@pytest.fixture
def full_job(env, tmp_path):
    client, app = env
    # touch by person 1 on backpack 3 from 5.0 to 5.3 s, and by person 2 on laptop 5 at 8.0 s
    frames = frames_for([0.0] * 4, start=50) + frames_for([0.0] * 3, start=80, object_id=5, person=2,
                                                          object_class="laptop")
    job_id = make_job(app, tmp_path, frames=frames)
    assert client.put(f"/api/jobs/{job_id}/annotations", json=label_file()).status_code == 200
    pickup = add_alert(app, job_id, 9.0, save_clips=True)                       # backpack 3, person 1
    handover = add_alert(app, job_id, 14.0, action="handover", person_ids=[2, 1])  # two participants
    return client, app, job_id, pickup, handover


def test_all_sources_sorted_by_time_with_counts(full_job):
    client, _, job_id, pickup, handover = full_job
    body = search(client, job_id, object_id=3)
    assert [(e["time_s"], e["kind"], e["source"]) for e in body["events"]] == [
        (5.0, "touch", "contact"), (9.0, "pickup", "alert"), (11.5, "handover", "annotation"),
        (14.0, "handover", "alert")]
    assert body["counts"] == {"by_kind": {"touch": 1, "pickup": 1, "handover": 2},
                              "by_source": {"annotation": 1, "alert": 2, "contact": 1}}
    assert body["sources_available"] == {"annotation": True, "alert": True, "contact": True}
    assert body["query"]["object_id"] == 3 and body["query"]["kinds"] == ["touch", "pickup", "handover"]
    ObjectEventResponse.model_validate(body)


def test_handover_annotation_has_giver_receiver_and_receiver_contact(full_job):
    client, _, job_id, _, _ = full_job
    (event,) = search(client, job_id, object_class="backpack", sources="annotation")["events"]
    assert event["kind"] == "handover" and event["review_state"] == "confirmed"
    assert event["participants"] == [{"person_id": 1, "role": "giver"}, {"person_id": 2, "role": "receiver"}]
    assert (event["start_s"], event["contact_s"], event["end_s"]) == (10.0, 11.5, 12.2)
    assert event["model_score"] is None and event["clip"] is None
    assert event["viewer_url"] == f"#/jobs/{job_id}?t=11.5"


def test_forecasts_stay_alerts_with_review_state_and_no_contact_time(full_job):
    client, app, job_id, pickup, handover = full_job
    events = search(client, job_id, object_id=3, sources="alert")["events"]
    first, second = events
    assert all(e["source"] == "alert" and e["contact_s"] is None and e["start_s"] is None for e in events)
    assert all(e["score_kind"] == "softmax_score_not_verified_probability" for e in events)
    assert first["review_state"] == "unreviewed" and first["model_score"] == 0.8
    assert first["predicted_window"] == {"from_s": 9.0, "to_s": 10.0, "horizon_s": 1.0}
    assert first["participants"] == [{"person_id": 1, "role": "actor"}]
    assert second["participants"] == [{"person_id": 1, "role": None}, {"person_id": 2, "role": None}]
    # the review state follows the alert history
    from src.backend.alert_models import ConfirmationUpdate
    app.state.alerts.confirm(pickup["id"], ConfirmationUpdate(status="confirmed", expected_revision=0, reviewer="A"))
    assert search(client, job_id, object_id=3, sources="alert")["events"][0]["review_state"] == "confirmed"


def test_clip_reference_only_for_alerts_with_a_clip(full_job):
    client, app, job_id, pickup, handover = full_job
    events = {e["alert_id"]: e for e in search(client, job_id, object_id=3, sources="alert")["events"]}
    assert events[pickup["id"]]["clip"] == {"state": "pending", "url": None}
    assert events[handover["id"]]["clip"] is None  # recording disabled for this alert
    app.state.alerts.update_clip(pickup["id"], state="ready", url=f"/api/alerts/{pickup['id']}/clip")
    events = {e["alert_id"]: e for e in search(client, job_id, object_id=3, sources="alert")["events"]}
    assert events[pickup["id"]]["clip"] == {"state": "ready", "url": f"/api/alerts/{pickup['id']}/clip"}


def test_range_edges_are_inclusive(full_job):
    client, _, job_id, _, _ = full_job
    times = lambda **p: [e["time_s"] for e in search(client, job_id, object_id=3, **p)["events"]]
    assert times(start_s=5.0, end_s=11.5) == [5.0, 9.0, 11.5]          # both edges included
    assert times(start_s=5.001, end_s=11.499) == [9.0]                  # just inside the edges
    assert times(start_s=9.0, end_s=9.0) == [9.0]                       # zero-length interval
    assert times(start_s=14.0) == [14.0] and times(end_s=5.0) == [5.0]  # open-ended intervals


def test_empty_results_are_200_with_an_empty_list(full_job):
    client, _, job_id, _, _ = full_job
    for params in ({"object_class": "suitcase"}, {"object_id": 99}, {"object_id": 3, "start_s": 30, "end_s": 40},
                   {"object_id": 3, "kinds": "touch", "sources": "annotation"}):
        body = search(client, job_id, **params)
        assert body["events"] == [] and sum(body["counts"]["by_kind"].values()) == 0


def test_filter_by_kinds_sources_and_class(full_job):
    client, _, job_id, _, _ = full_job
    assert [e["kind"] for e in search(client, job_id, object_id=3, kinds="handover")["events"]] == ["handover"] * 2
    assert [e["source"] for e in search(client, job_id, object_id=3, sources="contact,annotation")["events"]] == [
        "contact", "annotation"]
    laptop = search(client, job_id, object_class="laptop")["events"]
    assert [(e["kind"], e["source"], e["object"]["object_id"]) for e in laptop] == [
        ("pickup", "annotation", 5), ("touch", "contact", 5)]
    both = search(client, job_id, object_class="laptop", object_id=3)["events"]
    assert both == []


def test_unreviewed_annotations_only_on_request_and_marked(full_job):
    client, _, job_id, _, _ = full_job
    assert [e["time_s"] for e in search(client, job_id, object_id=3, sources="annotation")["events"]] == [11.5]
    events = search(client, job_id, object_id=3, sources="annotation", include_unreviewed=True)["events"]
    assert [(e["time_s"], e["review_state"]) for e in events] == [(11.5, "confirmed"), (20.0, "review_required")]


def test_draft_label_file_events_are_review_pending(env, tmp_path):
    client, app = env
    job_id = make_job(app, tmp_path, features=False)
    assert client.put(f"/api/jobs/{job_id}/annotations", json=label_file(reviewed=False)).status_code == 200
    assert search(client, job_id, object_id=3)["events"] == []
    events = search(client, job_id, object_id=3, include_unreviewed=True)["events"]
    assert {e["review_state"] for e in events} == {"review_pending"}


def test_missing_sources_are_reported_not_invented(env, tmp_path):
    client, app = env
    job_id = make_job(app, tmp_path, features=False, settings={"classes": ["person", "backpack"]})
    body = search(client, job_id, object_class="backpack")
    assert body["events"] == []
    assert body["sources_available"] == {"annotation": False, "alert": False, "contact": False}
    assert len(body["notes"]) == 3 and any("no contact (touch) events" in n for n in body["notes"])


@pytest.mark.parametrize("params", [
    {}, {"object_class": "car"}, {"object_id": -1},
    {"object_id": 3, "start_s": 10, "end_s": 5}, {"object_id": 3, "start_s": -1},
    {"object_id": 3, "kinds": "touch,walk"}, {"object_id": 3, "kinds": ""}, {"object_id": 3, "sources": "alert,alert"},
    {"object_id": 3, "touch_min_samples": 0},
])
def test_query_validation(full_job, params):
    client, _, job_id, _, _ = full_job
    assert client.get(f"/api/jobs/{job_id}/object-events", params=params).status_code == 422


def test_unknown_and_unfinished_jobs(env, tmp_path):
    client, app = env
    assert client.get("/api/jobs/unknown/object-events", params={"object_id": 3}).status_code == 404
    assert client.put("/api/jobs/unknown/annotations", json=label_file()).status_code == 404
    block = threading.Event()
    job_id = make_job(app, tmp_path, block=block)
    try:
        assert client.get(f"/api/jobs/{job_id}/object-events", params={"object_id": 3}).status_code == 409
        assert client.put(f"/api/jobs/{job_id}/annotations", json=label_file()).status_code == 409
    finally:
        block.set()
        app.state.manager.wait(job_id)


def test_responses_contain_no_file_system_paths(full_job, tmp_path):
    client, _, job_id, _, _ = full_job
    response = client.get(f"/api/jobs/{job_id}/object-events", params={"object_id": 3})
    assert str(tmp_path) not in response.text and "features.jsonl" not in response.text


# ---- annotation store ----------------------------------------------------------------------
def test_annotations_round_trip(env, tmp_path):
    client, app = env
    job_id = make_job(app, tmp_path, features=False)
    assert client.get(f"/api/jobs/{job_id}/annotations").status_code == 404
    response = client.put(f"/api/jobs/{job_id}/annotations", json=label_file())
    assert response.status_code == 200 and response.json() == {"job_id": job_id, "annotations": 4, "reviewed": True}
    assert client.get(f"/api/jobs/{job_id}/annotations").json() == label_file()


@pytest.mark.parametrize("change", [
    lambda d: d.pop("track_ids"),
    lambda d: d["annotations"][0].update(action="steal"),
    lambda d: d["annotations"][1].update(receiver_contact_time=9.0),  # before the giver's contact
    lambda d: d["annotations"][1].update(receiver_id="person_01"),     # giver == receiver
    lambda d: d["annotations"][0].update(participant_ids=["person_09"]),
    lambda d: d.update(reviewed="yes"),
])
def test_invalid_label_files_are_rejected(env, tmp_path, change):
    client, app = env
    job_id = make_job(app, tmp_path, features=False)
    data = label_file()
    change(data)
    response = client.put(f"/api/jobs/{job_id}/annotations", json=data)
    assert response.status_code == 422 and response.json()["detail"]["code"] == "invalid_label_file"
    assert client.get(f"/api/jobs/{job_id}/annotations").status_code == 404


def test_track_ids_must_exist_in_this_job(env, tmp_path):
    client, app = env
    job_id = make_job(app, tmp_path, features=False)
    data = label_file(track_ids={"person_01": 1, "person_02": 2, "backpack_01": 3, "laptop_01": 42})
    response = client.put(f"/api/jobs/{job_id}/annotations", json=data)
    assert response.status_code == 422 and "laptop_01" in response.json()["detail"]["errors"][0]
    assert client.put(f"/api/jobs/{job_id}/annotations", content=b"{not json").status_code == 422


def test_overwrite_keeps_one_valid_file(env, tmp_path):
    client, app = env
    job_id = make_job(app, tmp_path, features=False)
    client.put(f"/api/jobs/{job_id}/annotations", json=label_file())
    shorter = label_file()
    shorter["annotations"] = shorter["annotations"][:1]
    assert client.put(f"/api/jobs/{job_id}/annotations", json=shorter).json()["annotations"] == 1
    broken = copy.deepcopy(shorter)
    broken["annotations"][0]["object_category"] = "car"
    assert client.put(f"/api/jobs/{job_id}/annotations", json=broken).status_code == 422
    assert client.get(f"/api/jobs/{job_id}/annotations").json() == shorter   # previous valid file kept
    job_dir = app.state.manager.job_dir(job_id)
    assert [p.name for p in job_dir.iterdir() if "annotations" in p.name] == ["annotations.json"]


# ---- documented example ----------------------------------------------------------------------
def test_example_response_matches_the_model():
    body = json.loads(EXAMPLE.read_text())
    examples = body["examples"]
    full = ObjectEventResponse.model_validate(examples["events"])
    empty = ObjectEventResponse.model_validate(examples["empty"])
    assert {e.kind for e in full.events} == {"touch", "pickup", "handover"}
    handover = next(e for e in full.events if e.kind == "handover" and e.source == "annotation")
    assert {p.role for p in handover.participants} == {"giver", "receiver"}
    assert handover.start_s <= handover.contact_s <= handover.end_s  # receiver contact inside the handover
    assert [e.time_s for e in full.events] == sorted(e.time_s for e in full.events)
    assert empty.events == [] and sum(empty.counts.by_kind.values()) == 0
