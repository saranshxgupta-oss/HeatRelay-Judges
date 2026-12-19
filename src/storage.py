"""Opt-in synthetic mixed water buffer. Times in seconds, energy in kJ."""
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise, product
from math import exp, expm1, fsum, isfinite, prod
from numbers import Real

from .heat_recovery import evaluate_heat_recovery, _stream, SOURCES, CONSUMERS
from .schedule_optimizer import (
    _denied, _equivalent, _movement, _schedule, _starts, optimize_thermal_schedule,
)
from .thermal_engine import SPECIFIC_HEAT_KJ_PER_KG_K as CP


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _finite(*values):
    _require(all(isinstance(v, Real) and not isinstance(v, bool) and isfinite(v)
                 for v in values), "NONFINITE_OR_INVALID_NUMBER")


@dataclass(frozen=True)
class Tank:
    mass_kg: float
    minimum_c: float
    maximum_c: float
    ambient_c: float
    ua_kw_k: float
    charge_kw: float
    discharge_kw: float
    charge_eff: float
    discharge_eff: float
    loop_kg_s: float
    sources: frozenset
    sinks: frozenset
    resource: str

    @property
    def capacity_kj(self):
        return self.mass_kg * CP * (self.maximum_c - self.minimum_c)

    def validate(self):
        _finite(self.mass_kg, self.minimum_c, self.maximum_c, self.ambient_c,
                self.ua_kw_k, self.charge_kw, self.discharge_kw, self.charge_eff,
                self.discharge_eff, self.loop_kg_s)
        _require(20 <= self.minimum_c < self.maximum_c <= 85 and self.ua_kw_k >= 0
                 and min(self.mass_kg, self.charge_kw, self.discharge_kw, self.loop_kg_s) > 0
                 and 0 < self.charge_eff <= 1 and 0 < self.discharge_eff <= 1,
                 "INVALID_TANK")
        _finite(self.capacity_kj, self.loop_kg_s * CP)
        _require(self.capacity_kj > 0 and isinstance(self.sources, frozenset)
                 and self.sources <= SOURCES and isinstance(self.sinks, frozenset)
                 and self.sinks <= CONSUMERS and isinstance(self.resource, str)
                 and self.resource.strip() == self.resource != "", "INVALID_TANK_ROUTES")


def _coefficients(tank, seconds):
    _finite(seconds)
    _require(seconds > 0, "INVALID_DURATION")
    x = tank.ua_kw_k * seconds / (tank.mass_kg * CP)
    _finite(x)
    gain = seconds * (-expm1(-x) / x if x else 1)
    _require(gain > 0, "NUMERICAL_RANGE")
    return exp(-x), gain, -expm1(-x)


def advance(tank, energy_kj, seconds, *, charge_kw=0, discharge_kw=0):
    """One constant-rate step. Boundary rates are source draw and useful delivery."""
    tank.validate()
    _finite(energy_kj, charge_kw, discharge_kw)
    _require(0 <= energy_kj <= tank.capacity_kj, "INVALID_INVENTORY")
    _require(0 <= charge_kw <= tank.charge_kw and 0 <= discharge_kw <= tank.discharge_kw
             and not (charge_kw and discharge_kw), "INVALID_POWER")
    decay, gain, loss_fraction = _coefficients(tank, seconds)
    ambient = (tank.ambient_c - tank.minimum_c) * tank.mass_kg * CP
    net = charge_kw * tank.charge_eff - discharge_kw / tank.discharge_eff
    end = fsum([energy_kj * decay, ambient * loss_fraction, gain * net])
    _finite(end)
    if discharge_kw and _equivalent(end, 0):
        end = 0.0
    if end > tank.capacity_kj and _equivalent(end, tank.capacity_kj):
        end = tank.capacity_kj
    _require(0 <= end <= tank.capacity_kj, "CAPACITY_OR_RESERVE")
    drawn, useful = charge_kw * seconds, discharge_kw * seconds
    boundary = drawn * (1 - tank.charge_eff) + useful * (1 / tank.discharge_eff - 1)
    standing = (energy_kj - ambient) * loss_fraction + net * (seconds - gain)
    _finite(drawn, useful, boundary, standing)
    _require(_equivalent(energy_kj + drawn, fsum([end, useful, boundary, standing])),
             "ENERGY_BALANCE")
    return dict(start_kj=energy_kj, end_kj=end, source_kj=drawn, delivered_kj=useful,
                boundary_loss_kj=boundary, ambient_loss_kj=standing,
                start_c=tank.minimum_c + energy_kj / (tank.mass_kg * CP),
                end_c=tank.minimum_c + end / (tank.mass_kg * CP))


def _leg(tank, cfg, op, step, power):
    charging = op["role"] == "source"
    extreme = (max if charging else min)(step["start_c"], step["end_c"])
    delta = op["initial_temp_c"] - extreme if charging else extreme - op["initial_temp_c"]
    cmin = min(op["capacity"], tank.loop_kg_s * CP)
    # Conservatively check the larger duty on both exchanger sides.
    duty = power if charging else power / tank.discharge_eff
    flow_limit = cfg["max_mass_flow_kg_s"]
    _require(not flow_limit or max(op["flow"], tank.loop_kg_s) <= flow_limit, "FLOW")
    _finite(duty, cmin * delta, op["capacity"] * op["delta_temp_k"])
    _require(delta > 0 and duty <= min(cmin * (delta - cfg["min_approach_k"]),
                                      cfg["effectiveness"] * cmin * delta), "PINCH")
    _require(power <= op["capacity"] * op["delta_temp_k"]
             and duty <= (cfg["max_power_kw"] or duty), "STREAM_LIMIT")


def _dispatch(report, tank, powers, counts, budget):
    cfg = report["assumptions"]
    ops = [_stream(op) for op in report["theoretical_inventory"]["calculated_operations"]]
    times = sorted({t for op in ops for t in (op["start"], op["end"])})
    intervals = list(pairwise(times))
    eligible = tank.sources | tank.sinks

    def visit(index, energy, trace):
        if index == len(intervals):
            if energy == 0:
                counts["complete"] += 1
                yield trace
            else:
                counts["terminal_rejections"] += 1
            return
        a, b = intervals[index]
        seconds = (b - a) * 60
        busy = [r for r in report["allocations"] if r["start_min"] < b and r["end_min"] > a]
        occupied = {r[k] for r in busy for k in ("source_id", "consumer_id")}
        options = [(None, 0)]
        if not any(r["resource_id"] == tank.resource for r in busy):
            for op in sorted(ops, key=lambda x: x["machine_id"]):
                machine = op["machine_id"]
                if machine in occupied or machine not in eligible or a < op["start"] or b > op["end"]:
                    continue
                rates = set(powers)
                if op["role"] == "consumer" and energy:
                    decay, gain, _ = _coefficients(tank, seconds)
                    drain = energy * decay * tank.discharge_eff / gain
                    if drain > 0:
                        rates.add(drain)
                options.extend((op, rate) for rate in sorted(rates))
        for op, power in options:
            if op and op["role"] == "consumer" and not energy:
                continue
            counts["transitions"] += 1
            _require(counts["transitions"] <= budget, "TRANSITION_BUDGET")
            charging = op and op["role"] == "source"
            try:
                step = advance(tank, energy, seconds, charge_kw=power if charging else 0,
                               discharge_kw=0 if charging else power)
                if op:
                    _leg(tank, cfg, op, step, power)
            except ValueError as error:
                if str(error) not in {"INVALID_POWER", "CAPACITY_OR_RESERVE", "FLOW",
                                      "PINCH", "STREAM_LIMIT"}:
                    raise
                counts[str(error)] += 1
                continue
            step.update(start_min=a, end_min=b, machine=op and op["machine_id"], power_kw=power)
            yield from visit(index + 1, step["end_kj"], trace + [step])

    yield from visit(0, 0.0, [])


def _audit_winner(tank, report, trace):
    """Attribute mixed withdrawals proportionally and reconcile machine budgets."""
    inventory = Counter()
    used = Counter()
    for row in report["allocations"]:
        for field in ("source_id", "consumer_id"):
            used[row[field]] += row["recovered_energy_kj"]
    for step in trace:
        machine = step["machine"]
        before = step["start_kj"]
        _require(_equivalent(fsum(inventory.values()), before), "PROVENANCE")
        if step["source_kj"]:
            duration = 60 * (step["end_min"] - step["start_min"])
            decay, gain, _ = _coefficients(tank, duration)
            for key in inventory:
                inventory[key] *= decay
            inventory[machine] += gain * step["power_kw"] * tank.charge_eff
            used[machine] += step["source_kj"]
        elif before:
            delivered = step["delivered_kj"]
            step["delivered_by_source_kj"] = {
                key: delivered * (value / before) for key, value in inventory.items()}
            for key in inventory:
                inventory[key] *= step["end_kj"] / before
            if delivered:
                used[machine] += delivered
                _require(_equivalent(fsum(step["delivered_by_source_kj"].values()), delivered),
                         "DELIVERY_BALANCE")
        _require(_equivalent(fsum(inventory.values()), step["end_kj"]), "INVENTORY_BALANCE")
        step["inventory_by_source_kj"] = dict(inventory)
    for op in report["theoretical_inventory"]["calculated_operations"]:
        value = used[op["machine_id"]]
        limit = op["thermal_energy_kj"]
        _require(value <= limit or _equivalent(value, limit), "MACHINE_BUDGET")


def optimize_storage(df, config, tank=None, *, powers_kw=(), step_min=5,
                     max_candidates=10000, max_transitions=100000):
    """Enumerate M7 starts and residual storage dispatch. None returns M7 unchanged."""
    if tank is None:
        return optimize_thermal_schedule(df, config, step_min, max_candidates)
    counts = Counter()
    baseline = evaluate_heat_recovery(df, config)
    failure = dict(is_valid=False, errors=baseline["errors"], warnings=baseline["warnings"],
                   search=counts, optimized_schedule=None)
    if not baseline["is_valid"]:
        return failure
    try:
        _require(isinstance(tank, Tank), "INVALID_TANK")
        tank.validate()
        _require(tank.ambient_c == tank.minimum_c, "AMBIENT_MUST_EQUAL_EMPTY_REFERENCE")
        _require(all(type(v) is int and v > 0 for v in (step_min, max_candidates, max_transitions)),
                 "INVALID_SEARCH")
        _require(isinstance(powers_kw, (list, tuple)) and powers_kw, "EMPTY_POWER_GRID")
        _finite(*powers_kw)
        _require(min(powers_kw) > 0, "INVALID_POWER_GRID")
        cfg = baseline["assumptions"]
        permitted = set(cfg["permitted_connections"]) & set(cfg["hygiene_compatible_pairs"])
        _require(set(product(tank.sources, tank.sinks)) <= permitted, "UNAUTHORIZED_MIX")
        ops = sorted(baseline["theoretical_inventory"]["calculated_operations"],
                     key=lambda x: x["machine_id"])
        original = tuple(op["planned_start_min"] for op in ops)
        _require(not any(_denied(op, t, cfg) for op, t in zip(ops, original)), "EARLY_START")
        axes = [_starts(op, step_min) for op in ops]
        _require(prod(map(len, axes)) <= max_candidates, "SCHEDULE_BUDGET")
        winners = []
        for starts in product(*axes):
            if any(_denied(op, t, cfg) for op, t in zip(ops, starts)):
                counts["early"] += 1
                continue
            counts["schedules"] += 1
            schedule = _schedule(df, ops, starts)
            direct = evaluate_heat_recovery(schedule, config)
            _require(direct["is_valid"], "INVALID_DIRECT_REPORT")
            summary = direct["summary"]
            for trace in _dispatch(direct, tank, powers_kw, counts, max_transitions):
                totals = {k: fsum(s[k] for s in trace) for k in
                          ("source_kj", "delivered_kj", "boundary_loss_kj", "ambient_loss_kj")}
                _require(_equivalent(totals["source_kj"], fsum(totals[k] for k in totals
                          if k != "source_kj")), "HORIZON_BALANCE")
                total = summary["simulated_recovered_energy_kj"] + totals["delivered_kj"]
                _finite(total)
                winners.append((total, _movement(original, starts), totals["source_kj"],
                                starts, trace, totals))
        peak = max(w[0] for w in winners)
        total, _, _, starts, trace, totals = min(
            (w for w in winners if _equivalent(w[0], peak)), key=lambda w: w[1:3])
        schedule = _schedule(df, ops, starts)
        direct = evaluate_heat_recovery(schedule, config)
        _require(direct["is_valid"], "REPLAY")
        _audit_winner(tank, direct, trace)
        return dict(is_valid=True, classification="synthetic storage comparison", errors=[],
                    warnings=baseline["warnings"], optimized_schedule=schedule, search=counts,
                    direct=direct, ledger=trace,
                    storage=totals, useful_recovery_kj=total, useful_recovery_kwh=total / 3600)
    except (ValueError, ArithmeticError, TypeError) as error:
        failure["errors"] = [dict(rule_id="STORAGE", message=str(error))]
        return failure
