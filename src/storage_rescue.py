"""Synthetic A–D storage study. No industrial inputs or actuator interface."""
from dataclasses import dataclass, replace
from math import fsum

from .heat_recovery import evaluate_heat_recovery, synthetic_demo_config, _stream
from .impact_assessment import GAS, ELECTRIC, indian_grid_config, assess_thermal_energy
from .storage import (Tank, advance, _coefficients, _equivalent, _finite, _leg,
                      _require, _audit_winner, _denied)

POWERS = (0, 5, 10)
STARTS = tuple(range(690, 751, 15))
DESIGN = ((690, 12), (720, 6))


@dataclass(frozen=True)
class Study:
    tank: Tank
    source: dict
    sink: dict
    direct: dict


def prepare(frame, ua):
    pair = frame.loc[frame.machine_id.isin(["A", "D"])].copy()
    pair.loc[pair.machine_id == "D", ["earliest_start_min", "latest_start_min",
                                      "flexible"]] = [690, 750, True]
    direct = evaluate_heat_recovery(pair, synthetic_demo_config())
    _require(direct["is_valid"] and not direct["allocations"], "INVALID_FIXTURE")
    ops = sorted(direct["theoretical_inventory"]["calculated_operations"],
                 key=lambda op: op["machine_id"])
    _require([o["machine_id"] for o in ops] == ["A", "D"], "EXPECTED_A_D")
    a, d = map(_stream, ops)
    _require((a["start"], a["end"], d["start"], d["end"]) == (600, 630, 690, 720)
             and not any(_denied(op, op["start"], direct["assumptions"]) for op in (a, d)),
             "UNAUTHORIZED_WINDOW")
    tank = Tank(1000, 40, 60, 40, ua, 10, 12, .8, .9, 1,
                frozenset("A"), frozenset("D"), "buffer")
    tank.validate()
    return Study(tank, a, d, direct)


def _step(tank, energy, start, end, machine=None, power=0):
    row = advance(tank, energy, (end-start)*60, charge_kw=power if machine == "A" else 0,
                  discharge_kw=power if machine == "D" else 0)
    return dict(row, start_min=start, end_min=end, machine=machine if power else None,
                power_kw=power)


def _candidate(study, prefix, start, cap):
    tank = replace(study.tank, discharge_kw=cap)
    idle = _step(tank, prefix["end_kj"], 630, start)
    decay, gain, _ = _coefficients(tank, 1800)
    rate = idle["end_kj"] * decay * tank.discharge_eff / gain
    if rate > cap:
        return dict(start=start, reason="DISCHARGE_LIMIT", required_kw=rate)
    if rate:
        try:
            _leg(tank, study.direct["assumptions"], study.sink,
                 dict(start_c=idle["end_c"], end_c=tank.minimum_c), rate)
        except ValueError as exc:
            if str(exc) not in {"FLOW", "PINCH", "STREAM_LIMIT"}:
                raise
            return dict(start=start, reason=str(exc), required_kw=rate)
    delivery = _step(tank, idle["end_kj"], start, start+30, "D", rate)
    trace = [prefix.copy(), idle, delivery]
    if start < 750:
        trace.append(_step(tank, delivery["end_kj"], start+30, 780))
    _audit_winner(tank, study.direct, trace)
    losses = fsum(s["ambient_loss_kj"] + s["boundary_loss_kj"] for s in trace)
    useful = delivery["delivered_kj"]
    _require(delivery["end_kj"] == 0 and _equivalent(prefix["source_kj"], useful + losses),
             "UNBALANCED_REPLAY")
    return dict(start=start, ledger=trace, useful_kj=useful, loss_kj=losses)


def rescue(study, charge, release, cap):
    """A fixed charge followed by recourse only after the 630 decision."""
    _finite(charge, release, cap)
    _require(charge in POWERS and release in STARTS and 0 < cap <= 12, "INVALID_EVENT")
    prefix = _step(study.tank, 0, 600, 630, "A", charge)
    if charge:
        _leg(study.tank, study.direct["assumptions"], study.source, prefix, charge)
    original = _candidate(study, prefix, 690, 12)
    rows = [_candidate(study, prefix, t, cap) for t in STARTS if t >= release]
    fallback = rows[0] if release == 690 else rows[-1]
    result = dict(charge_kw=charge, release=release, cap_kw=cap, decision_min=630,
                  prefix=prefix, candidates=rows, nominal=original, fallback=fallback)
    if "reason" in fallback:
        return dict(result, feasible=False, reason=fallback["reason"])
    valid = [r for r in rows if "reason" not in r]
    peak = max(r["useful_kj"] for r in valid)
    winner = next(r for r in valid if _equivalent(r["useful_kj"], peak))
    before = fallback["useful_kj"]
    gain = winner["useful_kj"] - before
    lost = max(0, original["useful_kj"] - before)
    restored = min(gain, lost)
    return dict(result, feasible=True, winner=winner, lost_kj=lost, restored_kj=restored,
                additional_kj=gain-restored, remaining_kj=lost-restored)


def event(study, release, cap):
    rows = [rescue(study, p, release, cap) for p in POWERS]
    oracle = max(r["winner"]["useful_kj"] for r in rows if r["feasible"])
    for row in rows:
        if row["feasible"]:
            row["regret_kj"] = oracle - row["winner"]["useful_kj"]
    return dict(release=release, cap_kw=cap, oracle_kj=oracle, plans=rows)


def design(study):
    cases = [event(study, *e) for e in DESIGN]
    nominal = cases[0]["plans"]
    eligible = [i for i in range(len(POWERS)) if all(c["plans"][i]["feasible"] for c in cases)]
    def objective(i):
        return (max(c["plans"][i]["regret_kj"] for c in cases),
                -nominal[i]["winner"]["useful_kj"], POWERS[i])
    return dict(nominal_kw=max((r for r in nominal if r["feasible"]),
                               key=lambda r: r["winner"]["useful_kj"])["charge_kw"],
                robust_kw=POWERS[min(eligible, key=objective)], cases=cases)


def impact(plan, heater=GAS, displacement=1):
    """Whole storage cycle versus bypass. Never add restoration to the delivery."""
    _require(plan["feasible"] and heater in (GAS, ELECTRIC), "NO_VALID_COMPARISON")
    active = bool(plan["charge_kw"])
    config = indian_grid_config(heater, displacement_factor=displacement,
                                auxiliary_electricity_kwh=int(active),
                                additional_operating_cost_inr=5 * int(active))
    report = assess_thermal_energy(plan["winner"]["useful_kj"]/3600, config)
    _require(report["is_valid"], "INVALID_IMPACT")
    return report["per_occurrence"]
