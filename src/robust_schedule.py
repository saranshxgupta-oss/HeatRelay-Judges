"""Finite-scenario comparisons in kJ. No operational recommendation or ML input."""

from dataclasses import dataclass
from hashlib import sha256
from itertools import product
import json
from math import fsum, isfinite, prod
from numbers import Integral, Real
from statistics import median

from . import schedule_optimizer as m7
from .disruption_scenarios import checked_events, realize
from .heat_recovery import evaluate_heat_recovery
from .heat_rescue import evaluate_heat_rescue


@dataclass(frozen=True)
class PolicyLock:
    """Immutable starts and provenance, independent of mutable result tables."""

    fixture_id: str
    design_id: str
    step_min: int
    choices: tuple
    digest: str


def _canonical(value):
    if isinstance(value, dict):
        # Shared exchangers are keyed by (source, consumer) pairs in M5.
        return {json.dumps(k) if isinstance(k, tuple) else k: _canonical(v)
                for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(_canonical(v) for v in value)
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        return float(value)
    return value


def _digest(*values):
    payload = json.dumps(_canonical(values), sort_keys=True, allow_nan=False)
    return sha256(payload.encode()).hexdigest()


def _lock(fixture, design, step, choices):
    return PolicyLock(fixture, design, step, choices, _digest(fixture, design, step, choices))


def _positive_int(value, field):
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 1:
        raise ValueError(f"{field} must be a positive whole number")
    return int(value)


def _grid(frame, config, step, count, limit, max_cells):
    base = evaluate_heat_recovery(frame, config)
    if not base["is_valid"]:
        raise ValueError(base["errors"])
    ops = sorted(base["theoretical_inventory"]["calculated_operations"],
                 key=lambda op: op["machine_id"])
    original = tuple(op["planned_start_min"] for op in ops)
    for op, start in zip(ops, original):
        reason = m7._denied(op, start, base["assumptions"])
        if reason:
            raise ValueError(reason)
    axes = [m7._starts(op, step) for op in ops]
    size = prod(map(len, axes))
    if limit > 10_000:
        raise ValueError("Candidate limit exceeds M7 default ceiling of 10000")
    if size > limit:
        raise ValueError(f"OPT_LIMIT: {size} raw plans exceed {limit}")
    if size * count > max_cells:
        raise ValueError(f"CELL_LIMIT: {size * count} raw cells exceed {max_cells}")
    permitted = [[t for t in axis if not m7._denied(op, t, base["assumptions"])]
                 for op, axis in zip(ops, axes)]
    denied = [(op["machine_id"], t, reason) for op, axis in zip(ops, axes) for t in axis
              if (reason := m7._denied(op, t, base["assumptions"]))]
    return ops, original, size, list(product(*permitted)), base["warnings"], denied


def _cell(plan, config, ops, starts, name, event):
    actual = {op["machine_id"]: dict(op, planned_start_min=t) for op, t in zip(ops, starts)}
    try:
        stage = realize(plan, config, actual, event)
        energy = m7._energy(stage["recovery"])
        if not isfinite(energy) or energy < 0:
            raise ValueError("Invalid allocated energy")
        return stage, energy
    except (TypeError, ValueError, KeyError, ArithmeticError) as exc:
        raise ValueError(f"Plan {starts}, scenario {name}: {exc}") from exc


def _best(pool, values, maximize=True):
    optimum = (max if maximize else min)(values[x] for x in pool)
    return [x for x in pool if m7._equivalent(values[x], optimum)]


def rank_plans(matrix, original, nominal_loss_limit=None):
    """Rows are start tuples. Columns are scenario IDs. No external weighting."""
    if original not in matrix or "nominal" not in matrix[original]:
        raise ValueError("Missing original plan or nominal column")
    if nominal_loss_limit is not None and (
        isinstance(nominal_loss_limit, bool) or not isinstance(nominal_loss_limit, Real)
        or not 0 <= nominal_loss_limit <= 1
    ):
        raise ValueError("Nominal loss limit must be a fraction from zero to one")
    columns = sorted(matrix[original])
    for plan, row in matrix.items():
        if len(plan) != len(original) or sorted(row) != columns or any(
                isinstance(v, bool) or not isinstance(v, Real) or not isfinite(v) or v < 0
                for v in row.values()):
            raise ValueError("Invalid or incomplete energy matrix")
    oracle = {s: max(row[s] for row in matrix.values()) for s in columns}
    nominal = {x: row["nominal"] for x, row in matrix.items()}
    means = {x: fsum(row[s] for s in columns) / len(columns) for x, row in matrix.items()}
    floors = {x: min(row.values()) for x, row in matrix.items()}
    regrets = {x: max(oracle[s] - row[s] for s in columns) for x, row in matrix.items()}

    def movement(x):
        return m7._movement(original, x)

    deterministic = min(_best(matrix, nominal), key=movement)
    threshold = nominal[deterministic] * (0 if nominal_loss_limit is None else 1 - nominal_loss_limit)
    feasible = [x for x in matrix if nominal[x] >= threshold
                or m7._equivalent(nominal[x], threshold)]

    def select(values, maximize=True):
        if len(columns) == 1:
            return deterministic
        tied = _best(feasible, values, maximize)
        return min(_best(tied, nominal), key=movement)

    return dict(original=original, deterministic=deterministic, mean=select(means),
                maximin=select(floors), minimax_regret=select(regrets, False))


def _metrics(row, oracle, reference, original, starts):
    regret = {s: oracle[s] - value for s, value in row.items()}
    delta = {s: value - reference[s] for s, value in row.items()}
    outcomes = {s: "tie" if m7._equivalent(value, reference[s]) else
                ("win" if value > reference[s] else "loss") for s, value in row.items()}
    movement, changed, _ = m7._movement(original, starts)
    worst, floor = max(regret.values()), min(row.values())
    return dict(energy_kj=dict(row), regret_kj=regret, paired_delta_kj=delta,
                outcomes=outcomes, mean_kj=fsum(row.values()) / len(row),
                mean_delta_kj=fsum(delta.values()) / len(delta),
                median_delta_kj=median(delta.values()),
                counts={k: list(outcomes.values()).count(k) for k in ("win", "tie", "loss")},
                minimum_kj=floor, max_regret_kj=worst,
                worst_regret_events=[k for k in regret if regret[k] == worst],
                minimum_events=[k for k in row if row[k] == floor],
                movement_min=movement, changed_count=changed,
                nominal_sacrifice_kj=(reference["nominal"] - row["nominal"]
                                      if "nominal" in row else None))


def compare_schedules(frame, config, events, *, step_min=5, max_candidates=10_000,
                      max_cells=1000, nominal_loss_limit=None, locked=None):
    """Select on design events or score previously locked plans without selection.

    Scenario IDs map to M8 event dictionaries. Only the design needs nominal=None.
    The same fixture and grid are required for evaluation. No partial results.
    """
    try:
        return _compare(frame, config, events, step_min, max_candidates,
                        max_cells, nominal_loss_limit, locked)
    except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError) as exc:
        return dict(is_valid=False, errors=[dict(rule_id="ROBUST_INVALID", message=str(exc))],
                    warnings=[], comparison_only=True)


def _compare(frame, config, events, step, limit, budget, loss_limit, locked):
    step = _positive_int(step, "step_min")
    limit = _positive_int(limit, "max_candidates")
    budget = _positive_int(budget, "max_cells")
    events = checked_events(events, design=locked is None)
    ops, original, size, plans, warnings, denied = _grid(frame, config, step, len(events), limit, budget)
    fixture = _digest("grid-v1", ops, config, step)
    mode = "design" if locked is None else "evaluation"
    if locked is not None:
        if (loss_limit is not None or not isinstance(locked, PolicyLock)
                or locked != _lock(fixture, locked.design_id, step, locked.choices)
                or any(x not in plans for _, x in locked.choices)):
            raise ValueError("Incompatible policy lock, fixture, grid or budget override")

    matrix, diagnostics, zero_reasons = {}, {}, {}
    for starts in plans:
        plan = m7._schedule(frame, ops, starts)
        row, counts = {}, {}
        for name, event in events.items():
            stage, row[name] = _cell(plan, config, ops, starts, name, event)
            report = stage["recovery"]
            if row[name] == 0:
                zero_reasons.setdefault(starts, {})[name] = [
                    (c["source_id"], c["consumer_id"], c["rejection_reasons"], c["conflicts"])
                    for c in report["candidates"]]
            counts[name] = sum(bool(c["rejection_reasons"]) for c in report["candidates"])
            for warning in report["warnings"]:
                if warning not in warnings:
                    warnings.append(warning)
        matrix[starts], diagnostics[starts] = row, counts

    if locked is None:
        selected = rank_plans(matrix, original, loss_limit)
        if len(events) == 1:
            direct = m7.optimize_thermal_schedule(frame, config, step, limit)
            if not direct["is_valid"]:
                raise ValueError(direct["errors"])
            winner = tuple(direct["optimized_schedule"].sort_values("machine_id").planned_start_min)
            if selected["deterministic"] != winner:
                raise ValueError("Nominal parity failure")
            selected.update({k: winner for k in selected if k != "original"})
        identity = _digest("minimax-v1", fixture, events, loss_limit)
        locked = _lock(fixture, identity, step, tuple(sorted(selected.items())))
    else:
        selected = dict(locked.choices)

    oracle = {name: max(row[name] for row in matrix.values()) for name in events}
    replays = {}
    for starts in sorted(set(selected.values())):
        plan = m7._schedule(frame, ops, starts)
        stages = {}
        for name, event in events.items():
            stage, score = _cell(plan, config, ops, starts, name, event)
            if not m7._equivalent(score, matrix[starts][name]):
                raise ValueError(f"Replay mismatch for {starts}, {name}")
            stages[name] = stage
        replays[starts] = dict(plan=plan, stages=stages)

    reference = matrix[selected["deterministic"]]
    metrics = {k: _metrics(matrix[x], oracle, reference, original, x) for k, x in selected.items()}
    det, robust = metrics["deterministic"], metrics["minimax_regret"]
    contrast = dict(max_regret_reduction_kj=det["max_regret_kj"] - robust["max_regret_kj"],
                    minimum_energy_change_kj=robust["minimum_kj"] - det["minimum_kj"],
                    regret_tie=m7._equivalent(det["max_regret_kj"], robust["max_regret_kj"]))
    return dict(is_valid=True, errors=[], warnings=warnings, comparison_only=True,
                minimax_vs_deterministic=contrast,
                scope="synthetic static comparison", mode=mode, lock=locked, events=events,
                scenario_id=_digest(locked.digest, events), nominal_loss_limit=loss_limit,
                machines=tuple(op["machine_id"] for op in ops), matrix_kj=matrix,
                rejected_starts=denied, zero_reasons=zero_reasons,
                rejected_pair_counts=diagnostics, oracle_kj=oracle, metrics=metrics,
                replays=replays, search=dict(raw_plans=size, permitted_plans=len(plans),
                rejected_plans=size - len(plans), cells=len(plans) * len(events),
                replay_cells=len(replays) * len(events)))


def compare_rescue(frame, config, locked, event, decision_time_min, *, max_candidates=10_000):
    """Post-revelation comparison only. Recompute and verify the disrupted cell."""
    try:
        if not isinstance(locked, PolicyLock) or decision_time_min is None:
            raise ValueError("Require a policy lock and an explicit decision time")
        events = {"nominal" if event is None else "observed": event}
        checked_events(events, design=False)
        limit = _positive_int(max_candidates, "max_candidates")
        step = _positive_int(locked.step_min, "step_min")
        ops, _, _, plans, warnings, _ = _grid(frame, config, step, 1, limit, limit)
        fixture = _digest("grid-v1", ops, config, step)
        if locked != _lock(fixture, locked.design_id, step, locked.choices):
            raise ValueError("Policy lock mismatch")
        reports = {}
        for starts in sorted(set(dict(locked.choices).values())):
            if starts not in plans:
                raise ValueError("Locked starts outside permitted grid")
            plan = m7._schedule(frame, ops, starts)
            stage, expected = _cell(plan, config, ops, starts, "observed", event)
            report = evaluate_heat_rescue(plan, config, event, decision_time_min=decision_time_min,
                                          step_min=step, max_candidates=limit)
            if not report["is_valid"]:
                raise ValueError(f"Unsupported rescue for {starts}: {report['errors']}")
            disrupted = report["disrupted"]["recovery"]
            if (not m7._equivalent(expected, m7._energy(disrupted))
                    or stage["recovery"]["allocations"] != disrupted["allocations"]):
                raise ValueError("Disrupted recovery mismatch")
            reports[starts] = report
            for warning in report["warnings"]:
                if warning not in warnings:
                    warnings.append(warning)
        return dict(is_valid=True, comparison_only=True, errors=[], warnings=warnings,
                    decision_time_min=decision_time_min, lock=locked, reports=reports)
    except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
        return dict(is_valid=False, comparison_only=True, warnings=[],
                    errors=[dict(rule_id="RECOURSE_INVALID", message=str(exc))])
