"""Prepare immutable-by-convention playback snapshots from engine reports."""

from io import BytesIO
from math import isfinite

import pandas as pd

from src.heat_recovery import evaluate_heat_recovery, synthetic_demo_config
from .scenarios import rescue_case


class ScheduleError(ValueError):
    """A validated engine diagnostic suitable for the dashboard."""


def snapshot(report, schedule):
    if not report["is_valid"]:
        raise ValueError("Invalid recovery report")
    transfers = []
    for entry in report["allocations"]:
        route = entry["source_id"] + entry["consumer_id"]
        start, end = entry["start_min"], entry["end_min"]
        power = entry["transfer_power_kw"]
        if (route not in {"AC", "AD", "BC", "BD"}
                or not all(map(isfinite, (start, end, power)))
                or not 0 <= start < end or power <= 0):
            raise ValueError("Invalid transfer interval")
        transfers.append(dict(route=route, start=start, end=end, power=power))
    windows = {r.machine_id: [r.planned_start_min, r.planned_start_min + r.window_duration_min]
               for r in schedule.itertuples()}
    litres = {r.machine_id: r.water_volume_l for r in schedule.itertuples()}
    return dict(transfers=transfers, windows=windows, litres=litres,
                recovery=report["summary"]["simulated_recovered_energy_kwh"])


def prepare(csv_bytes, case="A", trial=None):
    """Keep complete reports server-side. Publish the bundle only on success."""
    demo = pd.read_csv(BytesIO(csv_bytes))
    config = synthetic_demo_config()
    rescue = rescue_case(demo, case, trial)
    if not rescue["is_valid"]:
        error = rescue["errors"][0]
        fields = (error.get(k) for k in ("rule_id", "machine_id", "field", "message"))
        raise ScheduleError(" · ".join(str(v) for v in fields if v))
    reports = {"rescue": rescue}
    snapshots = {
        label: snapshot(rescue[key]["recovery"], rescue[key]["schedule"])
        for label, key in (("Baseline", "original"), ("Disrupted", "disrupted"),
                           ("Rescued", "rescued"))
    }
    for stage in snapshots.values():
        stage["case"] = "What-if" if trial else case
        stage["trial"] = trial
        stage["event"] = (rescue["disruption"] or {}).get("type")
    reports["demo"] = evaluate_heat_recovery(demo, config)
    snapshots["Original demo"] = snapshot(reports["demo"], demo)

    # Explicit in-memory fixtures with fixed simultaneous thermal starts.
    parallel = demo.copy()
    for field in ("planned_start_min", "earliest_start_min", "latest_start_min"):
        parallel[field] = 690
    parallel["flexible"] = False
    for name, pairs in (("Parallel demo", {("A", "C"), ("B", "D")}),
                        ("Cross demo", {("A", "D"), ("B", "C")})):
        reports[name] = evaluate_heat_recovery(parallel, dict(config, permitted_connections=pairs))
        snapshots[name] = snapshot(reports[name], parallel)
    return reports, snapshots
