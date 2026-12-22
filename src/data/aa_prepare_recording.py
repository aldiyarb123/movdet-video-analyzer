"""Prepare one existing recording for reviewed DIP-51 annotations and DIP-53 caching.

This command does not record a webcam, infer labels or train a model. It extracts
the real detector/pose features and writes a pending-review annotation template.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from pathlib import Path

from src.backend.jobs import video_metadata
from src.data.aa_labels import MANIFEST_COLUMNS
from src.vision.detector_tracker import track_video
from src.vision.pose_features import FeatureJSONLWriter

SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")


def prepare(video, root, source_id, session_id, split, data_kind, *, device="cpu", source="own"):
    video, root = Path(video).resolve(), Path(root).resolve()
    if not video.is_file():
        raise ValueError("Input must be an existing local video file")
    if any(SAFE_ID.fullmatch(value) is None for value in (source_id, session_id)):
        raise ValueError("Use simple source/session IDs, at most 64 characters")
    if split not in {"train", "val", "test", "continuous"} or data_kind not in {"real_rgb", "synthetic_fixture"}:
        raise ValueError("Choose an explicit supported split and data kind")
    manifest, config_path = root / "manifest.csv", root / "dataset.json"
    rows = []
    if manifest.exists():
        with manifest.open(newline="") as sink:
            reader = csv.DictReader(sink)
            if tuple(reader.fieldnames or ()) != MANIFEST_COLUMNS:
                raise ValueError("Existing manifest columns are incompatible")
            rows = list(reader)
    if any(row["source_video_id"] == source_id for row in rows):
        raise ValueError("That source ID already exists; existing annotations/features are preserved")
    if any(row["session_id"] == session_id and row["split"] != split for row in rows):
        raise ValueError("A session cannot cross train/validation/test splits")
    if config_path.exists() and json.loads(config_path.read_text()).get("data_kind") != data_kind:
        raise ValueError("Keep real recordings and synthetic diagnostics in separate dataset roots")
    paths = {name: root / folder / f"{source_id}.{extension}" for name, folder, extension in (
        ("features", "features", "jsonl"), ("tracks", "tracks", "json"),
        ("labels", "labels", "json"), ("provenance", "provenance", "json"))}
    if any(path.exists() for path in paths.values()):
        raise FileExistsError("An output already exists; choose a new source ID")
    meta = video_metadata(video)
    checksum = hashlib.sha256()
    with video.open("rb") as sink:
        while chunk := sink.read(1048576):
            checksum.update(chunk)
    features = {"enabled": True}
    classes = ["person", "laptop", "backpack", "suitcase"]
    with FeatureJSONLWriter(paths["features"], features, device) as writer:
        result = track_video(video, classes=classes, device=device, min_detections=1,
                             source_id=source_id, feature_settings=features, on_features=writer.write)
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    paths["tracks"].write_text(json.dumps({**result, "source_video_id": source_id}, indent=2) + "\n")
    paths["labels"].write_text(json.dumps({"source_video_id": source_id, "session_id": session_id,
                                           "reviewed": False, "track_ids": {}, "annotations": []}, indent=2) + "\n")
    paths["provenance"].write_text(json.dumps({"source_video_id": source_id, "input_path": str(video),
                                               "sha256": checksum.hexdigest(), "video": meta,
                                               "data_kind": data_kind, "device": device,
                                               "status": "annotation_review_pending"}, indent=2) + "\n")
    rows.append({"source_video_id": source_id, "session_id": session_id, "source": source,
                 "modality": "rgb", "split": split,
                 "label_path": str(paths["labels"].relative_to(root)),
                 "features_path": str(paths["features"].relative_to(root))})
    temporary = manifest.with_suffix(".tmp")
    with temporary.open("w", newline="") as sink:
        out = csv.DictWriter(sink, fieldnames=MANIFEST_COLUMNS)
        out.writeheader()
        out.writerows(rows)
    temporary.replace(manifest)
    if not config_path.exists():
        config_path.write_text(json.dumps({"manifest": str(manifest), "cache_dir": str(root / "cache"),
                                          "data_kind": data_kind, "horizons_s": [0.5, 1.0, 2.0],
                                          "primary_horizon_s": 1.0}, indent=2) + "\n")
    return {"source_video_id": source_id, "dataset_config": str(config_path),
            "labels": str(paths["labels"]), "tracks": str(paths["tracks"]),
            "frames": result["frames"], "feature_frames": writer.frames,
            "status": "annotation_review_pending"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--dataset-root", type=Path, default=Path("data/aa"))
    parser.add_argument("--source-id", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--split", required=True, choices=["train", "val", "test", "continuous"])
    parser.add_argument("--data-kind", required=True, choices=["real_rgb", "synthetic_fixture"])
    parser.add_argument("--source", choices=["own", "public"], default="own")
    parser.add_argument("--device", default="cpu", choices=["cpu", "mps", "cuda:0"])
    args = parser.parse_args(argv)
    result = prepare(args.video, args.dataset_root, args.source_id, args.session_id,
                     args.split, args.data_kind, device=args.device, source=args.source)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
