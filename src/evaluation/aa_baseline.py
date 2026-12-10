"""Prediction baselines for action anticipation (DIP-54).

Both models read the same DIP-53 windows (DIP-52 ``interaction-v1`` features)
as the GRU, so the GRU's contribution can be measured against them.

* ``distance_velocity``: hand-to-object distance and closing velocity of the
  nearest visible wrist at issue time. Score = 1 / (1 + time-to-contact),
  zero when the wrist is farther than ``max_distance`` or not approaching.
* ``logistic_regression``: a small L2-regularised logistic regression on the
  same hand/object summary values (numpy, deterministic, no extra dependency).

The action is not learned by the baselines: a candidate with one person
predicts ``pickup``, a candidate with two people predicts ``handover``.
Missing measurements use their DIP-52 masks and never count as zero distance.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from src.vision.interaction_features import FEATURE_NAMES

_IDX = {name: i for i, name in enumerate(FEATURE_NAMES)}
WRISTS = [
    (_IDX[f"person_{slot}_{side}_wrist_distance"], _IDX[f"person_{slot}_{side}_wrist_closing_speed"])
    for slot in ("a", "b")
    for side in ("left", "right")
]
OBJ_VX, OBJ_VY = _IDX["object_vx"], _IDX["object_vy"]
RECENT_ROWS = 10  # last 1 s at 10 Hz


def candidate_action(person_ids: str) -> str:
    return "handover" if len([p for p in person_ids.split(",") if p]) >= 2 else "pickup"


def nearest_wrist(values: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per row: distance and closing speed of the nearest visible wrist, and visibility.

    ``values``/``mask``: (n, steps, F). Returns arrays of shape (n, steps).
    """

    dist = np.stack([np.where(mask[..., d] & mask[..., v], values[..., d], np.inf) for d, v in WRISTS], -1)
    speed = np.stack([values[..., v] for _, v in WRISTS], -1)
    best = dist.argmin(-1)
    d = np.take_along_axis(dist, best[..., None], -1)[..., 0]
    s = np.take_along_axis(speed, best[..., None], -1)[..., 0]
    visible = np.isfinite(d)
    return np.where(visible, d, 0.0), np.where(visible, s, 0.0), visible


def summary_features(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Per-window hand/object summary used by logistic regression: (n, 9)."""

    d, s, vis = nearest_wrist(values, mask)
    recent = slice(-RECENT_ROWS, None)
    vis_r = vis[:, recent]
    count = np.maximum(vis_r.sum(1), 1)
    d_mean = np.where(vis_r, d[:, recent], 0).sum(1) / count
    s_mean = np.where(vis_r, s[:, recent], 0).sum(1) / count
    obj_ok = mask[:, -1, OBJ_VX] & mask[:, -1, OBJ_VY]
    obj_speed = np.where(obj_ok, np.hypot(values[:, -1, OBJ_VX], values[:, -1, OBJ_VY]), 0.0)
    return np.stack(
        [d[:, -1], s[:, -1], vis[:, -1].astype(float), d_mean, s_mean,
         vis_r.mean(1), obj_speed, obj_ok.astype(float), d[:, -1] * vis[:, -1]],
        axis=1,
    ).astype(np.float64)


@dataclass
class DistanceVelocityBaseline:
    max_distance: float = 0.1  # image diagonals

    name = "distance_velocity"

    def fit(self, values, mask, y):  # no learned weights; thresholds are tuned on validation
        return self

    def score(self, values: np.ndarray, mask: np.ndarray) -> np.ndarray:
        d, s, vis = nearest_wrist(values, mask)
        d, s, vis = d[:, -1], s[:, -1], vis[:, -1]
        ttc = np.where(s > 0, d / np.maximum(s, 1e-9), np.inf)
        return np.where(vis & (d <= self.max_distance), 1.0 / (1.0 + ttc), 0.0)

    def params(self) -> dict:
        return {"max_distance": self.max_distance}


@dataclass
class LogisticBaseline:
    l2: float = 1e-3
    iterations: int = 800
    learning_rate: float = 0.2

    name = "logistic_regression"

    def fit(self, values, mask, y):
        x = summary_features(values, mask)
        self.mean_ = x.mean(0)
        self.std_ = np.where(x.std(0) < 1e-8, 1.0, x.std(0))
        x = (x - self.mean_) / self.std_
        y = np.asarray(y, dtype=float)
        pos = max(y.sum(), 1.0)
        neg = max(len(y) - y.sum(), 1.0)
        weight = np.where(y == 1, len(y) / (2 * pos), len(y) / (2 * neg))  # balanced classes
        self.w_ = np.zeros(x.shape[1])
        self.b_ = 0.0
        for _ in range(self.iterations):
            p = 1 / (1 + np.exp(-(x @ self.w_ + self.b_)))
            g = weight * (p - y)
            self.w_ -= self.learning_rate * (x.T @ g / len(y) + self.l2 * self.w_)
            self.b_ -= self.learning_rate * g.mean()
        return self

    def score(self, values, mask):
        x = (summary_features(values, mask) - self.mean_) / self.std_
        return 1 / (1 + np.exp(-(x @ self.w_ + self.b_)))

    def params(self) -> dict:
        return {"l2": self.l2, "weights": self.w_.tolist(), "bias": self.b_,
                "feature_mean": self.mean_.tolist(), "feature_std": self.std_.tolist()}
