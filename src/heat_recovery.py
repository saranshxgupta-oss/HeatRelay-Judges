"""Direct, simulated counterflow recovery over fixed thermal windows."""

from itertools import pairwise, product
from math import fsum, isfinite
from numbers import Real

from .thermal_engine import SPECIFIC_HEAT_KJ_PER_KG_K, build_thermal_inventory
from .validate_data import MACHINE_ROLES


SOURCES = {m for m, role in MACHINE_ROLES.items() if role == "source"}
CONSUMERS = {m for m, role in MACHINE_ROLES.items() if role == "consumer"}
PAIRS = set(product(SOURCES, CONSUMERS))


def synthetic_demo_config():
    """Explicit synthetic permissions. Never applied implicitly."""
    return {
        "effectiveness": 0.40,
        "min_approach_k": 5.0,
        "permitted_connections": PAIRS.copy(),
        "hygiene_compatible_pairs": PAIRS.copy(),
        "preheating_allowed": set(),
        "early_source_allowed": set(),
        "max_power_kw": None,
        "max_mass_flow_kg_s": None,
        "shared_resources": {},
    }


def _configuration(config):
    if not isinstance(config, dict) or config.keys() - synthetic_demo_config().keys():
        raise ValueError("Expected a configuration dictionary with known fields.")
    settings = {}
    for field in ("effectiveness", "min_approach_k", "max_power_kw", "max_mass_flow_kg_s"):
        value = config.get(field)
        optional = field.startswith("max_")
        if optional and value is None:
            settings[field] = None
            continue
        if isinstance(value, bool) or not isinstance(value, Real) or not isfinite(value):
            raise ValueError(f"{field} must be a finite number.")
        value = float(value)
        if value < 0 or (optional and value == 0) or (field == "effectiveness" and value > 1):
            raise ValueError(f"{field} is outside its permitted range.")
        settings[field] = value

    for field, choices in (
        ("permitted_connections", PAIRS), ("hygiene_compatible_pairs", PAIRS),
        ("preheating_allowed", CONSUMERS), ("early_source_allowed", SOURCES),
    ):
        entries = config.get(field, set())
        if not isinstance(entries, (set, frozenset, list, tuple)) or not set(entries) <= choices:
            raise ValueError(f"Invalid entries in {field}.")
        settings[field] = sorted(set(entries))
    resources = config.get("shared_resources", {})
    if not isinstance(resources, dict) or not resources.keys() <= PAIRS:
        raise ValueError("Expected a shared_resources mapping keyed by machine pairs.")
    if any(not isinstance(v, str) or not v.strip() for v in resources.values()):
        raise ValueError("Resource identifiers must be nonblank strings.")
    settings["shared_resources"] = {pair: name.strip() for pair, name in resources.items()}
    return settings


def _stream(op):
    start = op["planned_start_min"]
    flow = op["water_mass_kg"] / (60 * op["window_duration_min"])
    capacity = flow * SPECIFIC_HEAT_KJ_PER_KG_K
    if not (flow > 0 and capacity > 0 and isfinite(capacity)):
        raise ArithmeticError("Stream flow or capacity rate outside numerical range.")
    return {**op, "start": start, "end": start + op["window_duration_min"],
            "flow": flow, "capacity": capacity}


def _candidate(hot, cold, cfg):
    pair = hot["machine_id"], cold["machine_id"]
    start = max(hot["start"], cold["start"])
    end = min(hot["end"], cold["end"])
    minutes = max(0, end - start)
    th, tc = hot["initial_temp_c"], cold["initial_temp_c"]
    ch, cc = hot["capacity"], cold["capacity"]
    minimum = min(ch, cc)
    approach = cfg["min_approach_k"]
    ideal = minimum * max(0.0, th - tc)
    limits = {
        "effectiveness": cfg["effectiveness"] * ideal,
        "approach": minimum * max(0, th - tc - approach),
        "source_target": ch * hot["delta_temp_k"],
        "consumer_target": cc * cold["delta_temp_k"],
    }
    if cfg["max_power_kw"] is not None:
        limits["equipment"] = cfg["max_power_kw"]
    if not all(isfinite(x) for x in (ideal, *limits.values())):
        raise ArithmeticError("Exchanger power overflow.")
    reasons = []
    if not minutes:
        reasons.append("NO_OVERLAP")
    if th - tc <= approach:
        reasons.append("INSUFFICIENT_TEMPERATURE_DIFFERENCE")
    if pair not in cfg["permitted_connections"]:
        reasons.append("CONNECTION_UNAVAILABLE")
    if pair not in cfg["hygiene_compatible_pairs"]:
        reasons.append("HYGIENE_INCOMPATIBLE")
    if hot["start"] < hot["operation_start_min"] and pair[0] not in cfg["early_source_allowed"]:
        reasons.append("SOURCE_NOT_YET_AVAILABLE")
    if cold["start"] < cold["operation_start_min"] and pair[1] not in cfg["preheating_allowed"]:
        reasons.append("PREHEATING_UNAUTHORIZED")
    cap = cfg["max_mass_flow_kg_s"]
    if cap is not None and max(hot["flow"], cold["flow"]) > cap:
        reasons.append("FLOW_LIMIT_EXCEEDED")
    if not cfg["effectiveness"]:
        reasons.append("ZERO_EFFECTIVENESS")

    limiting = min(limits, key=limits.get)
    power = 0.0 if reasons else limits[limiting]
    energy = power * (minutes * 60)
    hout, cout = th - power / ch, tc + power / cc
    if not reasons:
        if power <= 0 or not isfinite(energy) or energy <= 0:
            raise ArithmeticError("Transfer outside numerical range.")
        for stream in (hot, cold):
            budget = stream["thermal_energy_kj"] * (minutes / stream["window_duration_min"])
            _remaining(budget, energy)
        tol = 1e-9
        if (min(th - cout, hout - tc) < approach - tol
                or not hot["target_temp_c"] - tol <= hout <= th
                or not tc <= cout <= cold["target_temp_c"] + tol):
            raise ArithmeticError("Outlet temperature constraint violated.")
    return {
        "source_id": pair[0], "consumer_id": pair[1],
        "resource_id": cfg["shared_resources"].get(pair),
        "overlap_start_min": start if minutes else None,
        "overlap_end_min": end if minutes else None, "overlap_minutes": minutes,
        "hot_inlet_c": th, "cold_inlet_c": tc, "inlet_difference_k": th - tc,
        "hot_mass_flow_kg_s": hot["flow"], "cold_mass_flow_kg_s": cold["flow"],
        "hot_capacity_kw_per_k": ch, "cold_capacity_kw_per_k": cc,
        "ideal_power_kw": ideal, "effectiveness_limited_power_kw": limits["effectiveness"],
        "power_limits_kw": limits, "transfer_power_kw": power,
        "hot_outlet_c": hout, "cold_outlet_c": cout,
        "potential_energy_kj": energy, "potential_energy_kwh": energy / 3600,
        "limiting_constraint": reasons[0] if reasons else limiting,
        "feasible": not reasons, "rejection_reasons": reasons,
        "conflicts": [],
    }


def _allocate(streams, candidates):
    boundaries = sorted({t for op in streams for t in (op["start"], op["end"])})
    ranked = sorted((p for p in candidates if p["feasible"]),
                    key=lambda p: (-p["transfer_power_kw"], p["source_id"], p["consumer_id"]))
    allocations = []
    for start, end in pairwise(boundaries):
        busy, resources = set(), set()
        for p in ranked:
            if start < p["overlap_start_min"] or end > p["overlap_end_min"]:
                continue
            a, b, resource = p["source_id"], p["consumer_id"], p["resource_id"]
            if a in busy or b in busy or resource in resources:
                p["conflicts"].append({"start_min": start, "end_min": end,
                                       "reason": "RESOURCE_CONFLICT"})
                continue
            busy.update((a, b))
            if resource is not None:
                resources.add(resource)
            energy = p["transfer_power_kw"] * ((end - start) * 60)
            if not isfinite(energy) or energy <= 0:
                raise ArithmeticError("Allocation outside numerical range.")
            allocations.append({
                "source_id": a, "consumer_id": b, "resource_id": resource,
                "start_min": start, "end_min": end, "transfer_power_kw": p["transfer_power_kw"],
                "recovered_energy_kj": energy, "recovered_energy_kwh": energy / 3600,
            })
    for p in candidates:
        energy = fsum(x["recovered_energy_kj"] for x in allocations
                      if (x["source_id"], x["consumer_id"]) == (p["source_id"], p["consumer_id"]))
        _remaining(p["potential_energy_kj"], energy)
        p.update(allocated_energy_kj=energy, allocated_energy_kwh=energy / 3600)
    return allocations


def _remaining(total, used):
    if used > total and used - total > 1e-12 * total:
        raise ArithmeticError("Allocated energy exceeds the thermal budget.")
    return max(0.0, total - used)


def _percent(used, total):
    return min(1.0, used / total) * 100 if total else None


def _summarize(streams, candidates, allocations, inventory):
    utilization = {}
    for op in streams:
        machine = op["machine_id"]
        total = op["thermal_energy_kj"]
        used = fsum(x["recovered_energy_kj"] for x in allocations
                    if machine in (x["source_id"], x["consumer_id"]))
        utilization[machine] = {
            "role": op["role"], "allocated_energy_kj": used,
            "remaining_energy_kj": _remaining(total, used),
            "utilization_pct": _percent(used, total),
        }
    recovery = fsum(x["recovered_energy_kj"] for x in allocations)
    supply = inventory["total_available_heat_kj"]
    demand = inventory["total_thermal_demand_kj"]
    summary = {
        **inventory, "candidate_count": len(candidates),
        "feasible_candidate_count": sum(p["feasible"] for p in candidates),
        "allocated_pair_count": sum(p["allocated_energy_kj"] > 0 for p in candidates),
        "allocation_count": len(allocations),
        "source_utilization_pct": _percent(recovery, supply),
        "consumer_demand_coverage_pct": _percent(recovery, demand),
    }
    for name, energy in (("simulated_recovered_energy", recovery),
                         ("unutilized_source_energy", _remaining(supply, recovery)),
                         ("unmet_thermal_demand", _remaining(demand, recovery))):
        summary[name + "_kj"] = energy
        summary[name + "_kwh"] = energy / 3600
    return utilization, summary


def evaluate_heat_recovery(df, config):
    """Evaluate a fixed schedule with explicit permissions and greedy allocation."""
    inventory = build_thermal_inventory(df)
    result = {
        "is_valid": False, "classification": "simulated", "errors": inventory["errors"].copy(),
        "warnings": inventory["warnings"], "theoretical_inventory": inventory,
        "assumptions": None, "candidates": [], "allocations": [],
        "machine_utilization": {}, "summary": None,
    }
    try:
        cfg = _configuration(config)
    except (TypeError, ValueError, OverflowError) as exc:
        result["errors"].append({"rule_id": "HR_CONFIG", "message": str(exc)})
        return result
    result["assumptions"] = {
        **cfg, "shared_resources": [{"pair": pair, "resource_id": name}
                                     for pair, name in sorted(cfg["shared_resources"].items())],
        "exchanger": "counterflow", "stream_model": "uniform flow, constant inlet temperature",
        "storage": False, "distribution_losses": False, "switching_delay_s": 0,
        "simultaneous_connections_per_machine": 1, "throttling": True,
    }
    if result["errors"]:
        return result
    try:
        streams = sorted(map(_stream, inventory["calculated_operations"]),
                         key=lambda op: op["machine_id"])
        candidates = [_candidate(h, c, cfg) for h in streams if h["role"] == "source"
                      for c in streams if c["role"] == "consumer"]
        allocations = _allocate(streams, candidates)
        utilization, summary = _summarize(streams, candidates, allocations, inventory["summary"])
    except ArithmeticError as exc:
        result["errors"].append({"rule_id": "HR_NUMERIC", "message": str(exc)})
        return result
    result.update(is_valid=True, candidates=candidates, allocations=allocations,
                  machine_utilization=utilization, summary=summary)
    return result
