"""Optional demonstrations, isolated from the formal protocol and live factory state."""

from hashlib import sha256
from io import BytesIO

import pandas as pd

from src.heat_recovery import synthetic_demo_config
from src.robust_schedule import PolicyLock, compare_schedules
from .formatting import clock
from .views import metrics, number, table, warnings

DESIGNS = {"Short": 10, "Long": 20}


def design(source, name):
    frame = pd.read_csv(BytesIO(source))
    pair = frame[frame.machine_id.isin(["A", "C"])].copy()
    pair.loc[pair.machine_id == "C", ["latest_start_min", "flexible"]] = [620, True]
    events = {"nominal": None, "delay": dict(type="source_delay", machine_id="A",
                                             delay_min=DESIGNS[name])}
    result = compare_schedules(pair, synthetic_demo_config(), events, step_min=10)
    if not result["is_valid"]:
        raise ValueError(result["errors"])
    return pair, result


def comparison(source, name, reveal, cache):
    controls = "".join(
        f'<button class="apply" data-choice="Compare{k}">Compare {v} min</button>'
        for k, v in DESIGNS.items())
    intro = f"""<h2>Uncertainty · comparison only</h2>
    <p>Separate A–C example · A starts at 10:00 or is delayed.
    C may start at 10:00, 10:10 or 10:20. Three plans × two cases.
    These controls leave scheduling, playback and impact unchanged.</p>
    <div class="preset">{controls}</div>"""
    if not name:
        return intro
    key = (sha256(source).hexdigest(), name)
    if cache.get("key") != key or not isinstance(cache["report"]["lock"], PolicyLock):
        cache.clear()
        pair, report = design(source, name)
        cache.update(key=key, pair=pair, report=report)
    report = cache["report"]
    lock = report["lock"]

    def energy(kj):
        return number(kj / 3600, 4)

    rows = []
    for policy, starts in lock.choices:
        m = report["metrics"][policy]
        rows.append((policy.replace("_", " ").title(), clock(starts[1]),
                     energy(m["energy_kj"]["nominal"]), energy(m["energy_kj"]["delay"]),
                     energy(m["minimum_kj"]), energy(m["max_regret_kj"]),
                     energy(m["nominal_sacrifice_kj"]), m["movement_min"],
                     ", ".join(m["worst_regret_events"])))
    result = table(["Policy", "C start", "Nominal", "Delay", "Minimum", "Max regret",
                    "Nominal loss", "Move (min)", "Worst regret case"], rows)
    traces = []
    for key, label in (("nominal", "Nominal"), ("delay", "Delayed")):
        details = []
        for policy, starts in lock.choices:
            stage = report["replays"][starts]["stages"][key]["recovery"]
            for a in stage["allocations"]:
                details.append((policy.replace("_", " ").title(),
                                clock(a["start_min"]), clock(a["end_min"]),
                                number(a["transfer_power_kw"], 3),
                                energy(a["recovered_energy_kj"])))
        body = table(["Policy", "Start", "End", "kW", "kWh"], details)
        traces.append(f"<details><summary>{label} A–C transfers</summary>{body}</details>")
    intro += f"""<section class="comparison" tabindex="-1">
    <h2>Locked plans · {DESIGNS[name]} min delay</h2>
    <p>Energy in kWh · Regret is the gap to the best plan in hindsight for each case.
    Minimax regret minimizes the largest gap. Equal weighting is illustrative.
    No operational recommendation. Lock {lock.digest[:12]}.</p>{result}
    {"".join(traces)}{warnings(report)}"""
    if not reveal:
        return intro + '<button class="link" data-choice="Reveal">Test locked plans on a separate delay</button></section>'
    if "challenge" not in cache:
        event = dict(type="source_delay", machine_id="A", delay_min=9)
        score = compare_schedules(cache["pair"], synthetic_demo_config(), {"check": event},
                                  step_min=10, locked=lock)
        if not score["is_valid"]:
            raise ValueError(score["errors"])
        cache["challenge"] = score
    check = cache["challenge"]
    extra = table(["Locked policy", "Recovered kWh", "Regret kWh"], [
        (k.replace("_", " ").title(), energy(m["minimum_kj"]), energy(m["max_regret_kj"]))
        for k, m in check["metrics"].items()])
    return intro + f"""<h2>Illustrative check · A delayed 9 minutes</h2>
        <p>Same starts. Hindsight ceiling {energy(check["oracle_kj"]["check"])} kWh.
        Repeated previews cannot establish independent performance.</p>{extra}</section>"""


def calibrate(source):
    """Use only the first 50 complete dates of the chronological local file."""
    from src import duration_prediction as dp
    from src.duration_uncertainty import calibration_rank

    data = pd.read_csv(BytesIO(source), nrows=200)
    if not dp.validate_historical_data(data)["is_valid"]:
        raise ValueError("Invalid batches")
    data = data.sort_values(["date", "machine_id"])
    if data.date.nunique() != 50 or not data.groupby("date").size().eq(4).all():
        raise ValueError("Incomplete dates")
    fit, cal = data.iloc[:120], data.iloc[120:]
    pipeline = dp._pipeline("linear").fit(fit[dp.FEATURES], fit[dp.TARGET])
    pred = dp._positive(pipeline.predict(cal[dp.FEATURES]))
    errors = abs(cal[dp.TARGET].to_numpy() - pred).reshape(20, 4).max(axis=1)
    radius = sorted(errors)[calibration_rank(20, .9) - 1]
    return dict(pipeline=pipeline, metadata=dict(target=.9, radius_min=float(radius),
                machine_ranges=dp._limits(fit), shifts=sorted(fit["shift"].unique()),
                fit_id=sha256(data.to_csv(index=False, lineterminator="\n").encode()).hexdigest()))


def band(model, batch):
    from src.duration_uncertainty import predict_interval

    description = """<h2>Joint daily band · 90% target</h2>
    <p>Separate linear fit on 30 synthetic dates. Radius uses rank 19 of 20 daily
    maximum errors across four machines. Retrospective target only. Actual coverage
    is unverified. This band belongs to its own center and never feeds scheduling.</p>"""
    try:
        b = predict_interval(model, batch.machine, float(batch.volume), batch.shift,
                             float(batch.temperature))
    except (TypeError, ValueError, OverflowError):
        return description + '<p role="alert">Outside the separate fit’s supported inputs.</p>'
    values = metrics([("Separate center", number(b["center_min"], 2) + " min"),
                      ("Lower", number(b["lower_min"], 2) + " min"),
                      ("Upper", number(b["upper_min"], 2) + " min")])
    note = " Lower endpoint adjusted to zero." if b["lower_adjusted"] else ""
    return description + values + f'<p>Calibration input {b["fit_id"][:12]}.{note}</p>'
