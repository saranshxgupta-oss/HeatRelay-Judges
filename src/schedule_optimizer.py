"""Exhaustive synthetic thermal-window search with fixed production starts."""

from itertools import product
from math import isclose, isfinite, prod
from numbers import Integral

from .heat_recovery import evaluate_heat_recovery


def _starts(op, step):
    original = op["planned_start_min"]
    if not op["flexible"]:
        return [original]
    low, high = op["earliest_start_min"], op["latest_start_min"]
    return sorted({original, high, *range(low, high + 1, step)})


def _denied(op, start, settings):
    if start >= op["operation_start_min"]:
        return None
    if op["role"] == "source":
        if op["machine_id"] not in settings["early_source_allowed"]:
            return "SOURCE_NOT_YET_AVAILABLE"
    elif op["machine_id"] not in settings["preheating_allowed"]:
        return "PREHEATING_UNAUTHORIZED"
    return None


def _schedule(df, ops, starts):
    frame = df.copy(deep=True)
    replacements = {op["machine_id"]: start for op, start in zip(ops, starts)
                    if start != op["planned_start_min"]}
    if replacements:
        # Replace the column to support validated numeric strings and narrow dtypes.
        frame["planned_start_min"] = [
            replacements.get(machine, old)
            for machine, old in zip(df.machine_id, df.planned_start_min)
        ]
    return frame


def _energy(report):
    return report["summary"]["simulated_recovered_energy_kj"]


def _equivalent(energy, peak):
    return isclose(energy, peak, rel_tol=1e-12, abs_tol=1e-9)


def _movement(original, starts):
    return (sum(abs(a - b) for a, b in zip(original, starts)),
            sum(a != b for a, b in zip(original, starts)), starts)


def _connections(report, machine):
    return [{key: pair[key] for key in (
        "source_id", "consumer_id", "overlap_minutes", "feasible",
        "rejection_reasons", "allocated_energy_kj", "conflicts",
    )} for pair in report["candidates"]
            if machine in (pair["source_id"], pair["consumer_id"])]


def _recommendations(ops, starts, baseline, winner):
    changes = []
    for op, start in zip(ops, starts):
        machine, old = op["machine_id"], op["planned_start_min"]
        if start == old:
            continue
        changes.append({
            "machine_id": machine, "original_start_min": old,
            "recommended_start_min": start, "movement_min": start - old,
            "original_connections": _connections(baseline, machine),
            "resulting_connections": _connections(winner, machine),
            "constraints_satisfied": True,
            "permitted_bounds_min": [op["earliest_start_min"], op["latest_start_min"]],
            "reason": "Part of the least-movement schedule within tolerance of peak "
                      "simulated recovery. Improvement applies to the whole schedule.",
        })
    return changes


def optimize_thermal_schedule(df, config, step_min=5, max_candidates=10_000):
    """Search only planned thermal starts. Search counts include the original once.

    Return independent schedule DataFrames on success. A failed search has no
    optimized schedule. The limit applies before filtering early starts.
    """
    search = {"step_min": step_min, "max_candidates": max_candidates,
              "candidate_count": 0, "evaluated_count": 0, "rejected_count": 0}
    result = {
        "is_valid": False, "classification": "simulated", "errors": [], "warnings": [],
        "original_schedule": None, "optimized_schedule": None,
        "original_summary": None, "optimized_summary": None, "comparison": None,
        "recommendations": [], "search": search,
    }
    for name, value in (("step_min", step_min), ("max_candidates", max_candidates)):
        if isinstance(value, bool) or not isinstance(value, Integral) or value <= 0:
            result["errors"].append({"rule_id": "OPT_CONFIG",
                                     "message": f"{name} must be a positive integer."})
    if result["errors"]:
        return result

    baseline = evaluate_heat_recovery(df, config)
    result["warnings"] = baseline["warnings"]
    if not baseline["is_valid"]:
        result["errors"] = baseline["errors"]
        return result
    ops = sorted(baseline["theoretical_inventory"]["calculated_operations"],
                 key=lambda op: op["machine_id"])
    settings = baseline["assumptions"]
    original = tuple(op["planned_start_min"] for op in ops)
    for op, start in zip(ops, original):
        reason = _denied(op, start, settings)
        if reason:
            result["errors"].append({"rule_id": reason, "machine_id": op["machine_id"],
                                     "message": "Original thermal start lacks permission."})
    if result["errors"]:
        return result

    result.update(original_schedule=df.copy(deep=True), original_summary=baseline["summary"])
    axes = [_starts(op, int(step_min)) for op in ops]
    size = prod(map(len, axes))
    search["candidate_count"] = size
    if size > max_candidates:
        result["errors"].append({"rule_id": "OPT_LIMIT",
                                 "message": f"{size} schedules exceed the limit of {max_candidates}."})
        return result

    permitted = [[start for start in axis if not _denied(op, start, settings)]
                 for op, axis in zip(ops, axes)]
    search["rejected_count"] = size - prod(map(len, permitted))
    scores = []
    for starts in product(*permitted):
        report = baseline if starts == original else evaluate_heat_recovery(
            _schedule(df, ops, starts), config)
        if not report["is_valid"]:
            # An evaluator failure cannot establish a complete optimum.
            result["errors"] = report["errors"]
            return result
        search["evaluated_count"] += 1
        scores.append((_energy(report), starts))

    # Compare to a single global maximum to avoid chained approximate ties.
    peak = max(score for score, _ in scores)
    movement, changed, starts = min(_movement(original, starts)
                                    for score, starts in scores if _equivalent(score, peak))
    optimized = _schedule(df, ops, starts)
    # Replay only a changed winner for diagnostics, keeping the score table compact.
    winner = evaluate_heat_recovery(optimized, config) if changed else baseline
    if not winner["is_valid"]:
        result["errors"] = winner["errors"]
        return result
    base = _energy(baseline)
    gain = _energy(winner) - base
    percent = gain / base * 100 if base else None
    if percent is not None and not isfinite(percent):
        percent = None
    result.update(
        is_valid=True, optimized_schedule=optimized, optimized_summary=winner["summary"],
        recommendations=_recommendations(ops, starts, baseline, winner),
        comparison={"improvement_kj": gain, "improvement_kwh": gain / 3600,
                    "relative_improvement_pct": percent, "changed_count": changed,
                    "total_absolute_shift_min": movement},
    )
    return result
