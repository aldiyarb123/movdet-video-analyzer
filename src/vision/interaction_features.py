"""Past-only human/object features shared by training and inference (DIP-52).

IDs select histories but never become numerical features. Participants are ordered
by their current tracker IDs, not by future giver/receiver labels. No interpolation,
whole-track statistics, action labels or learned normalization is performed here.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import asdict, dataclass
from itertools import combinations
from typing import Any

from src.vision.frame_processing import FrameObservation, ObjectObservation

SCHEMA_VERSION = "interaction-v1"
KEYPOINT_NAMES = (
    "nose", "left_eye", "right_eye", "left_ear", "right_ear", "left_shoulder",
    "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist",
    "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle",
)
TARGET_CLASSES = ("laptop", "backpack", "suitcase")
ENTITY_FIELDS = ("cx", "cy", "width", "height", "vx", "vy", "confidence", "present")
PERSON_FIELDS = (
    *ENTITY_FIELDS,
    *(f"{name}_{axis}" for name in KEYPOINT_NAMES for axis in ("x", "y", "confidence")),
    "left_wrist_distance", "left_wrist_closing_speed",
    "right_wrist_distance", "right_wrist_closing_speed",
    "relative_x", "relative_y", "relative_vx", "relative_vy",
)
FEATURE_NAMES = (
    *(f"object_{name}" for name in ENTITY_FIELDS),
    *(f"object_is_{name}" for name in (*TARGET_CLASSES, "other")),
    *(f"{slot}_{name}" for slot in ("person_a", "person_b") for name in PERSON_FIELDS),
    "dt_s", "candidate_age_s", "has_second_slot",
)
_INDEX = {name: i for i, name in enumerate(FEATURE_NAMES)}


@dataclass(frozen=True)
class FeatureConfig:
    sample_hz: float = 10.0
    history_s: float = 3.0
    max_gap_s: float = 0.5
    keypoint_confidence: float = 0.5
    match_iou: float = 0.3
    ambiguity_margin: float = 0.05
    candidate_radius: float = 0.5  # distance divided by the image diagonal
    max_people_per_object: int = 3
    max_candidates: int = 64
    max_tracks: int = 128
    identity_iou: float = 0.5
    max_speed: float = 4.0  # image diagonals per second; an ID discontinuity heuristic
    min_history_coverage: float = 0.8
    target_classes: tuple[str, ...] = TARGET_CLASSES

    def __post_init__(self):
        for name in ("sample_hz", "history_s", "max_gap_s", "candidate_radius", "max_speed"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.sample_hz > 60 or self.history_s > 10 or self.steps > 600:
            raise ValueError("Feature history must be at most 10 s / 600 steps, sampled at <= 60 Hz")
        for name in ("keypoint_confidence", "match_iou", "ambiguity_margin", "identity_iou",
                     "min_history_coverage"):
            if not math.isfinite(getattr(self, name)) or not 0 < getattr(self, name) <= 1:
                raise ValueError(f"{name} must be in (0, 1]")
        for name, upper in (("max_people_per_object", 8), ("max_candidates", 256), ("max_tracks", 512)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= upper:
                raise ValueError(f"{name} must be an integer in [1, {upper}]")
        if isinstance(self.target_classes, (str, bytes)):
            raise ValueError("target_classes must be a sequence of class names")
        classes = tuple(self.target_classes)
        if not classes or len(classes) > 16 or any(not isinstance(c, str) for c in classes):
            raise ValueError("target_classes must contain 1..16 non-person class names")
        classes = tuple(c.strip().lower() for c in classes)
        if any(not c or c == "person" for c in classes):
            raise ValueError("target_classes must contain 1..16 non-person class names")
        object.__setattr__(self, "target_classes", classes)

    @property
    def steps(self) -> int:
        return max(2, math.ceil(self.history_s * self.sample_hz))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Keypoint:
    x: float
    y: float
    confidence: float

    def visible(self, threshold: float, width: int, height: int) -> bool:
        return self.confidence >= threshold and 0 <= self.x <= width and 0 <= self.y <= height


@dataclass(frozen=True)
class PoseDetection:
    box_xyxy: tuple[float, float, float, float]
    keypoints: tuple[Keypoint, ...]


@dataclass(frozen=True)
class PersonPose:
    track_id: int
    keypoints: tuple[Keypoint, ...]
    match_iou: float
    data_quality: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"track_id": self.track_id, "keypoints": [asdict(k) for k in self.keypoints],
                "match_iou": self.match_iou, "data_quality": list(self.data_quality)}


def box_iou(a, b) -> float:
    intersection = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    return intersection / union if union > 0 else 0.0


def associate_poses(people: tuple[ObjectObservation, ...], poses: tuple[PoseDetection, ...],
                    config: FeatureConfig) -> tuple[PersonPose, ...]:
    """Conservative mutual-best IoU matching; ambiguous matches stay unassigned."""
    scores = [[box_iou(p.box_xyxy, pose.box_xyxy) for pose in poses] for p in people]
    output = []
    for i, person in enumerate(people):
        ranked = sorted(range(len(poses)), key=lambda j: (-scores[i][j], j))
        if not ranked or scores[i][ranked[0]] < config.match_iou:
            output.append(PersonPose(person.track_id, (), 0.0, ("missing_pose",)))
            continue
        j = ranked[0]
        competitors = sorted((scores[k][j] for k in range(len(people)) if k != i), reverse=True)
        next_score = scores[i][ranked[1]] if len(ranked) > 1 else 0.0
        ambiguous = scores[i][j] - next_score < config.ambiguity_margin
        ambiguous |= bool(competitors and scores[i][j] - competitors[0] < config.ambiguity_margin)
        if ambiguous:
            output.append(PersonPose(person.track_id, (), 0.0, ("ambiguous_pose_match",)))
        else:
            output.append(PersonPose(person.track_id, tuple(poses[j].keypoints), scores[i][j]))
    return tuple(output)


@dataclass(frozen=True, order=True)
class CandidateKey:
    object_id: int
    person_ids: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"object_id": self.object_id, "person_ids": list(self.person_ids)}


@dataclass(frozen=True)
class CandidateFeatures:
    key: CandidateKey
    object_class: str
    frame_id: int
    timestamp_s: float
    values: tuple[float, ...]
    mask: tuple[bool, ...]
    data_quality: tuple[str, ...]
    history_count: int
    ready: bool

    def to_dict(self) -> dict[str, Any]:
        return {**self.key.to_dict(), "object_class": self.object_class,
                "values": list(self.values), "mask": list(self.mask),
                "data_quality": list(self.data_quality), "history_count": self.history_count,
                "ready": self.ready}


@dataclass(frozen=True)
class FeatureFrame:
    source_id: str
    frame_id: int
    timestamp_s: float
    timestamp_source: str
    width: int
    height: int
    poses: tuple[PersonPose, ...]
    candidates: tuple[CandidateFeatures, ...]
    data_quality: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"record_type": "frame", "schema_version": SCHEMA_VERSION,
                "source_id": self.source_id, "frame_id": self.frame_id,
                "timestamp_s": self.timestamp_s, "timestamp_source": self.timestamp_source,
                "width": self.width, "height": self.height,
                "poses": [p.to_dict() for p in self.poses],
                "candidates": [c.to_dict() for c in self.candidates],
                "data_quality": list(self.data_quality)}


@dataclass(frozen=True)
class FeatureWindow:
    key: CandidateKey
    values: tuple[tuple[float, ...], ...]
    mask: tuple[tuple[bool, ...], ...]
    timestamps_s: tuple[float | None, ...]
    frame_ids: tuple[int | None, ...]
    ready: bool

    def as_arrays(self):
        import numpy as np

        return np.asarray(self.values, dtype=np.float32), np.asarray(self.mask, dtype=bool)


@dataclass
class _History:
    rows: deque
    object_class: str
    created_at: float
    last_seen: float


def _centre(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


def _point_distance(point, box, diagonal):
    return math.hypot(max(box[0] - point[0], 0.0, point[0] - box[2]),
                      max(box[1] - point[1], 0.0, point[1] - box[3])) / diagonal


class InteractionFeatureExtractor:
    """One source/session, bounded histories and a causal sampling grid.

    Pass EVERY observation, including empty scenes. Returned None means that the
    current frame did not cross the next sampling bucket. No future resampling or
    forward/backward filling is used. Store emitted rows for the training cache;
    window() supplies padded snapshots for the future online model.
    """

    def __init__(self, config: FeatureConfig | None = None):
        self.config = config or FeatureConfig()
        self._source = None
        self._shape = None
        self._last_input = (-1, -1.0)
        self._origin = None
        self._bucket = -1
        self._last_sample = None
        self._previous: dict[int, ObjectObservation] = {}
        self._tracks: dict[int, tuple[ObjectObservation, float]] = {}
        self._histories: dict[CandidateKey, _History] = {}

    def wants_sample(self, timestamp_s: float) -> bool:
        return self._origin is None or math.floor((timestamp_s - self._origin) * self.config.sample_hz + 1e-7) > self._bucket

    @property
    def state_size(self) -> dict[str, int]:
        return {"tracks": len(self._tracks), "candidates": len(self._histories),
                "rows": sum(len(h.rows) for h in self._histories.values())}

    def _validate(self, observation, poses):
        if not isinstance(observation.source_id, str) or not observation.source_id:
            raise ValueError("source_id must identify a non-empty source/session")
        if self._source is not None and observation.source_id != self._source:
            raise ValueError("Create a new feature extractor for every source/session")
        if (not isinstance(observation.frame_id, int) or isinstance(observation.frame_id, bool)
                or observation.frame_id <= self._last_input[0]
                or not math.isfinite(observation.timestamp_s) or observation.timestamp_s < 0
                or observation.timestamp_s <= self._last_input[1]):
            raise ValueError("Feature frame IDs/timestamps must strictly increase")
        if observation.width <= 0 or observation.height <= 0:
            raise ValueError("Frame dimensions must be positive")
        ids = set()
        for d in observation.detections:
            if (len(d.box_xyxy) != 4 or not all(math.isfinite(v) for v in d.box_xyxy)
                    or d.box_xyxy[2] <= d.box_xyxy[0] or d.box_xyxy[3] <= d.box_xyxy[1]
                    or not math.isfinite(d.confidence) or not 0 <= d.confidence <= 1):
                raise ValueError("Invalid detection geometry/confidence")
            if d.track_id is not None:
                if (isinstance(d.track_id, bool) or not isinstance(d.track_id, int)
                        or d.track_id < 0 or d.track_id in ids):
                    raise ValueError("Track IDs must be unique non-negative integers")
                ids.add(d.track_id)
        for p in poses:
            if (len(p.keypoints) != 17 or len(p.box_xyxy) != 4
                    or not all(math.isfinite(v) for v in p.box_xyxy)
                    or p.box_xyxy[2] <= p.box_xyxy[0] or p.box_xyxy[3] <= p.box_xyxy[1]
                    or any(not all(math.isfinite(v) for v in (k.x, k.y, k.confidence))
                           or not 0 <= k.confidence <= 1 for k in p.keypoints)):
                raise ValueError("Expected finite COCO-17 poses with confidence in [0, 1]")

    def _select(self, current, poses, diagonal):
        people = sorted((d for d in current.values() if d.class_name == "person"), key=lambda d: d.track_id)
        ranked = []
        for obj in sorted((d for d in current.values() if d.class_name in self.config.target_classes), key=lambda d: d.track_id):
            distances = []
            for person in people:
                pose = poses[person.track_id]
                wrists = [k for k in pose.keypoints[9:11]
                          if k.visible(self.config.keypoint_confidence, *self._shape)]
                distance = min((_point_distance((k.x, k.y), obj.box_xyxy, diagonal) for k in wrists),
                               default=_point_distance(_centre(person.box_xyxy), obj.box_xyxy, diagonal))
                if distance <= self.config.candidate_radius:
                    distances.append((distance, person.track_id))
            nearest = sorted(distances)[:self.config.max_people_per_object]
            ranked.extend((distance, CandidateKey(obj.track_id, (pid,))) for distance, pid in nearest)
            ranked.extend((max(a[0], b[0]), CandidateKey(obj.track_id, tuple(sorted((a[1], b[1])))))
                          for a, b in combinations(nearest, 2))
        ranked.sort(key=lambda r: (r[0], r[1]))
        return [key for _, key in ranked[:self.config.max_candidates]], len(ranked) > self.config.max_candidates

    def _vector(self, key, current, poses, previous_row, history, t, dt, reset_ids):
        values, mask = [0.0] * len(FEATURE_NAMES), [False] * len(FEATURE_NAMES)
        quality = set()
        diagonal = math.hypot(*self._shape)
        width, height = self._shape

        def put(name, value, valid=True):
            i = _INDEX[name]
            if valid and not math.isfinite(value):
                quality.add("invalid_feature")
                valid = False
            values[i] = float(value) if valid else 0.0
            mask[i] = bool(valid)

        def entity(prefix, tid):
            d = current.get(tid)
            put(prefix + "_present", d is not None)
            if d is None:
                quality.add("missing_detection")
                return None, None
            cx, cy = _centre(d.box_xyxy)
            for name, value in zip(("cx", "cy", "width", "height", "confidence"),
                                   (cx / width, cy / height, (d.box_xyxy[2] - d.box_xyxy[0]) / width,
                                    (d.box_xyxy[3] - d.box_xyxy[1]) / height, d.confidence)):
                put(prefix + "_" + name, value)
            prev = self._previous.get(tid)
            velocity = None
            if prev is not None and tid not in reset_ids and dt is not None and 0 < dt <= self.config.max_gap_s:
                px, py = _centre(prev.box_xyxy)
                velocity = ((cx - px) / width / dt, (cy - py) / height / dt)
                put(prefix + "_vx", velocity[0])
                put(prefix + "_vy", velocity[1])
            return d, velocity

        obj, object_velocity = entity("object", key.object_id)
        for name in (*TARGET_CLASSES, "other"):
            put("object_is_" + name, (obj.class_name == name if name != "other" else obj.class_name not in TARGET_CLASSES)
                if obj is not None else 0, obj is not None)
        for slot_index, slot in enumerate(("person_a", "person_b")):
            if slot_index >= len(key.person_ids):
                put(slot + "_present", 0)
                continue
            pid = key.person_ids[slot_index]
            person, velocity = entity(slot, pid)
            if person is None:
                continue
            pose = poses[pid]
            quality.update(pose.data_quality)
            visible_wrists = 0
            for i, k in enumerate(pose.keypoints):
                valid = k.visible(self.config.keypoint_confidence, width, height)
                for axis, value in (("x", k.x / width), ("y", k.y / height)):
                    put(f"{slot}_{KEYPOINT_NAMES[i]}_{axis}", value, valid)
                put(f"{slot}_{KEYPOINT_NAMES[i]}_confidence", k.confidence)
                if i not in (9, 10) or not valid:
                    continue
                visible_wrists += 1
                side = "left" if i == 9 else "right"
                field_name = f"{slot}_{side}_wrist_distance"
                if obj is not None:
                    distance = _point_distance((k.x, k.y), obj.box_xyxy, diagonal)
                    put(field_name, distance)
                    if (previous_row is not None and previous_row.mask[_INDEX[field_name]]
                            and dt is not None and 0 < dt <= self.config.max_gap_s
                            and not reset_ids.intersection((pid, key.object_id))):
                        put(f"{slot}_{side}_wrist_closing_speed",
                            (previous_row.values[_INDEX[field_name]] - distance) / dt)
            if not visible_wrists:
                quality.add("poor_visibility")
            if obj is not None:
                pc, oc = _centre(person.box_xyxy), _centre(obj.box_xyxy)
                put(slot + "_relative_x", (pc[0] - oc[0]) / width)
                put(slot + "_relative_y", (pc[1] - oc[1]) / height)
                if velocity is not None and object_velocity is not None:
                    put(slot + "_relative_vx", velocity[0] - object_velocity[0])
                    put(slot + "_relative_vy", velocity[1] - object_velocity[1])
        put("dt_s", dt or 0.0, dt is not None)
        put("candidate_age_s", t - history.created_at)
        put("has_second_slot", len(key.person_ids) == 2)
        return tuple(values), tuple(mask), quality

    def update(self, observation: FrameObservation, poses: tuple[PoseDetection, ...] = ()) -> FeatureFrame | None:
        self._validate(observation, poses)
        self._source = observation.source_id
        self._last_input = (observation.frame_id, observation.timestamp_s)
        if not self.wants_sample(observation.timestamp_s):
            return None
        t = observation.timestamp_s
        if self._origin is None:
            self._origin = t
        self._bucket = math.floor((t - self._origin) * self.config.sample_hz + 1e-7)
        shape = (observation.width, observation.height)
        dt = None if self._last_sample is None else t - self._last_sample
        quality = set()
        if self._shape is not None and shape != self._shape:
            quality.add("resolution_change")
        if dt is not None and dt > self.config.max_gap_s:
            quality.add("time_gap")
        if quality:
            self._tracks.clear()
            self._histories.clear()
            self._previous.clear()
        self._shape = shape
        relevant = [d for d in observation.detections if d.class_name in ("person", *self.config.target_classes)]
        if any(d.track_id is None for d in relevant):
            quality.add("unassociated_detection")
        tracked = sorted((d for d in relevant if d.track_id is not None), key=lambda d: (-d.confidence, d.track_id))
        if len(tracked) > self.config.max_tracks:
            quality.add("track_limit")
        current = {d.track_id: d for d in tracked[:self.config.max_tracks]}
        self._tracks = {tid: row for tid, row in self._tracks.items() if t - row[1] <= self.config.history_s}
        reset_ids = set()
        diagonal = math.hypot(*shape)
        for tid, detection in current.items():
            prior = self._tracks.get(tid)
            if prior is not None:
                elapsed = t - prior[1]
                speed = math.dist(_centre(detection.box_xyxy), _centre(prior[0].box_xyxy)) / diagonal / elapsed
                if prior[0].class_name != detection.class_name or speed > self.config.max_speed:
                    reset_ids.add(tid)
            elif any(old_id not in current and old.class_name == detection.class_name
                     and box_iou(old.box_xyxy, detection.box_xyxy) >= self.config.identity_iou
                     for old_id, (old, _) in self._tracks.items()):
                reset_ids.add(tid)
        for key in list(self._histories):
            if reset_ids.intersection((key.object_id, *key.person_ids)):
                del self._histories[key]
        people = tuple(sorted((d for d in current.values() if d.class_name == "person"), key=lambda d: d.track_id))
        associations = associate_poses(people, poses, self.config)
        pose_map = {p.track_id: p for p in associations}
        selected, limited = self._select(current, pose_map, diagonal)
        if limited:
            quality.add("candidate_limit")
        active = set(selected)
        retained = sorted((key for key, h in self._histories.items()
                           if key not in active and t - h.last_seen <= self.config.history_s),
                          key=lambda key: (-self._histories[key].last_seen, key))
        keys = selected + retained[:max(0, self.config.max_candidates - len(selected))]
        self._histories = {key: h for key, h in self._histories.items() if key in keys}
        candidates = []
        for key in sorted(keys):
            obj = current.get(key.object_id)
            if key not in self._histories:
                self._histories[key] = _History(deque(maxlen=self.config.steps), obj.class_name, t, t)
            history = self._histories[key]
            if key in active:
                history.last_seen = t
                history.object_class = obj.class_name
            while history.rows and history.rows[0].timestamp_s < t - self.config.history_s - 1e-7:
                history.rows.popleft()
            previous = history.rows[-1] if history.rows else None
            values, mask, flags = self._vector(key, current, pose_map, previous, history, t, dt, reset_ids)
            flags.update(quality)
            if key not in active:
                flags.add("inactive_candidate")
            if reset_ids.intersection((key.object_id, *key.person_ids)):
                flags.add("possible_id_switch")
            count = min(len(history.rows) + 1, self.config.steps)
            previous_rows = list(history.rows)[-(self.config.steps - 1):]
            # Grid buckets are sampled at the first AVAILABLE frame. Their actual
            # timestamps can jitter by one input frame; never turn warmup back on
            # merely because a full window spans 2.83 s rather than exactly 2.9 s.
            warm = count == self.config.steps
            if not warm:
                flags.add("warmup" if t - history.created_at < self.config.history_s else "sparse_history")
            bad = {"missing_detection", "missing_pose", "ambiguous_pose_match", "poor_visibility",
                   "inactive_candidate", "possible_id_switch", "time_gap", "resolution_change", "invalid_feature"}
            good_rows = sum(not bad.intersection(r.data_quality) for r in previous_rows) + (not bad.intersection(flags))
            if warm and good_rows / self.config.steps < self.config.min_history_coverage:
                flags.add("sparse_history")
            if any("possible_id_switch" in r.data_quality for r in previous_rows):
                flags.add("identity_history")
            ready = not flags.intersection(bad | {"warmup", "sparse_history", "identity_history", "track_limit", "candidate_limit"})
            row = CandidateFeatures(key, history.object_class, observation.frame_id, t, values, mask,
                                    tuple(sorted(flags)), count, ready)
            history.rows.append(row)
            candidates.append(row)
        for tid, detection in current.items():
            self._tracks[tid] = (detection, t)
        self._tracks = dict(sorted(self._tracks.items(), key=lambda kv: (-kv[1][1], kv[0]))[:self.config.max_tracks])
        self._previous = current
        self._last_sample = t
        return FeatureFrame(observation.source_id, observation.frame_id, t, observation.timestamp_source,
                            *shape, associations, tuple(candidates), tuple(sorted(quality)))

    def window(self, key: CandidateKey) -> FeatureWindow:
        rows = tuple(self._histories[key].rows)
        padding = self.config.steps - len(rows)
        zero = (0.0,) * len(FEATURE_NAMES)
        missing = (False,) * len(FEATURE_NAMES)
        return FeatureWindow(key, (zero,) * padding + tuple(r.values for r in rows),
                             (missing,) * padding + tuple(r.mask for r in rows),
                             (None,) * padding + tuple(r.timestamp_s for r in rows),
                             (None,) * padding + tuple(r.frame_id for r in rows), rows[-1].ready)
