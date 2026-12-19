"""Scenario estimates for useful simulated heat. No equipment control."""

from copy import deepcopy
from functools import wraps
from math import fsum, isclose, isfinite
from numbers import Integral, Real
from sys import float_info

from pandas import DataFrame

from .heat_rescue import _account
from .schedule_optimizer import _equivalent

GAS = "natural_gas_boiler"
ELECTRIC = "electric_resistance"
AUX = "auxiliary_electricity_kwh"
COST = "additional_operating_cost_inr"
FACTOR = "emission_factor_kg_co2_per_kwh"
GRID = "auxiliary_emission_factor_kg_co2_per_kwh"
DISPLACEMENT = "displacement_factor"
CEA_FACTOR = 0.675
CEA_REFERENCE = {
    "publisher": "Central Electricity Authority, Ministry of Power, Government of India",
    "publication": "CO2 Baseline Database for the Indian Power Sector, User Guide",
    "version": "22.0", "published": "August 2026", "geography": "India",
    "financial_year": "2025-26", "table": "S", "basis": "weighted average",
    "published_units": "t CO2/MWh", "units": "kg CO2/kWh", "value": CEA_FACTOR,
    "url": "https://cea.nic.in/api/cdm-report-version/view-pdf/en/82",
}


def synthetic_impact_config(heating_type=GAS):
    """Idealized example. No grid factor or occurrence count is assumed."""
    gas = heating_type == GAS
    return {
        "heating_type": heating_type, "heating_efficiency": 0.80 if gas else 0.95,
        "energy_price_inr_per_kwh": 4.0 if gas else 8.0,
        FACTOR: 0.20196 if gas else None, "annual_occurrences": None,
        AUX: 0.0, "auxiliary_electricity_price_inr_per_kwh": 8.0,
        GRID: None, COST: 0.0,
        "metadata": {
            "scenario": "Synthetic demonstration. Zero overheads are idealized.",
            "source": "Milestone 9 brief",
            "heating_type": heating_type,
        },
    }


def indian_grid_config(heating_type=GAS, **overrides):
    """Select the CEA reference independently for each electricity input."""
    cfg = synthetic_impact_config(heating_type)
    keys = (GRID, FACTOR) if heating_type == ELECTRIC else (GRID,)
    cfg.update({key: CEA_FACTOR for key in keys})
    cfg.update(overrides)
    cfg["metadata"] = deepcopy(cfg["metadata"])
    cfg["metadata"]["scenario"] = "Indian reference with hypothetical operating assumptions"
    cfg["metadata"]["heating_type"] = heating_type
    if FACTOR in overrides:
        cfg["metadata"]["heating_factor_override"] = True
    cfg["metadata"]["cea_references"] = {
        key: deepcopy(CEA_REFERENCE) for key in keys if key not in overrides
    }
    return cfg


def _structured(func):
    @wraps(func)
    def checked(*args, **kwargs):
        try:
            data = func(*args, **kwargs)
        except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError) as exc:
            return {"is_valid": False, "errors": [
                {"rule_id": "IMPACT_INVALID", "message": str(exc) or "Invalid input."}
            ]}
        return {"is_valid": True, "errors": [], "classification": "scenario estimate", **data}
    return checked


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, Real) or not isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and nonnegative.")
    return float(value)


def _count(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 0:
        raise ValueError("Occurrences must be a nonnegative integer.")
    return int(value)


def _config(config):
    if not isinstance(config, dict) or config.keys() - synthetic_impact_config().keys() - {DISPLACEMENT}:
        raise ValueError("Expected an impact configuration with known fields.")
    cfg = deepcopy(config)
    cfg[DISPLACEMENT] = _number(cfg.get(DISPLACEMENT, 1.0), DISPLACEMENT)
    if cfg[DISPLACEMENT] > 1:
        raise ValueError("Displacement must be in [0, 1].")
    if cfg["heating_type"] not in (GAS, ELECTRIC):
        raise ValueError("Unsupported heating_type.")
    for key in ("heating_efficiency", "energy_price_inr_per_kwh", AUX,
                "auxiliary_electricity_price_inr_per_kwh", COST):
        cfg[key] = _number(cfg[key], key)
    if not 0 < cfg["heating_efficiency"] <= 1:
        raise ValueError("Efficiency must be in (0, 1].")
    for key in (FACTOR, GRID):
        cfg[key] = None if cfg.get(key) is None else _number(cfg[key], key)
    cfg["annual_occurrences"] = _count(cfg.get("annual_occurrences"))
    cfg.setdefault("metadata", {"source": "User-supplied scenario, unverified"})
    meta = cfg["metadata"]
    if not isinstance(meta, dict):
        raise ValueError("Expected configuration metadata.")
    if meta.get("scenario") == synthetic_impact_config()["metadata"]["scenario"] and "heating_type" not in meta:
        raise ValueError("Unlabelled demo defaults. Recreate the configuration for this heater.")
    if meta.setdefault("heating_type", cfg["heating_type"]) != cfg["heating_type"]:
        raise ValueError("Heating source mismatch. Start with a configuration for the new heater.")
    references = meta.get("cea_references", {})
    meta["cea_references"] = {
        key: deepcopy(CEA_REFERENCE) for key in (GRID, FACTOR)
        if key in references and cfg[key] == CEA_FACTOR
        and (key == GRID or cfg["heating_type"] == ELECTRIC)
    }
    for key, label in ((GRID, "auxiliary_factor_source"), (FACTOR, "factor_source")):
        meta[label] = ("Unavailable" if cfg[key] is None else
                       "CEA v22.0 Table S" if key in meta["cea_references"] else
                       "Explicit scenario input, unverified")
    if (cfg["heating_type"] == GAS and not meta.get("heating_factor_override")
            and meta.get("source") == "Milestone 9 brief"
            and cfg[FACTOR] == 0.20196):
        meta["factor_source"] = "IPCC 2006 Vol 2 Table 2.3 (NCV)"
    return cfg


def _net_difference(gross, overhead):
    """Allow for the short chain of binary64 operations without a unit-specific floor."""
    if isclose(gross, overhead, rel_tol=8 * float_info.epsilon, abs_tol=0.0):
        return 0.0
    return gross - overhead


def _threshold(slope, overhead):
    if slope is None or overhead is None:
        return {"available": False, "positive_achievable": None, "threshold": None}
    full = _net_difference(slope, overhead)
    threshold = None
    if slope:
        threshold = 1.0 if full == 0 else overhead / slope
    if not all(isfinite(v) for v in (slope, overhead, threshold or 0)):
        raise ArithmeticError("Break-even calculation overflow.")
    return {"available": True, "threshold": threshold,
            "neutral_achievable": overhead >= 0 and full >= 0,
            "positive_achievable": full > 0,
            "positive_at_zero": overhead < 0, "neutral_everywhere": slope == overhead == 0}


def _break_even(full_input, cfg, overhead, consumed):
    financial = _threshold(full_input * cfg["energy_price_inr_per_kwh"], overhead)
    carbon = None if cfg[FACTOR] is None else full_input * cfg[FACTOR]
    environmental = _threshold(carbon, consumed)
    return {"financial": financial, "environmental": environmental,
            "simultaneous_positive_achievable": (
                financial["positive_achievable"] and environmental["positive_achievable"])}


def _impact(heat, cfg, aux, cost, count):
    fraction = cfg[DISPLACEMENT]
    credited = heat * fraction
    displaced = credited / cfg["heating_efficiency"]
    gross = displaced * cfg["energy_price_inr_per_kwh"]
    electricity = aux * cfg["auxiliary_electricity_price_inr_per_kwh"]
    avoided = None if cfg[FACTOR] is None else displaced * cfg[FACTOR]
    consumed = 0.0 if aux == 0 else None if cfg[GRID] is None else aux * cfg[GRID]
    net = None if avoided is None or consumed is None else _net_difference(avoided, consumed)
    # Incremental electricity and operating cost changes can have opposite signs.
    overhead = _net_difference(electricity, -cost)
    values = {
        "useful_recovered_thermal_energy_kwh": heat,
        "useful_heat_displaced_kwh": credited,
        "uncredited_recovered_heat_kwh": heat * (1 - fraction),
        "avoided_input_energy_kwh": displaced, AUX: aux, COST: cost,
        "gross_avoided_energy_cost_inr": gross,
        "auxiliary_electricity_cost_inr": electricity,
        "net_operating_benefit_inr": _net_difference(gross, overhead),
    }
    for key, kg in (("gross_avoided", avoided), ("auxiliary", consumed), ("net_avoided", net)):
        values[key + "_co2_kg"] = kg
        values[key + "_co2_tonnes"] = None if kg is None else kg / 1000
    annual = None if count is None else {
        key: None if value is None else value * count for key, value in values.items()
    }
    for block in (values, annual or {}):
        if any(v is not None and not isfinite(v) for v in block.values()):
            raise ArithmeticError("Impact calculation overflow.")
    missing = [key for key, value in ((FACTOR, avoided), (GRID, consumed)) if value is None]
    return {DISPLACEMENT: fraction, "per_occurrence": values, "annual_scenario_projection": annual,
            "break_even": _break_even(heat / cfg["heating_efficiency"], cfg, overhead, consumed),
            "annual_occurrences": count, "missing_emission_factors": missing,
            "emissions_available": net is not None}


def _context(cfg):
    return {"assumptions": cfg,
            "heating_emissions": "direct combustion, NCV" if cfg["heating_type"] == GAS
            else "purchased electricity",
            "auxiliary_emissions": "purchased electricity"}


@_structured
def assess_thermal_energy(thermal_energy_kwh, config):
    cfg = _config(config)
    return {**_context(cfg), **_impact(_number(thermal_energy_kwh, "thermal_energy_kwh"),
                                     cfg, cfg[AUX], cfg[COST], cfg["annual_occurrences"])}


def _valid(report, classification):
    if (not isinstance(report, dict) or report.get("is_valid") is not True
            or report.get("errors") != [] or not isinstance(report.get("warnings"), list)
            or report.get("classification") != classification):
        raise ValueError("Invalid upstream report.")


def _match(actual, expected):
    if not isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-9 / 3600):
        raise ValueError("Inconsistent upstream energy accounting.")


def _quantity(data, prefix=""):
    value = _number(data[prefix + "kwh"], prefix + "kwh")
    _match(value, _number(data[prefix + "kj"], prefix + "kj") / 3600)
    return value


def _recovery(summary):
    heat = _quantity(summary, "simulated_recovered_energy_")
    for total, remaining in (("total_available_heat_", "unutilized_source_energy_"),
                             ("total_thermal_demand_", "unmet_thermal_demand_")):
        _match(_quantity(summary, total), heat + _quantity(summary, remaining))
    return heat


def _records(data, key, count):
    rows = data[key]
    if not isinstance(rows, list) or _count(count) != len(rows):
        raise ValueError(f"Inconsistent {key} count.")
    return rows


def _allocated(report):
    _valid(report, "simulated")
    inventory = report["theoretical_inventory"]
    _valid(inventory, "theoretical")
    summary = report["summary"]
    heat = _recovery(summary)
    for key in ("total_available_heat_", "total_thermal_demand_"):
        _match(_quantity(summary, key), _quantity(inventory["summary"], key))
    allocations = _records(report, "allocations", summary["allocation_count"])
    candidates = _records(report, "candidates", summary["candidate_count"])
    _match(heat, fsum(_quantity(row, "recovered_energy_") for row in allocations))
    _match(heat, fsum(_quantity(row, "allocated_energy_") for row in candidates))
    return heat


def _search(report):
    search = report["search"]
    evaluated = _count(search["evaluated_count"])
    rejected = _count(search["rejected_count"])
    if not evaluated or evaluated + rejected != _count(search["candidate_count"]):
        raise ValueError("Incomplete upstream search.")
    if not isinstance(report["recommendations"], list):
        raise ValueError("Missing recommendations.")


def _schedule(frame, summary):
    if (not isinstance(frame, DataFrame) or frame.empty
            or not {"machine_id", "planned_start_min"} <= set(frame.columns)
            or len(frame) != _count(summary["operation_count"])):
        raise ValueError("Missing or inconsistent upstream schedule.")


@_structured
def assess_recovery(report, config):
    cfg = _config(config)
    heat = _allocated(report)
    return {**_context(cfg), **_impact(heat, cfg, cfg[AUX], cfg[COST], cfg["annual_occurrences"])}


def _compare(heats, gain, cfg, costs, count):
    if costs is None:
        costs = {}
    if not isinstance(costs, dict) or costs.keys() - heats.keys():
        raise ValueError("Unknown scenario cost override.")
    overheads = {}
    results = {}
    for stage, heat in heats.items():
        override = costs.get(stage, {})
        if not isinstance(override, dict) or override.keys() - {AUX, COST}:
            raise ValueError("Only auxiliary consumption and additional cost can vary.")
        aux, cost = (_number(override.get(k, cfg[k]), k) for k in (AUX, COST))
        overheads[stage] = (aux, cost)
        results[stage] = _impact(heat, cfg, aux, cost, count)
    before, after = list(overheads.values())[-2:]
    results["incremental"] = _impact(gain, cfg, after[0] - before[0], after[1] - before[1], count)
    return results


@_structured
def assess_optimization(report, config, *, scenario_costs=None):
    _valid(report, "simulated")
    _search(report)
    cfg = _config(config)
    heats = {stage: _recovery(report[stage + "_summary"]) for stage in ("original", "optimized")}
    for stage in heats:
        _schedule(report[stage + "_schedule"], report[stage + "_summary"])
    for key in ("total_available_heat_", "total_thermal_demand_"):
        _match(_quantity(report["original_summary"], key), _quantity(report["optimized_summary"], key))
    _records(report, "recommendations", report["comparison"]["changed_count"])
    gain = _quantity(report["comparison"], "improvement_")
    _match(gain, heats["optimized"] - heats["original"])
    return {**_context(cfg), **_compare(heats, gain, cfg, scenario_costs, cfg["annual_occurrences"])}


@_structured
def assess_rescue(report, config, *, scenario_costs=None, rescue_occurrences=None):
    """Use only explicit rescue frequencies. Components attribute gross impacts only."""
    _search(report)
    cfg = _config(config)
    count = _count(rescue_occurrences)
    energy = report["energy"]
    heats = {stage: _quantity(energy[stage]) for stage in ("original", "disrupted", "rescued")}
    allocated_kj = {}
    for stage, heat in heats.items():
        recovery = report[stage]["recovery"]
        _match(heat, _allocated(recovery))
        allocated_kj[stage] = float(recovery["summary"]["simulated_recovered_energy_kj"])
        _schedule(report[stage]["schedule"], recovery["summary"])
    if report["disrupted"]["config"] != report["rescued"]["config"]:
        raise ValueError("Disrupted physical configuration changed during rescue.")
    # Check the signed change before M8's nonnegative credit calculation.
    before, after = allocated_kj["disrupted"], allocated_kj["rescued"]
    delta = 0.0 if _equivalent(after, before) else after - before
    if delta < 0:
        raise ValueError("Rescued recovery is below disrupted recovery beyond tolerance.")
    gain = _quantity(energy["intervention_gain"])
    _match(gain, delta / 3600)
    status, expected = _account(*(allocated_kj[stage] for stage in heats))
    _valid(report, status)
    percentage = energy["rescue_percentage"]
    if expected["rescue_percentage"] is None:
        if percentage is not None:
            raise ValueError("Zero loss requires an undefined rescue percentage.")
    else:
        _match(_number(percentage, "rescue_percentage"), expected["rescue_percentage"])
    restored = _quantity(energy["rescued_energy"])
    extra = _quantity(energy["additional_opportunity"])
    for key in ("lost_energy", "rescued_energy", "remaining_loss",
                "additional_opportunity"):
        _match(_quantity(energy[key]), expected[key]["kwh"])
    results = _compare(heats, gain, cfg, scenario_costs, count)
    for label, heat in (("rescued_energy", restored), ("additional_opportunity", extra)):
        component = _impact(heat, cfg, 0, 0, count)
        del component["break_even"]  # No allocation of shared overheads to gross components.
        for block in ("per_occurrence", "annual_scenario_projection"):
            if component[block] is not None:
                component[block] = {k: v for k, v in component[block].items()
                                    if k.startswith(("useful_", "uncredited_", "avoided_", "gross_"))}
        results[label] = component
    return {**_context(cfg), **results}


@_structured
def rescue_sensitivity(thermal_energy_kwh, *, displacement_factor=1.0):
    """Full factorial hypothetical gas scenarios with idealized zero overheads."""
    heat = _number(thermal_energy_kwh, "thermal_energy_kwh")
    cfg = _config(dict(synthetic_impact_config(), displacement_factor=displacement_factor))
    rows = []
    for efficiency in (0.7, 0.8, 0.9):
        for price in (3, 4, 5):
            case = dict(cfg, heating_efficiency=efficiency, energy_price_inr_per_kwh=price)
            for count in (10, 50, 100, 300):
                rows.append({"heating_efficiency": efficiency, "energy_price_inr_per_kwh": price,
                             **_impact(heat, case, 0, 0, count)})
    return {"scenarios": rows, "metadata": cfg["metadata"]}


@_structured
def displacement_sensitivity(thermal_energy_kwh, config, factors=(0, 0.25, 0.5, 0.75, 1)):
    """Evaluate a deterministic sequence without changing the base assumptions."""
    heat = _number(thermal_energy_kwh, "thermal_energy_kwh")
    base = _config(config)
    if not isinstance(factors, (list, tuple)) or not factors:
        raise ValueError("Expected a nonempty list or tuple of displacement factors.")
    rows = []
    for factor in factors:
        cfg = _config({**base, DISPLACEMENT: factor})
        rows.append({**_context(cfg), **_impact(heat, cfg, cfg[AUX], cfg[COST], cfg["annual_occurrences"])})
    return {"scenarios": rows}
