"""DIP-58: real train/export/runtime boundary, content identity and reviewed video intake."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import cv2
import jsonschema
import numpy as np
import pytest

from src.data.aa_labels import load_dataset
from src.data.aa_prepare_recording import prepare
from src.data.aa_provenance import split_fingerprint, training_data_kind, training_fingerprint
from src.vision.interaction_features import CandidateKey, FeatureFrame, FeatureWindow

ROOT = Path(__file__).resolve().parents[1]


def test_fingerprint_tracks_content_not_zip_timestamps_or_heldout_data(tmp_path):
    for name in ('train', 'val'):
        np.savez_compressed(tmp_path / f'windows_{name}.npz', values=np.ones((2, 3, 149)), mask=np.ones((2, 3, 149), bool))
    first = split_fingerprint(tmp_path / 'windows_train.npz')
    with zipfile.ZipFile(tmp_path / 'windows_train.npz') as archive:
        contents = {name: archive.read(name) for name in archive.namelist()}
    with zipfile.ZipFile(tmp_path / 'windows_train.npz', 'w') as archive:
        for name, content in contents.items():
            archive.writestr(zipfile.ZipInfo(name, date_time=(2026, 12, 10, 0, 0, 0)), content)
    assert split_fingerprint(tmp_path / 'windows_train.npz') == first
    meta = {'normalisation': {'mean': [0]}, 'feature_schema': {}, 'data_kind': 'unverified'}
    data_hash = training_fingerprint(tmp_path, meta)
    (tmp_path / 'windows_test.npz').write_bytes(b'held-out; must never be opened here')
    assert training_fingerprint(tmp_path, meta) == data_hash
    np.savez_compressed(tmp_path / 'windows_train.npz', values=np.zeros((2, 3, 149)), mask=np.ones((2, 3, 149), bool))
    assert training_fingerprint(tmp_path, meta) != data_hash


def test_fixture_origin_cannot_be_promoted_by_a_copied_real_data_config():
    assert training_data_kind({'data_kind':'real_rgb', 'feature_schema':{'ultralytics_version':'test'}}) == 'synthetic_fixture'
    assert training_data_kind({}) == 'unverified'
    assert training_data_kind({'data_kind':'real_rgb', 'feature_schema':{'ultralytics_version':'8.4.231'}}) == 'real_rgb'


def test_prepared_recording_requires_review_and_preserves_existing_work(tmp_path, monkeypatch):
    video = tmp_path / 'clip.avi'
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'MJPG'), 10, (64, 48))
    for _ in range(5): writer.write(np.zeros((48,64,3),np.uint8))
    writer.release()
    def process(path, **kwargs):
        kwargs['on_features'](FeatureFrame(kwargs['source_id'],0,0.0,'fps',64,48,(),(),()))
        return {'frames':5, 'tracks':[]}
    monkeypatch.setattr('src.data.aa_prepare_recording.track_video', process)
    root = tmp_path / 'data'
    result = prepare(video, root, 'S1_R1','S1','train','synthetic_fixture')
    assert result['status'] == 'annotation_review_pending' and result['feature_frames'] == 1
    original = (root / 'labels/S1_R1.json').read_bytes()
    _, report = load_dataset(root / 'manifest.csv')
    assert any('review is pending' in e for e in report.errors)
    with pytest.raises(ValueError, match='already exists'): prepare(video,root,'S1_R1','S1','train','synthetic_fixture')
    assert (root / 'labels/S1_R1.json').read_bytes() == original
    with pytest.raises(ValueError, match='session'): prepare(video,root,'S1_R2','S1','val','synthetic_fixture')
    with pytest.raises(ValueError, match='separate'): prepare(video,root,'S2_R1','S2','val','real_rgb')


def test_new_training_export_matches_runtime_and_published_schema(tmp_path, monkeypatch):
    torch = pytest.importorskip('torch')
    from test_aa_gru_training import make_run
    from test_interaction_features import scene, poses
    from src.training.aa_gru import probabilities
    from src.vision.anticipation import ForecastSession, load_gru
    from src.vision.anticipation_artifact import ArtifactError, encode_windows, read_artifact
    from src.vision.interaction_features import FeatureConfig, InteractionFeatureExtractor

    run, results = make_run(tmp_path)
    assert results['artifact_purpose'] == 'test_fixture'
    with pytest.raises(ArtifactError) as error: read_artifact(run, 'artifact')
    assert error.value.code == 'untrained_artifact'
    _, manifest = read_artifact(run, 'artifact', allow_test_fixture=True)
    assert results['data']['content_fingerprint'][:32] in manifest.training.data_version
    settings = {'features': {**manifest.feature_config, 'pose_model':manifest.pose_model,
                              'pose_confidence':manifest.pose_confidence},
                'tracker':manifest.tracker, 'confidence':manifest.detection_confidence}
    loaded = load_gru(run, 'artifact', settings, manifest.horizons_s, allow_test_fixture=True)
    config = FeatureConfig(**manifest.feature_config)
    extractor = InteractionFeatureExtractor(config)
    for i in range(config.steps): frame = extractor.update(scene(i / config.sample_hz), poses())
    windows = [extractor.window(c.key) for c in frame.candidates if c.ready]
    assert windows
    encoded = encode_windows(windows, manifest.normalization)
    with torch.inference_mode(): logits = loaded.model(torch.from_numpy(encoded)).numpy()
    expected = probabilities(logits, manifest.temperature)
    actual, _ = loaded.scores(windows)
    assert np.allclose(actual, expected, atol=1e-6)
    record = ForecastSession(loaded, manifest.horizons_s).process(frame, extractor)
    schema = json.loads((ROOT / 'docs/schemas/action-anticipation/runtime-forecast.schema.json').read_text())
    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    validator.validate(record)
    for forecast in record['forecasts']:
        validator.validate(forecast)
        assert isinstance(forecast['issued_at'], str) and forecast['artifact_purpose'] == 'test_fixture'
    broken = dict(record['forecasts'][0], issued_at=frame.timestamp_s)
    with pytest.raises(jsonschema.ValidationError): validator.validate(broken)
    # A repeat must preserve the published run and reject before expensive training.
    from src.training import aa_gru
    original = {name: (run / name).read_bytes() for name in ('results.json', 'artifact/weights.pt')}
    def unexpected_training(*args, **kwargs):
        pytest.fail('An existing artifact must be rejected before training')
    monkeypatch.setattr(aa_gru, 'train_one', unexpected_training)
    with pytest.raises(FileExistsError, match='immutable artifact'):
        aa_gru.main(['--config', str(tmp_path / 'gru.json')])
    assert all((run / name).read_bytes() == contents for name, contents in original.items())
