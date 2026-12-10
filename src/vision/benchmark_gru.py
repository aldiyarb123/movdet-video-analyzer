"""Measure real GRU execution on synthetic windows; never an action-quality test."""
from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path

import numpy as np

from .anticipation import load_gru
from .anticipation_artifact import read_artifact
from .interaction_features import CandidateKey, FeatureConfig, FeatureWindow


def benchmark(root, model_id, device, iterations=50, batches=(1, 16, 64), *, allow_test_fixture=False):
    _, manifest = read_artifact(root, model_id, allow_test_fixture=allow_test_fixture)
    settings = {"features": {**manifest.feature_config, "pose_model": manifest.pose_model,
                              "pose_confidence": manifest.pose_confidence},
                "tracker": manifest.tracker, "confidence": manifest.detection_confidence,
                "model": manifest.detector_model}
    model = load_gru(root, model_id, settings, manifest.horizons_s, device,
                      allow_test_fixture=allow_test_fixture)
    config = FeatureConfig(**manifest.feature_config)
    random = np.random.default_rng(58)
    results = []
    for size in batches:
        windows = []
        for i in range(size):
            values = random.normal(0, 0.1, (config.steps, 149))
            windows.append(FeatureWindow(CandidateKey(i + 100, (1,)), tuple(map(tuple, values)),
                                           ((True,) * 149,) * config.steps,
                                           tuple(t / config.sample_hz for t in range(config.steps)),
                                           tuple(range(config.steps)), True))
        for _ in range(5): model.scores(windows)
        samples = [model.scores(windows)[1] for _ in range(iterations)]
        result = {"batch_size": size, "iterations": iterations}
        for key in ("forward_ms", "inference_ms"):
            data = sorted(s[key] for s in samples)
            result[key] = {"median": float(np.median(data)),
                           "p95": data[max(0, (len(data) * 95 + 99) // 100 - 1)]}
        results.append(result)
    return {"model_version": manifest.model_version, "artifact_purpose": manifest.purpose,
            "weights_sha256": manifest.weights_sha256, "device": device,
            "platform": platform.platform(), "python": platform.python_version(),
            "torch": model.torch.__version__, "torch_threads": model.torch.get_num_threads(),
            "architecture": manifest.architecture.model_dump(), "steps": config.steps,
            "input_features": 298, "input_kind": "synthetic_finite_ready_windows",
            "accuracy_measured": False, "vision_capture_latency_measured": False,
            "timing": "synchronized forward/softmax/device-to-host and total encoding+inference wall time",
            "results": results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models-root", default="models/anticipation")
    parser.add_argument("--model-id", required=True)
    parser.add_argument("--device", choices=("cpu", "mps", "cuda:0"), default="cpu")
    parser.add_argument("--iterations", type=int, default=50)
    parser.add_argument("--allow-test-fixture", action="store_true", help="benchmark-only; output remains explicitly diagnostic")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if not 1 <= args.iterations <= 10000: parser.error("iterations must be in [1,10000]")
    report = benchmark(args.models_root, args.model_id, args.device, args.iterations,
                        allow_test_fixture=args.allow_test_fixture)
    output = json.dumps(report, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output)
    print(output)


if __name__ == "__main__":
    main()
