"""DIP-54: hand-to-object distance / closing velocity baseline and logistic regression."""

import numpy as np

from src.evaluation.aa_baseline import (DistanceVelocityBaseline, LogisticBaseline, WRISTS,
                                        candidate_action, nearest_wrist)
from src.vision.interaction_features import FEATURE_NAMES

F = len(FEATURE_NAMES)


def window(distance, speed, *, visible=True, n=1, steps=30):
    values = np.full((n, steps, F), 0.5, dtype=np.float32)
    mask = np.ones((n, steps, F), dtype=bool)
    for d, v in WRISTS:
        values[..., d], values[..., v] = 0.9, 0.0
    d, v = WRISTS[0]
    values[..., d], values[..., v] = distance, speed
    if not visible:
        mask[..., d] = False
    return values, mask


def test_masked_wrist_is_not_a_zero_distance():
    values, mask = window(0.0, 0.0, visible=False)
    d, _, vis = nearest_wrist(values, mask)
    assert d[0, -1] == 0.9 and vis[0, -1]  # falls back to the visible wrist at 0.9


def test_score_grows_when_closer_and_approaching():
    model = DistanceVelocityBaseline(max_distance=0.2)
    far = model.score(*window(0.15, 0.05))
    near = model.score(*window(0.05, 0.05))
    leaving = model.score(*window(0.05, -0.05))
    too_far = model.score(*window(0.5, 0.5))
    assert near > far > 0
    assert leaving[0] == 0 and too_far[0] == 0


def test_logistic_regression_separates_approach_from_idle():
    approach = window(0.05, 0.1, n=20)
    idle = window(0.6, 0.0, n=20)
    values = np.concatenate([approach[0], idle[0]])
    mask = np.concatenate([approach[1], idle[1]])
    y = np.array([1] * 20 + [0] * 20)
    model = LogisticBaseline().fit(values, mask, y)
    scores = model.score(values, mask)
    assert scores[:20].min() > 0.5 > scores[20:].max()
    assert np.array_equal(scores, LogisticBaseline().fit(values, mask, y).score(values, mask))


def test_action_comes_from_candidate_people():
    assert candidate_action("1") == "pickup"
    assert candidate_action("1,2") == "handover"
