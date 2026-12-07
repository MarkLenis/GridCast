"""Metrics and tags for the current Azure ML job, through MLflow when it is configured.

Azure ML sets MLFLOW_TRACKING_URI and MLFLOW_RUN_ID in every job, so a step logs to
its own run without starting one. Elsewhere (laptop, CI) logging is a no-op.
"""

import importlib
import math
import os
import re
from collections.abc import Mapping
from typing import Any, Protocol

_UNSAFE = re.compile(r"[^\w\-./ ]")


class Tracker(Protocol):
    def metrics(self, values: Mapping[str, float]) -> None: ...

    def params(self, values: Mapping[str, Any]) -> None: ...

    def tags(self, values: Mapping[str, Any]) -> None: ...


class NullTracker:
    def metrics(self, values: Mapping[str, float]) -> None:
        pass

    def params(self, values: Mapping[str, Any]) -> None:
        pass

    def tags(self, values: Mapping[str, Any]) -> None:
        pass


def metric_name(*parts: str) -> str:
    """MLflow allows letters, digits, `_ - . / ` and spaces in keys."""
    return "/".join(_UNSAFE.sub("_", part) for part in parts)


class MlflowTracker:
    """Logs to the active MLflow run; non-finite metrics are skipped, not sent as NaN."""

    def __init__(self, mlflow: Any) -> None:
        self._mlflow = mlflow

    def metrics(self, values: Mapping[str, float]) -> None:
        finite = {k: float(v) for k, v in values.items() if math.isfinite(float(v))}
        if finite:
            self._mlflow.log_metrics(finite)

    def params(self, values: Mapping[str, Any]) -> None:
        if values:
            self._mlflow.log_params({k: str(v) for k, v in values.items()})

    def tags(self, values: Mapping[str, Any]) -> None:
        if values:
            self._mlflow.set_tags({k: str(v) for k, v in values.items()})


def open_tracker() -> Tracker:
    if not os.environ.get("MLFLOW_TRACKING_URI"):
        return NullTracker()
    return MlflowTracker(importlib.import_module("mlflow"))
