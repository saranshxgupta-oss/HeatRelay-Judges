"""Retrospective daily joint bands. No thermal inputs or scheduling dependencies."""

from fractions import Fraction
from hashlib import sha256
from math import ceil, fsum, isfinite
from numbers import Real

import numpy as np
import pandas as pd

from . import duration_prediction as dp
from .validate_data import MACHINE_PROCESSES


def calibration_rank(n, coverage):
    """One-based split conformal rank with exact decimal target arithmetic."""
    if (not isinstance(n, int) or isinstance(n, bool) or n < 1
            or isinstance(coverage, bool) or not isinstance(coverage, Real)
            or not 0 < coverage < 1):
        raise ValueError("Invalid calibration count or target")
    rank = ceil((n + 1) * Fraction(str(coverage)))
    if rank > n:
        raise ValueError("Insufficient dates for a finite band")
    return rank


def interval(center, radius):
    if not (isfinite(center) and center > 0 and isfinite(radius) and radius >= 0
            and isfinite(center + radius)):
        raise ValueError("Invalid prediction or radius")
    return dict(center_min=center, lower_min=max(0.0, center - radius),
                upper_min=center + radius, lower_adjusted=center < radius)


def predict_interval(model, machine_id, batch_volume_l, shift, starting_temp_c):
    """Guarded interactive estimate using only the dedicated linear fit."""
    center = dp.predict_duration(model, machine_id, batch_volume_l, shift, starting_temp_c)
    meta = model["metadata"]
    return dict(**interval(center, meta["radius_min"]), fit_id=meta["fit_id"],
                target=meta["target"], scope="joint daily, retrospective")


def _summarize(rows, coverage):
    days = {}
    for row in rows:
        days.setdefault(row["date"], []).append(row["covered"])

    def average(key):
        return fsum(r[key] for r in rows) / len(rows)

    groups = {}
    for field in ("machine_id", "shift"):
        groups[field] = {}
        for value in sorted({r[field] for r in rows}):
            group = [r for r in rows if r[field] == value]
            groups[field][value] = dict(count=len(group), covered=sum(r["covered"] for r in group))
    return dict(daily_coverage=sum(map(all, days.values())) / len(days),
                batch_coverage=sum(r["covered"] for r in rows) / len(rows),
                target=coverage, days=len(days), days_covered=sum(map(all, days.values())),
                batches=len(rows), batches_covered=sum(r["covered"] for r in rows),
                lower_misses=sum(r["actual_min"] < r["lower_min"] for r in rows),
                upper_misses=sum(r["actual_min"] > r["upper_min"] for r in rows),
                mean_width_min=average("width_min"), mae_min=average("absolute_error_min"),
                bias_min=average("residual_min"), interval_score_min=average("score_min"),
                groups=groups, rows=rows)


def _evaluate(frame, centers, radius, coverage):
    rows = []
    for row, center in zip(frame.to_dict("records"), centers, strict=True):
        band = interval(float(center), radius)
        low, high, actual = band["lower_min"], band["upper_min"], row[dp.TARGET]
        residual = actual - center
        score = high - low + 2 * max(low - actual, actual - high, 0) / (1 - coverage)
        if not isfinite(score):
            raise ValueError("Non-finite interval score")
        rows.append(dict(**band, date=str(row["date"]), machine_id=row["machine_id"],
                         shift=row["shift"], actual_min=actual, covered=low <= actual <= high,
                         residual_min=float(residual), absolute_error_min=float(abs(residual)),
                         width_min=high - low, score_min=score))
    return _summarize(rows, coverage)


def study(df, coverage=0.90, *, rolling_origin=None):
    """Return (guarded linear fit, audit report). Invalid studies raise ValueError.

    Whole dates only. Default 30/20/10. An explicit origin scores the next five
    dates after a rolling 20-date calibration block. No evaluation data in fit ID.
    """
    rank = calibration_rank(20, coverage)
    data = pd.concat(dp.split_history(df), ignore_index=True)
    if any(set(group.machine_id) != set(MACHINE_PROCESSES)
           for _, group in data.groupby("date")):
        raise ValueError("Every date requires exactly one batch per machine")
    if rolling_origin is None:
        end, horizon = 50, 10
    elif rolling_origin in (45, 50, 55) and isinstance(rolling_origin, int):
        end, horizon = rolling_origin, 5
    else:
        raise ValueError("Unsupported rolling origin")

    fit = data.iloc[:4 * (end - 20)]
    cal = data.iloc[len(fit):4 * end]
    audit = data.iloc[4 * end:4 * (end + horizon)]
    pipe = dp._pipeline("linear").fit(fit[dp.FEATURES], fit[dp.TARGET])
    shifts = sorted(fit["shift"].unique())
    scores = {}
    for frame, label in ((cal, "calibration"), (audit, "audit")):
        if not set(frame["shift"]).issubset(shifts):
            raise ValueError("Shift absent from fit")
        scores[label] = {
            "linear": dp._positive(pipe.predict(frame[dp.FEATURES])),
            "machine_mean": dp._positive(dp.baseline_predictions(fit, frame)["machine_mean"]),
        }

    stamp = data.iloc[:4 * end].to_csv(index=False, lineterminator="\n")
    identity = sha256(f"daily-v1|{coverage}|{dp._versions()}|{stamp}".encode()).hexdigest()
    models = {}
    for name, pred in scores["calibration"].items():
        residual = np.abs(cal[dp.TARGET].to_numpy() - pred)
        daily = residual.reshape(20, 4).max(axis=1).tolist()
        radius = sorted(daily)[rank - 1]
        models[name] = dict(daily_scores_min=daily, radius_min=radius,
                            audit=_evaluate(audit, scores["audit"][name], radius, coverage))
    metadata = dict(machine_ranges=dp._limits(fit), shifts=shifts, fit_id=identity,
                    target=coverage, radius_min=models["linear"]["radius_min"])
    report = dict(scope="retrospective synthetic joint daily coverage, no guarantee",
                  fit_id=identity, target=coverage, rank=rank, models=models,
                  training_ranges=dp._limits(fit), shifts=list(shifts), versions=dp._versions(),
                  dates={k: sorted(set(map(str, v.date))) for k, v in
                         (("fit", fit), ("calibration", cal), ("audit", audit))},
                  outside_range_rows=dict(calibration=dp._outside_count(fit, cal),
                                          audit=dp._outside_count(fit, audit)))
    return {"pipeline": pipe, "metadata": metadata}, report
