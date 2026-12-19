"""Offline production duration prediction in minutes for synthetic batches."""

import platform
from importlib.metadata import version
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression, Ridge
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .validate_data import _batch_date, _finite_number, validate_historical_data

HISTORY = Path(__file__).resolve().parents[1] / "data" / "historical_batches.csv"
FEATURES = ["machine_id", "batch_volume_l", "shift", "starting_temp_c"]
NUMERIC = ["batch_volume_l", "starting_temp_c"]
TARGET = "actual_duration_min"
SIMPLICITY_ORDER = ("linear", "ridge", "forest")
TIE_MINUTES = 0.05


def split_history(df):
    """Validate the 60-day experiment and keep each calendar day intact."""
    if not isinstance(df, pd.DataFrame) or not df.columns.is_unique:
        raise ValueError("Expected a DataFrame with unique headings")
    report = validate_historical_data(df)
    if not report["is_valid"]:
        raise ValueError(report["errors"])
    data = df[["date", *FEATURES, TARGET]].copy()
    data["date"] = data["date"].map(_batch_date)
    for field in [*NUMERIC, TARGET]:
        data[field] = data[field].astype(float)
    data = data.sort_values(["date", "machine_id"], ignore_index=True)
    days = data["date"].drop_duplicates().tolist()
    if len(days) != 60:
        raise ValueError("Expected 60 distinct dates")
    return tuple(data[data.date.isin(days[start:end])].copy()
                 for start, end in ((0, 40), (40, 50), (50, 60)))


def _pipeline(name):
    estimator = {
        "linear": LinearRegression(),
        "ridge": Ridge(alpha=1.0),
        "forest": RandomForestRegressor(n_estimators=100, random_state=42, n_jobs=1),
    }[name]
    transform = ColumnTransformer([
        ("categories", OneHotEncoder(drop="first"), ["machine_id", "shift"]),
        ("numeric", StandardScaler(), NUMERIC),
    ])
    return Pipeline([("features", transform), ("regressor", estimator)])


def baseline_predictions(fit, evaluation):
    means = fit.groupby("machine_id")[TARGET].mean()
    machine = evaluation.machine_id.map(means)
    if machine.isna().any():
        raise ValueError("Machine absent from fitting period")
    return {"global_mean": np.full(len(evaluation), fit[TARGET].mean()),
            "machine_mean": machine.to_numpy()}


def _positive(values):
    if not np.isfinite(values).all() or np.any(np.asarray(values) <= 0):
        raise ValueError("Expected finite positive durations")
    return values


def metrics(evaluation, predictions, reference_mae):
    """Residuals are actual minus predicted minutes. Improvement is percent."""
    actual = evaluation[TARGET].to_numpy()
    residual = actual - _positive(np.asarray(predictions))
    mae = float(mean_absolute_error(actual, predictions))
    return {
        "mae": mae,
        "rmse": float(root_mean_squared_error(actual, predictions)),
        "r2": float(r2_score(actual, predictions)) if np.ptp(actual) else None,
        "max_error": float(np.max(np.abs(residual))),
        "per_machine_mae": {
            machine: float(np.abs(residual[evaluation.machine_id.eq(machine).to_numpy(dtype=bool)]).mean())
            for machine in sorted(evaluation.machine_id.unique())
        },
        "improvement_pct": 100 * (reference_mae - mae) / reference_mae if reference_mae else None,
        "residual_min": {
            "mean": float(residual.mean()), "std_population": float(residual.std()),
            "p05": float(np.percentile(residual, 5)), "median": float(np.median(residual)),
            "p95": float(np.percentile(residual, 95)),
        },
    }


def _evaluate(fit, evaluation, candidates):
    predictions = baseline_predictions(fit, evaluation)
    reference = mean_absolute_error(evaluation[TARGET], predictions["machine_mean"])
    pipelines = {}
    for name in candidates:
        model = _pipeline(name).fit(fit[FEATURES], fit[TARGET])
        predictions[name] = model.predict(evaluation[FEATURES])
        pipelines[name] = model
    scores = {name: metrics(evaluation, values, reference) for name, values in predictions.items()}
    return scores, pipelines


def _select(scores):
    best = min(scores[name]["mae"] for name in SIMPLICITY_ORDER)
    return next(name for name in SIMPLICITY_ORDER if scores[name]["mae"] <= best + TIE_MINUTES)


def _limits(fit):
    return {machine: {field: (float(group[field].min()), float(group[field].max()))
                      for field in NUMERIC}
            for machine, group in fit.groupby("machine_id")}


def _outside_count(fit, evaluation):
    bounds = _limits(fit)
    return sum(any(not low <= row[field] <= high
                   for field, (low, high) in bounds[row["machine_id"]].items())
               for row in evaluation.to_dict("records"))


def _versions():
    return {"python": platform.python_version(), **{
        package: version(package) for package in ("scikit-learn", "pandas", "numpy", "scipy", "joblib")
    }}


def train_duration_model(df):
    """Return the refitted model bundle and the full chronological evaluation."""
    train, validation, test = split_history(df)
    scores, _ = _evaluate(train, validation, SIMPLICITY_ORDER)
    selected = _select(scores)
    fit = pd.concat([train, validation])
    test_scores, pipelines = _evaluate(fit, test, [selected])
    metadata = {
        "model": selected, "features": FEATURES.copy(), "target": TARGET,
        "training_period": (str(fit.date.min()), str(fit.date.max())),
        "training_rows": len(fit), "versions": _versions(),
        "shifts": sorted(fit["shift"].unique()), "machine_ranges": _limits(fit),
    }
    report = {
        "sizes": [len(train), len(validation), len(test)],
        "validation": scores, "test": test_scores,
        "outside_range_rows": {"validation": _outside_count(train, validation),
                               "test": _outside_count(fit, test)},
    }
    return {"pipeline": pipelines[selected], "metadata": metadata}, report


def predict_duration(model, machine_id, batch_volume_l, shift, starting_temp_c):
    """Predict production minutes only within observed per-machine bounds."""
    metadata = model["metadata"]
    if not isinstance(machine_id, str) or machine_id not in metadata["machine_ranges"]:
        raise ValueError("Unsupported machine_id")
    if not isinstance(shift, str) or shift not in metadata["shifts"]:
        raise ValueError("Missing or unsupported shift")
    row = {"machine_id": machine_id, "shift": shift}
    for field, value in zip(NUMERIC, (batch_volume_l, starting_temp_c)):
        number = _finite_number(value)
        low, high = metadata["machine_ranges"][machine_id][field]
        if number is None or not low <= number <= high:
            raise ValueError(f"{field} must be finite and within [{low}, {high}]")
        row[field] = number
    result = model["pipeline"].predict(pd.DataFrame([row], columns=FEATURES))
    return float(_positive(result)[0])


def save_model(model, path):
    """Write a local .joblib bundle, including fitted transformations."""
    if Path(path).suffix != ".joblib":
        raise ValueError("Expected a .joblib path")
    joblib.dump(model, path)


def load_model(path, *, trusted=False):
    """Only the caller can establish provenance before deserialization."""
    if trusted is not True:
        raise ValueError("Only load trusted local models")
    model = joblib.load(path)
    metadata = model["metadata"]
    if (metadata["features"] != FEATURES or metadata["target"] != TARGET
            or metadata["versions"] != _versions()):
        raise ValueError("Incompatible schema or dependency versions")
    return model
