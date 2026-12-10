"""Export a flat trained state_dict + explicit metadata into the DIP-58 contract.

python -m src.vision.export_gru --checkpoint trained.pt --metadata metadata.json
    --out models/anticipation/action-gru-v1
No training or quality claim is performed. Existing artifacts are not replaced.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from .anticipation_artifact import ArtifactManifest


def export_artifact(state, metadata, destination):
    import torch
    from .gru_model import ActionGRU

    destination = Path(destination)
    if destination.exists():
        raise FileExistsError("Choose a new model ID/version; the destination already exists")
    manifest = ArtifactManifest.model_validate({**metadata, "weights_sha256": "0" * 64})
    arch = manifest.architecture
    model = ActionGRU(arch.hidden_size, arch.num_layers, len(manifest.horizons_s), len(manifest.labels), arch.dropout)
    if not isinstance(state, dict) or not state or any(
        not isinstance(k, str) or not torch.is_tensor(v) or not torch.isfinite(v).all().item()
        for k, v in state.items()
    ):
        raise ValueError("Export a finite flat state_dict, not a model/optimizer pickle")
    model.load_state_dict(state, strict=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".gru-export-", dir=destination.parent) as tmp:
        stage = Path(tmp) / "artifact"
        stage.mkdir()
        torch.save({k: v.detach().cpu().float() for k, v in state.items()}, stage / "weights.pt")
        manifest.weights_sha256 = hashlib.sha256((stage / "weights.pt").read_bytes()).hexdigest()
        (stage / "manifest.json").write_text(manifest.model_dump_json(indent=2) + "\n")
        stage.rename(destination)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--metadata", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    import torch

    state = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    manifest = export_artifact(state, json.loads(args.metadata.read_text()), args.out)
    print(json.dumps({"model_version": manifest.model_version, "purpose": manifest.purpose,
                      "weights_sha256": manifest.weights_sha256, "artifact": str(args.out)}, indent=2))


if __name__ == "__main__":
    main()
