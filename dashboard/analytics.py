"""Validated dashboard controls and cost attribution for rescue interventions."""

from dataclasses import dataclass, replace
from math import isfinite

from src import impact_assessment as impact
from .scenarios import CASES, EXPERIMENTS

HEAT = {"gas": "Natural gas · 80%", "electric": "Resistance · 95%"}
GRID = {"cea": "India · CEA", "missing": "Unavailable"}


@dataclass(frozen=True)
class Settings:
    case: str = "A"
    experiment: str = "A"
    step: int = 5
    limit: int = 10000
    heat: str = "gas"
    grid: str = "cea"
    displacement: float = 100
    auxiliary: float = 1
    cost: float = 5
    events: int = 0

    trial: tuple[int, int] | None = None

    def update(self, fields):
        if "delay" in fields or "flex" in fields:
            if set(fields) != {"delay", "flex"}:
                raise ValueError
            pair = tuple(fields[k] for k in ("delay", "flex"))
            if any(not isinstance(v, str) or not v.isdecimal() or
                   len(v) > 2 or int(v) > 60 for v in pair):
                raise ValueError
            return replace(self, case="A", trial=tuple(map(int, pair)))
        choices = dict(case=CASES, experiment=EXPERIMENTS, heat=HEAT, grid=GRID)
        limits = dict(step=(1, 60), limit=(1, 10000), displacement=(0, 100),
                      auxiliary=(0, 1000000), cost=(0, 1000000), events=(0, 1000000))
        changes = {}
        if "case" in fields:
            changes["trial"] = None
        for key, value in fields.items():
            if key in choices:
                if value not in choices[key]:
                    raise ValueError(key)
            else:
                low, high = limits[key]
                value = int(value) if key in ("step", "limit", "events") else float(value)
                if not isfinite(value) or not low <= value <= high:
                    raise ValueError(key)
            changes[key] = value
        return replace(self, **changes)


def assess(report, settings):
    heating = impact.GAS if settings.heat == "gas" else impact.ELECTRIC
    factory = impact.indian_grid_config if settings.grid == "cea" else impact.synthetic_impact_config
    cfg = factory(heating)
    cfg["displacement_factor"] = settings.displacement / 100
    # No incremental spending without an actual scheduled intervention.
    costs = {}
    if report["recommendations"]:
        costs["rescued"] = dict(auxiliary_electricity_kwh=settings.auxiliary,
                                additional_operating_cost_inr=settings.cost)
    result = impact.assess_rescue(report, cfg, scenario_costs=costs,
                                  rescue_occurrences=settings.events or None)
    if not result["is_valid"]:
        raise ValueError("Invalid impact report")
    return result


def sensitivity(report, settings):
    curve = [(pct, assess(report, replace(settings, displacement=pct))["incremental"]["per_occurrence"])
             for pct in range(0, 101, 5)]
    grid = impact.rescue_sensitivity(report["energy"]["intervention_gain"]["kwh"],
                                     displacement_factor=settings.displacement / 100)
    if not grid["is_valid"]:
        raise ValueError("Invalid sensitivity inputs")
    return curve, grid["scenarios"]
