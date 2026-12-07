"""LightGBM quantile model: one booster per quantile, saved as text files."""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Self

import lightgbm as lgb
import numpy as np
import pandas as pd

from gridcast.domain.contract import QUANTILES
from gridcast.domain.features import FEATURE_SETS
from gridcast.domain.metrics import QUANTILE_COLUMNS

METADATA_FILE = "model.json"
DAYS_PER_YEAR = 365.25
CALIBRATIONS = ("constant", "scaled")
TARGETS = ("load", "residual")
RESIDUAL_BASE = "load_weekday_mean"  # with target "residual" the boosters learn load minus this
MEDIAN = 0.5
MIN_WIDTH_MW = 1.0  # floor for the raw P10-P90 width in scaled calibration


@dataclass(frozen=True)
class TrainConfig:
    feature_set: str = "v1"
    num_boost_round: int = 400
    learning_rate: float = 0.05
    num_leaves: int = 31
    min_data_in_leaf: int = 200
    # P10/P90 only; None: the same as P50
    tail_min_data_in_leaf: int | None = None
    lambda_l2: float = 0.0
    feature_fraction: float = 0.9
    calibration_days: int = 28
    # "constant" adds the same margin to every interval; "scaled" a multiple of its raw width.
    calibration: str = "constant"
    # "load": the boosters predict load; "residual": load minus the weekday mean of the lags.
    target: str = "load"
    # Refit the boosters on all days, calibration days included, after the margin is set.
    refit: bool = False
    # Sample weight halves every this many years back from the last fitted row; None: equal.
    recency_half_life_years: float | None = None
    seed: int = 42

    def __post_init__(self) -> None:
        if self.calibration not in CALIBRATIONS:
            raise ValueError(f"calibration must be one of {CALIBRATIONS}")
        if self.target not in TARGETS:
            raise ValueError(f"target must be one of {TARGETS}")
        if self.recency_half_life_years is not None and self.recency_half_life_years <= 0:
            raise ValueError("recency_half_life_years must be positive")

    def weights(self, index: pd.DatetimeIndex) -> np.ndarray | None:
        """Recency weights per row: 1 for the last row, 0.5 one half-life earlier."""
        if self.recency_half_life_years is None:
            return None
        age_years = (index.max() - index).total_seconds() / 86_400 / DAYS_PER_YEAR
        return np.power(0.5, age_years.to_numpy() / self.recency_half_life_years)

    def params(self, quantile: float) -> dict[str, Any]:
        return {
            "objective": "quantile",
            "alpha": quantile,
            "learning_rate": self.learning_rate,
            "num_leaves": self.num_leaves,
            "min_data_in_leaf": (
                self.min_data_in_leaf
                if quantile == MEDIAN or self.tail_min_data_in_leaf is None
                else self.tail_min_data_in_leaf
            ),
            "lambda_l2": self.lambda_l2,
            "feature_fraction": self.feature_fraction,
            "seed": self.seed,
            "deterministic": True,
            "force_row_wise": True,
            "num_threads": 1,
            "verbose": -1,
        }


@dataclass
class QuantileModel:
    """P10/P50/P90 boosters; `margin` widens P10-P90 to the target coverage (conformal).

    With "scaled" calibration `margin` is a share of each row's raw P10-P90 width.
    """

    config: TrainConfig
    boosters: dict[float, lgb.Booster]
    margin: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def features(self) -> list[str]:
        return list(FEATURE_SETS[self.config.feature_set])

    @classmethod
    def fit(cls, features: pd.DataFrame, target: pd.Series, config: TrainConfig) -> Self:
        columns = list(FEATURE_SETS[config.feature_set])
        label = target.to_numpy(dtype=float) - _base(features, config)
        usable = np.isfinite(label)
        features = features[usable]
        weight = config.weights(pd.DatetimeIndex(features.index))
        data = lgb.Dataset(
            features[columns], label=label[usable], weight=weight, free_raw_data=False
        )
        boosters = {
            q: lgb.train(config.params(q), data, num_boost_round=config.num_boost_round)
            for q in QUANTILES
        }
        return cls(config, boosters, metadata={"rows": len(features)})

    def calibrate(self, features: pd.DataFrame, target: pd.Series, coverage: float) -> None:
        """Set `margin` so that P10-P90 covers `coverage` of held-out rows (split conformal)."""
        raw = self._raw(features)
        actual = target.to_numpy(dtype=float)
        scores = np.maximum(raw[:, 0] - actual, actual - raw[:, -1]) / self._unit(raw)
        level = min(1.0, np.ceil((len(scores) + 1) * coverage) / len(scores))
        self.margin = float(np.quantile(scores, level, method="higher"))

    def _unit(self, raw: np.ndarray) -> np.ndarray:
        """What `margin` is measured in per row: 1 MW, or the raw interval width."""
        if self.config.calibration == "scaled":
            return np.asarray(np.maximum(raw[:, -1] - raw[:, 0], MIN_WIDTH_MW))
        return np.ones(len(raw))

    def _raw(self, features: pd.DataFrame) -> np.ndarray:
        predicted = np.column_stack(
            [np.asarray(self.boosters[q].predict(features[self.features])) for q in QUANTILES]
        )
        return np.asarray(np.sort(predicted, axis=1) + _base(features, self.config)[:, None])

    def predict(self, features: pd.DataFrame) -> pd.DataFrame:
        """P10, P50 and P90 per row; quantiles never cross."""
        raw = self._raw(features)
        median = raw[:, 1]
        margin = self.margin * self._unit(raw)
        low = np.minimum(raw[:, 0] - margin, median)
        high = np.maximum(raw[:, 2] + margin, median)
        return pd.DataFrame(
            np.column_stack([low, median, high]),
            index=features.index,
            columns=list(QUANTILE_COLUMNS.values()),
        )

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for q, column in QUANTILE_COLUMNS.items():
            self.boosters[q].save_model(directory / f"{column}.txt")
        document = {
            "config": asdict(self.config),
            "features": self.features,
            "margin": self.margin,
            **self.metadata,
        }
        (directory / METADATA_FILE).write_text(json.dumps(document, indent=2, default=str) + "\n")

    @classmethod
    def load(cls, directory: Path) -> Self:
        document = json.loads((directory / METADATA_FILE).read_text())
        config = TrainConfig(**document.pop("config"))
        margin = float(document.pop("margin"))
        document.pop("features")
        boosters = {
            q: lgb.Booster(model_file=directory / f"{column}.txt")
            for q, column in QUANTILE_COLUMNS.items()
        }
        return cls(config, boosters, margin, document)


def _base(features: pd.DataFrame, config: TrainConfig) -> np.ndarray:
    """What the boosters' output is added to: 0, or the weekday mean for residual targets."""
    if config.target == "residual":
        return features[RESIDUAL_BASE].to_numpy(dtype=float)
    return np.zeros(len(features))
