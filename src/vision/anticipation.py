"""DIP-58: bounded, stateless-window GRU inference shared by file and camera paths."""
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone

from .anticipation_artifact import ArtifactError, encode_windows, read_artifact, validate_runtime
from .interaction_features import FeatureConfig

_MODELS = OrderedDict()
_MODEL_LOCK = threading.RLock()


def torch_device(device):
    try:
        import torch
    except ImportError:
        raise ArtifactError("ml_dependencies_missing", "Install requirements-ml.txt to use GRU inference.") from None
    available = device == "cpu" or (device == "mps" and torch.backends.mps.is_available()) or (
        device == "cuda:0" and torch.cuda.is_available())
    if not available:
        raise ArtifactError("device_unavailable", "The requested GRU device is unavailable; choose an available device explicitly.")
    return torch


def synchronize(torch, device):
    if device == "mps":
        torch.mps.synchronize()
    elif device.startswith("cuda"):
        torch.cuda.synchronize(device)


class LoadedGRU:
    def __init__(self, path, manifest, device):
        self.torch = torch_device(device)
        from .gru_model import ActionGRU

        self.manifest, self.device = manifest, device
        architecture = manifest.architecture
        self.model = ActionGRU(architecture.hidden_size, architecture.num_layers,
                               len(manifest.horizons_s), len(manifest.labels), architecture.dropout)
        try:
            state = self.torch.load(path / "weights.pt", map_location="cpu", weights_only=True)
            if not isinstance(state, dict) or not state or any(
                not isinstance(k, str) or not self.torch.is_tensor(v)
                or not self.torch.isfinite(v).all().item() for k, v in state.items()
            ):
                raise ValueError()
            self.model.load_state_dict(state, strict=True)
            self.model.float().to(device).eval()
        except Exception:
            raise ArtifactError("incompatible_weights", "GRU weights cannot be loaded into the declared architecture/device.") from None
        self.lock = threading.RLock()

    def scores(self, windows):
        torch = self.torch
        if not windows or len(windows) > 256:
            raise ValueError("Inference batch must contain 1..256 candidates")
        steps = FeatureConfig(**self.manifest.feature_config).steps
        if any(len(w.values) != steps for w in windows):
            raise ValueError("Window length differs from the artifact")
        started = time.perf_counter()
        encoded = encode_windows(windows, self.manifest.normalization)
        with self.lock, torch.inference_mode():
            try:
                tensor = torch.from_numpy(encoded).to(self.device)
                synchronize(torch, self.device)
                forward_start = time.perf_counter()
                logits = self.model(tensor)
                expected = (len(windows), len(self.manifest.horizons_s), len(self.manifest.labels))
                if tuple(logits.shape) != expected or not torch.isfinite(logits).all().item():
                    raise ValueError()
                temperature = torch.tensor(self.manifest.temperature, device=self.device).view(1, -1, 1)
                probabilities = torch.softmax(logits / temperature, dim=-1)
                if not torch.isfinite(probabilities).all().item():
                    raise ValueError()
                result = probabilities.cpu().numpy()
                synchronize(torch, self.device)
                forward_ms = (time.perf_counter() - forward_start) * 1000
            except Exception:
                raise ArtifactError("inference_failed", "GRU inference failed on the selected device; no forecasts were issued.") from None
        return result, {"forward_ms": forward_ms, "inference_ms": (time.perf_counter() - started) * 1000}


def load_gru(root, model_id, settings, horizons, device="cpu", *, allow_test_fixture=False):
    path, manifest = read_artifact(root, model_id, allow_test_fixture=allow_test_fixture)
    validate_runtime(manifest, settings, horizons)
    key = (str(path), manifest.model_dump_json(), device)
    with _MODEL_LOCK:
        if key not in _MODELS:
            _MODELS[key] = LoadedGRU(path, manifest, device)
            while len(_MODELS) > 2:
                _MODELS.popitem(last=False)
        _MODELS.move_to_end(key)
        return _MODELS[key]


def preflight(root, settings):
    """Validate an enabled forecast request; returns the manifest (None when disabled)."""
    options = settings.get("anticipation", {})
    if options.get("enabled"):
        _, manifest = read_artifact(root, options.get("model_id") or "action-gru-v1")
        validate_runtime(manifest, settings, options.get("horizons_s", [1.0]))
        torch_device(options.get("device", "cpu"))
        return manifest
    return None


class ForecastSession:
    def __init__(self, loaded, horizons):
        self.loaded, self.horizons = loaded, tuple(horizons)
        self._source = None
        self._last = (-1, -1.0)

    @classmethod
    def from_settings(cls, settings, model_root=None, *, allow_test_fixture=False):
        options = settings.get("anticipation", {})
        if not options.get("enabled"):
            return None
        if not settings.get("features", {}).get("enabled") or settings.get("backend", "yolo") != "yolo":
            raise ArtifactError("incompatible_extractor", "GRU inference requires enabled YOLO pose/interaction features.")
        return cls(load_gru(model_root, options.get("model_id") or "action-gru-v1", settings,
                            options.get("horizons_s", [1.0]), options.get("device", "cpu"),
                            allow_test_fixture=allow_test_fixture),
                   options.get("horizons_s", [1.0]))

    def process(self, frame, extractor, *, processing_started=None, observed_monotonic=None):
        started = time.perf_counter()
        if ((self._source is not None and self._source != frame.source_id)
                or frame.frame_id <= self._last[0] or frame.timestamp_s <= self._last[1]):
            raise ValueError("Forecast input must be an increasing prefix of one source session")
        self._source, self._last = frame.source_id, (frame.frame_id, frame.timestamp_s)
        manifest = self.loaded.manifest
        ready, windows = [], []
        for candidate in frame.candidates:
            if not candidate.ready:
                continue
            window = extractor.window(candidate.key)
            timestamps, ids = window.timestamps_s, window.frame_ids
            if (not window.ready or any(t is None for t in timestamps) or any(i is None for i in ids)
                    or timestamps[-1] != frame.timestamp_s or ids[-1] != frame.frame_id
                    or any(b <= a for a, b in zip(timestamps, timestamps[1:]))
                    or any(b <= a for a, b in zip(ids, ids[1:]))):
                raise ValueError("Forecast window contains padding, mismatched or noncausal observations")
            ready.append(candidate.key)
            windows.append(window)
        scores = {}
        timing = {"forward_ms": 0.0, "inference_ms": 0.0}
        if windows:
            batch, timing = self.loaded.scores(windows)
            scores = dict(zip(ready, batch, strict=True))
        issued = datetime.now(timezone.utc).isoformat()
        total_ms = (time.perf_counter() - (processing_started if processing_started is not None else started)) * 1000
        latency = {**timing, "total_processing_ms": total_ms,
                   "capture_to_issue_ms": ((time.monotonic() - observed_monotonic) * 1000
                                           if observed_monotonic is not None else None)}
        records = []
        for candidate in frame.candidates:
            candidate_scores = scores.get(candidate.key)
            for horizon in self.horizons:
                quality = list(candidate.data_quality)
                index = manifest.horizons_s.index(horizon)
                action = score = threshold = None
                state = "insufficient_data"
                if candidate_scores is not None:
                    per_label = candidate_scores[index]
                    label_index = int(per_label.argmax())
                    label = manifest.labels[label_index]
                    if label == "handover" and len(candidate.key.person_ids) < 2:
                        quality = sorted(set(quality + ["missing_second_participant"]))
                    else:
                        action, score = label, float(per_label[label_index])
                        threshold = manifest.thresholds[label][index] if label != "none" else None
                        state = ("no_event" if label == "none" else
                                 "forecast" if score >= threshold else "below_threshold")
                remaining = (max(0.0, horizon - latency["capture_to_issue_ms"] / 1000)
                             if observed_monotonic is not None else None)
                if candidate_scores is not None and remaining == 0:
                    state = "expired"
                    quality = sorted(set(quality + ["latency_exceeds_horizon"]))
                records.append({"forecast_id": f"{frame.source_id}/{frame.frame_id}/{candidate.key.object_id}/"
                                                f"{'-'.join(map(str,candidate.key.person_ids))}/{horizon:g}/"
                                                f"{manifest.model_version}/{manifest.weights_sha256[:12]}",
                                "source_id": frame.source_id, "frame_id": frame.frame_id,
                                **candidate.key.to_dict(), "object_class": candidate.object_class,
                                "observation_time_s": frame.timestamp_s, "timestamp_source": frame.timestamp_source,
                                "issued_at": issued, "horizon_s": horizon,
                                "horizon_end_time_s": frame.timestamp_s + horizon,
                                "remaining_horizon_s": remaining,
                                "state": state, "action": action, "score": score, "threshold": threshold,
                                "score_kind": "softmax_score_not_verified_probability",
                                "model_version": manifest.model_version, "weights_sha256": manifest.weights_sha256,
                                "schema_version": manifest.schema_version, "device": self.loaded.device,
                                "artifact_purpose": manifest.purpose, "data_quality": quality,
                                "latency_ms": latency})
        return {"record_type": "forecast_frame", "source_id": frame.source_id, "frame_id": frame.frame_id,
                "timestamp_s": frame.timestamp_s, "state": "processed" if frame.candidates else "no_candidates",
                "model_version": manifest.model_version, "device": self.loaded.device,
                "artifact_purpose": manifest.purpose, "forecasts": records,
                "data_quality": list(frame.data_quality), "latency_ms": latency}


class ForecastJSONLWriter:
    def __init__(self, path, settings):
        self.path, self.settings, self.frames = path, settings, 0
        self.sink = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.sink = self.path.open("w", encoding="utf-8")
        self.write({"record_type": "schema", "format_version": "forecast-v1",
                    "settings": self.settings, "score_kind": "softmax_score_not_verified_probability"})
        return self

    def write(self, record):
        self.sink.write(json.dumps(record, allow_nan=False) + "\n")
        self.frames += record.get("record_type") == "forecast_frame"

    def __exit__(self, exc_type, *_):
        try:
            if exc_type is None:
                self.write({"record_type": "end", "complete": True, "forecast_frames": self.frames})
        finally:
            self.sink.close()
