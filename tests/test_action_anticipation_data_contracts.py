
import json
from pathlib import Path

import jsonschema


SCHEMA_DIR = (
    Path(__file__).resolve().parents[1]
    / "docs"
    / "schemas"
    / "action-anticipation"
)


def load_validator(schema_name):
    schema_path = SCHEMA_DIR / schema_name

    with schema_path.open(encoding="utf-8") as file:
        schema = json.load(file)

    return jsonschema.Draft202012Validator(schema)


OBSERVATION_VALIDATOR = load_validator("observation.schema.json")
FORECAST_VALIDATOR = load_validator("forecast.schema.json")
LATENCY_VALIDATOR = load_validator("latency-measurement.schema.json")


def valid_observation():
    return {
        "request_id": "request_001",
        "source_video_id": "video_001",
        "frame_id": 150,
        "observed_at": 5.0,
        "participant_track_ids": ["person_01"],
        "object_track_id": "object_01",
        "object_category": "backpack",
        "visibility": "clear",
        "data_quality": "good",
        "detection_score": 0.95,
    }


def valid_forecast():
    return {
        "request_id": "request_001",
        "source_video_id": "video_001",
        "frame_id": 150,
        "observation_time": 5.0,
        "participant_track_ids": ["person_01"],
        "object_track_id": "object_01",
        "action": "pickup",
        "horizon_s": 1.0,
        "score": 0.87,
        "issued_at": 5.05,
        "model_version": "1.0.0",
        "data_quality": "good",
    }


def test_valid_observation():
    OBSERVATION_VALIDATOR.validate(valid_observation())


def test_observation_without_object_track_is_valid():
    observation = valid_observation()
    observation["object_track_id"] = None

    OBSERVATION_VALIDATOR.validate(observation)


def test_invalid_observation_category_is_rejected():
    observation = valid_observation()
    observation["object_category"] = "phone"

    assert not OBSERVATION_VALIDATOR.is_valid(observation)


def test_invalid_detection_score_is_rejected():
    observation = valid_observation()
    observation["detection_score"] = 1.5

    assert not OBSERVATION_VALIDATOR.is_valid(observation)


def test_valid_forecast():
    FORECAST_VALIDATOR.validate(valid_forecast())


def test_observation_without_request_id_is_rejected():
    observation = valid_observation()
    del observation["request_id"]

    assert not OBSERVATION_VALIDATOR.is_valid(observation)


def test_forecast_without_request_id_is_rejected():
    forecast = valid_forecast()
    del forecast["request_id"]

    assert not FORECAST_VALIDATOR.is_valid(forecast)


def test_valid_latency_measurement():
    measurement = {
        "request_id": "request_001",
        "system_latency_ms": 125.5,
    }

    LATENCY_VALIDATOR.validate(measurement)


def test_negative_system_latency_is_rejected():
    measurement = {
        "request_id": "request_001",
        "system_latency_ms": -1,
    }

    assert not LATENCY_VALIDATOR.is_valid(measurement)


def test_latency_measurement_without_request_id_is_rejected():
    measurement = {"system_latency_ms": 125.5}

    assert not LATENCY_VALIDATOR.is_valid(measurement)


def test_forecast_with_handover_is_valid():
    forecast = valid_forecast()
    forecast["action"] = "handover"
    forecast["horizon_s"] = 2.0

    FORECAST_VALIDATOR.validate(forecast)


def test_invalid_forecast_horizon_is_rejected():
    forecast = valid_forecast()
    forecast["horizon_s"] = 3.0

    assert not FORECAST_VALIDATOR.is_valid(forecast)


def test_invalid_forecast_score_is_rejected():
    forecast = valid_forecast()
    forecast["score"] = 1.5

    assert not FORECAST_VALIDATOR.is_valid(forecast)


def test_invalid_forecast_action_is_rejected():
    forecast = valid_forecast()
    forecast["action"] = "running"

    assert not FORECAST_VALIDATOR.is_valid(forecast)


def test_forecast_without_model_version_is_rejected():
    forecast = valid_forecast()
    del forecast["model_version"]

    assert not FORECAST_VALIDATOR.is_valid(forecast)
