"""Simulation-based decision support for a single synthetic disruption."""

from copy import deepcopy
from math import isfinite
from numbers import Integral, Real

from .heat_recovery import evaluate_heat_recovery
from .schedule_optimizer import _denied, _equivalent, _starts, optimize_thermal_schedule


def _positive(value):
    if (isinstance(value, bool) or not isinstance(value, Real)
            or not isfinite(value) or value <= 0):
        raise ValueError("Expected a finite positive magnitude.")
    return float(value)


def _set(frame, machine, **fields):
    for field, value in fields.items():
        frame[field] = frame[field].astype(object)
        frame.loc[frame.machine_id == machine, field] = value


def _lock(frame, machine, start):
    _set(frame, machine, planned_start_min=start, earliest_start_min=start,
         latest_start_min=start, flexible=False)


def _apply(frame, cfg, ops, event):
    if event is None:
        return
    if not isinstance(event, dict):
        raise ValueError("Expected one event dictionary or None.")
    kind = event.get("type")
    schemas = {
        "source_delay": {"machine_id", "delay_min"},
        "consumer_delay": {"machine_id", "delay_min"},
        "source_volume_reduction": {"machine_id", "reduction_l"},
        "source_temperature_reduction": {"machine_id", "reduction_c"},
        "connection_outage": {"source_id", "consumer_id"},
        "power_derating": {"max_power_kw"},
    }
    if kind not in schemas or set(event) != schemas[kind] | {"type"}:
        raise ValueError("Unknown disruption or incorrect event fields.")
    if kind == "connection_outage":
        pair = event["source_id"], event["consumer_id"]
        if not all(m in ops for m in pair) or pair not in cfg.get("permitted_connections", ()):
            raise ValueError("Expected a permitted connection present in the schedule.")
        cfg["permitted_connections"] = set(cfg["permitted_connections"]) - {pair}
        return
    if kind == "power_derating":
        cap = _positive(event["max_power_kw"])
        if cfg.get("max_power_kw") is not None and cap >= cfg["max_power_kw"]:
            raise ValueError("Derating must lower the existing power cap.")
        cfg["max_power_kw"] = cap
        return

    machine = event["machine_id"]
    role = "consumer" if kind == "consumer_delay" else "source"
    if machine not in ops or ops[machine]["role"] != role:
        raise ValueError(f"Expected a scheduled {role} machine.")
    op = ops[machine]
    if kind.endswith("_delay"):
        delay = event["delay_min"]
        if isinstance(delay, bool) or not isinstance(delay, Integral) or not 0 < delay < 1440:
            raise ValueError("Expected a positive whole-minute delay under one day.")
        _lock(frame, machine, op["planned_start_min"] + int(delay))
    else:
        field, key = (("water_volume_l", "reduction_l") if kind == "source_volume_reduction"
                      else ("initial_temp_c", "reduction_c"))
        value = op[field] - _positive(event[key])
        if value >= op[field]:
            raise ValueError("Reduction is below numerical resolution.")
        _set(frame, machine, **{field: value})


def _difference(high, low):
    return 0.0 if _equivalent(high, low) else max(0.0, high - low)


def _account(original, disrupted, rescued):
    loss = _difference(original, disrupted)
    gain = _difference(rescued, disrupted)
    restored = min(loss, gain)
    remaining = _difference(loss, restored)
    extra = _difference(gain, loss)
    if not loss:
        status = "NO_RECOVERY_LOSS"
    elif not restored:
        status = "NO_FEASIBLE_RESCUE"
    elif remaining:
        status = "PARTIAL_RESCUE"
    else:
        status = "FULL_RESCUE"
    values = dict(original=original, disrupted=disrupted, rescued=rescued,
                  lost_energy=loss, intervention_gain=gain, rescued_energy=restored,
                  remaining_loss=remaining, additional_opportunity=extra)
    return status, {**{k: {"kj": v, "kwh": v / 3600} for k, v in values.items()},
                    "rescue_percentage": 100 * (restored / loss) if loss else None}


def _restrict(frame, ops, settings, decision, step):
    """Constrain only the search copy. The disrupted schedule stays observable."""
    rejected = []
    for op in ops:
        machine, start = op["machine_id"], op["planned_start_min"]
        if decision is not None:
            if start < decision < start + op["window_duration_min"]:
                raise ValueError("Mid-window decisions are unsupported.")
            if start <= decision:
                _lock(frame, machine, start)
                if op["flexible"]:
                    rejected.append(dict(machine_id=machine, reason="ALREADY_STARTED",
                                         locked_start_min=start))
                continue
            if op["earliest_start_min"] <= decision:
                _set(frame, machine, earliest_start_min=decision + 1)
                rejected.append(dict(machine_id=machine, reason="DECISION_TIME",
                                     excluded_through_min=decision))
                op = {**op, "earliest_start_min": decision + 1}
        if isinstance(step, Integral) and step > 0:
            for candidate in _starts(op, int(step)):
                reason = _denied(op, candidate, settings)
                if reason:
                    rejected.append(dict(machine_id=machine, start_min=candidate, reason=reason))
    return rejected


def _pair_changes(reports):
    changes = []
    for before, during, after in zip(*(r["candidates"] for r in reports)):
        a, b, c = [p["allocated_energy_kj"] for p in (before, during, after)]
        if _equivalent(a, b) and _equivalent(b, c):
            continue
        old, new = during["overlap_minutes"], after["overlap_minutes"]
        changes.append({
            "source_id": before["source_id"], "consumer_id": before["consumer_id"],
            "original_allocated_kj": a, "disrupted_allocated_kj": b, "rescued_allocated_kj": c,
            "original_overlap_min": before["overlap_minutes"], "disrupted_overlap_min": old,
            "resulting_overlap_min": new, "restored_overlap_min": min(
                max(0, new - old), max(0, before["overlap_minutes"] - old)),
        })
    return changes


def evaluate_heat_rescue(df, config, disruption=None, *, decision_time_min=None,
                         step_min=5, max_candidates=10_000):
    """Compare the supplied reference, disrupted baseline and permitted intervention."""
    out = {
        "is_valid": False, "classification": "INVALID_DISRUPTION",
        "scope": "simulation-based decision support", "disruption": deepcopy(disruption),
        "decision_time_min": decision_time_min, "errors": [], "warnings": [],
        "energy": None, "recommendations": [], "pair_changes": [], "search": None,
        "rejected_alternatives": [],
        "limitations": ["Synthetic physical assumptions and greedy allocation.",
                        "One event per scenario. No mid-window decisions.",
                        "Schedule-level comparisons only. Industrial savings unverified."],
    }

    def evaluate(stage, frame, cfg):
        report = evaluate_heat_recovery(frame, cfg)
        for warning in report["warnings"]:
            if warning not in out["warnings"]:
                out["warnings"].append(warning)
        if not report["is_valid"]:
            out["errors"] = report["errors"]
            return None
        out[stage] = dict(schedule=frame.copy(deep=True), config=deepcopy(cfg), recovery=report)
        return report

    original = evaluate("original", df, config)
    if original is None:
        return out
    ops = {op["machine_id"]: op for op in original["theoretical_inventory"]["calculated_operations"]}
    for op in ops.values():
        reason = _denied(op, op["planned_start_min"], original["assumptions"])
        if reason:
            out["errors"].append(dict(rule_id=reason, machine_id=op["machine_id"],
                                      message="Unauthorized reference start."))
            return out

    frame, cfg = df.copy(deep=True), deepcopy(config)
    try:
        if decision_time_min is not None:
            if (isinstance(decision_time_min, bool) or not isinstance(decision_time_min, Integral)
                    or not 0 <= decision_time_min < 1440):
                raise ValueError("Decision time must be a whole minute from 0 through 1439.")
            decision_time_min = int(decision_time_min)
        _apply(frame, cfg, ops, disruption)
        disrupted = evaluate("disrupted", frame, cfg)
        if disrupted is None:
            return out
        search_frame = frame.copy(deep=True)
        out["rejected_alternatives"] = _restrict(
            search_frame, disrupted["theoretical_inventory"]["calculated_operations"],
            disrupted["assumptions"], decision_time_min, step_min)
        if disruption and disruption["type"] in ("source_delay", "consumer_delay"):
            machine = disruption["machine_id"]
            start = ops[machine]["planned_start_min"]
            out["rejected_alternatives"].append({
                "machine_id": machine, "start_min": start, "reason": "DISRUPTION_LOCK",
                "locked_start_min": start + int(disruption["delay_min"]),
            })
    except (ValueError, TypeError, OverflowError) as exc:
        out["errors"] = [{"rule_id": "INVALID_DISRUPTION", "message": str(exc)}]
        return out

    result = optimize_thermal_schedule(search_frame, cfg, step_min, max_candidates)
    out["search"] = result["search"]
    if not result["is_valid"]:
        out.update(classification=None, errors=result["errors"])
        return out

    # Replay selected starts on the disrupted records without persisting search-only bounds.
    final = frame.copy(deep=True)
    final["planned_start_min"] = result["optimized_schedule"]["planned_start_min"]
    rescued = evaluate("rescued", final, cfg)
    if rescued is None:
        out["classification"] = None
        return out
    reports = original, disrupted, rescued
    status, energy = _account(*(r["summary"]["simulated_recovered_energy_kj"] for r in reports))
    out.update(is_valid=True, classification=status, energy=energy,
               recommendations=result["recommendations"], pair_changes=_pair_changes(reports))
    for pair in rescued["candidates"]:
        if pair["rejection_reasons"] or pair["conflicts"]:
            out["rejected_alternatives"].append({
                "source_id": pair["source_id"], "consumer_id": pair["consumer_id"],
                "reasons": pair["rejection_reasons"], "conflicts": pair["conflicts"],
            })
    return out
