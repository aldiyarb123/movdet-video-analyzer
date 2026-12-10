"""DIP-58 reference architecture shared by training/export and inference.

Import only when ML dependencies are installed. Each window starts with zero GRU
state: hidden state is never shared between candidates, files or connections.
"""
from __future__ import annotations

import torch
from torch import nn

from .interaction_features import FEATURE_NAMES


class ActionGRU(nn.Module):
    def __init__(self, hidden_size=128, num_layers=2, horizons=1, labels=3, dropout=0.0):
        super().__init__()
        self.gru = nn.GRU(len(FEATURE_NAMES) * 2, hidden_size, num_layers=num_layers,
                          batch_first=True, bidirectional=False,
                          dropout=dropout if num_layers > 1 else 0.0)
        self.head = nn.Linear(hidden_size, horizons * labels)
        self.horizons, self.labels = horizons, labels

    def forward(self, windows):
        sequence, _ = self.gru(windows)
        return self.head(sequence[:, -1]).reshape(-1, self.horizons, self.labels)
