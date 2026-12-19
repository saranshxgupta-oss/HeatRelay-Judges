"""Independent synthetic production study. No schedule or model uploads."""

from dataclasses import dataclass
from html import escape
from io import BytesIO

import pandas as pd

from .views import metrics, number, select, table


@dataclass(frozen=True)
class Batch:
    machine: str = "A"
    shift: str = "Morning"
    volume: str = "1254"
    temperature: str = "70"


def train(source):
    from src.duration_prediction import train_duration_model

    return train_duration_model(pd.read_csv(BytesIO(source)))


def evaluate(model, batch):
    from src.duration_prediction import predict_duration

    return predict_duration(model, batch.machine, float(batch.volume),
                            batch.shift, float(batch.temperature))


def render_lab(model, report, batch):
    meta = model["metadata"]
    ranges = meta["machine_ranges"]
    key = meta["model"]
    score = report["test"][key]
    residual = score["residual_min"]
    try:
        minutes = evaluate(model, batch)
        result = metrics([
            ("Production estimate", f"{minutes:.2f} min"),
            ("Test MAE", f'{score["mae"]:.4f} min'),
            ("Test RMSE", f'{score["rmse"]:.4f} min'),
            ("Test R²", number(score["r2"], 4)),
        ])
    except (TypeError, ValueError, OverflowError) as error:
        result = f'<p role="alert">Prediction unavailable. Check machine, shift and ranges. {escape(str(error))}</p>'
    bounds = table(["Machine", "Batch volume (L)", "Process start (°C)"], [
        (machine, *(f"{a:g} – {b:g}" for a, b in (spec["batch_volume_l"], spec["starting_temp_c"])))
        for machine, spec in ranges.items()
    ])
    comparison = table(["Predictor", "Validation MAE", "Test MAE", "Test RMSE", "Test R²"], [
        (name.replace("_", " ").title(), number(row["mae"], 4),
         *(number(report["test"][name][metric], 4) if name in report["test"] else "—"
           for metric in ("mae", "rmse", "r2")))
        for name, row in report["validation"].items()
    ])
    errors = metrics([(label, number(residual[k], 3) + " min") for k, label in (
        ("mean", "Mean"), ("p05", "5th percentile"), ("median", "Median"), ("p95", "95th percentile"))])
    train_n, valid_n, test_n = report["sizes"]
    outside = report["outside_range_rows"]
    return f"""
    <button class="link" data-choice="Schedule">← Back to scheduling</button>
    <h2>Production batch</h2>
    <p>Use production inputs only. Water volume and inlet temperature cannot substitute for them.
    Predictions never change thermal windows or recovery.</p>
    <form class="filters lab">
      {select(batch, "machine", "Machine", {k: k for k in ranges})}
      {select(batch, "shift", "Production shift", {k: k for k in meta["shifts"]})}
      <label>Batch volume (L)<input required type="number" step="any" name="volume" value="{escape(batch.volume)}"></label>
      <label>Process start (°C)<input required type="number" step="any" name="temperature" value="{escape(batch.temperature)}"></label>
      <button class="apply">Predict duration</button>
    </form>
    <div class="prediction" tabindex="-1" role="status">{result}</div>
    <div class="study">
      <section><h2>Observed training ranges</h2>{bounds}
      <p>Final fit on {meta["training_rows"]} synthetic batches. Bounds describe observations.
      They cannot certify equipment limits or every combination.</p></section>
      <section><h2>Model comparison</h2>{comparison}
      <p>Chronological split of {train_n} training, {valid_n} validation and {test_n} test batches.
      Selected {key} by validation mean absolute error (MAE). Errors are in minutes.
      Dashes indicate candidates excluded from held-out testing.</p></section>
    </div>
    <h2>Held-out residuals · actual minus predicted</h2>{errors}
    <p>Positive residuals indicate underprediction. These empirical percentiles provide no calibrated prediction interval.
    Offline scoring includes batches beyond fitting ranges ({outside["validation"]} validation, {outside["test"]} test).
    Interactive predictions reject extrapolation.</p>
    <p>Source · historical_batches.csv and MODEL_CARD.md. Later dates from the same synthetic generator
    cannot establish industrial accuracy.</p>"""
