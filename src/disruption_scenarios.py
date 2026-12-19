"""Single-event adapter around the accepted M8 transformation. Never optimizes."""

from copy import deepcopy
from math import isfinite
from numbers import Real

from .heat_recovery import evaluate_heat_recovery
from .heat_rescue import _apply


def checked_events(events, *, design):
    """Require stable IDs, unique event definitions and explicit nominal design."""
    if not isinstance(events, dict) or not events:
        raise ValueError("Supply a nonempty mapping of scenario IDs to single events")
    seen = set()
    for key, event in events.items():
        if not isinstance(key, str) or not key.strip() or key != key.strip():
            raise ValueError("Invalid scenario ID")
        if key == "nominal" and event is None:
            continue
        if key == "nominal" or not isinstance(event, dict) or not event:
            raise ValueError(f"Invalid event for {key}")
        for field, value in event.items():
            if not isinstance(field, str):
                raise ValueError(f"Invalid field in {key}")
            if field in ("type", "machine_id", "source_id", "consumer_id"):
                if not isinstance(value, str):
                    raise ValueError(f"Invalid identifier in {key}")
            elif isinstance(value, bool) or not isinstance(value, Real) or not isfinite(value):
                raise ValueError(f"Invalid magnitude in {key}")
        identity = tuple(sorted(event.items()))
        if identity in seen:
            raise ValueError(f"Duplicate event {key}")
        seen.add(identity)
    if design and "nominal" not in events:
        raise ValueError("Design requires nominal=None")
    return {key: deepcopy(events[key]) for key in sorted(events)}


def realize(plan, config, operations, event):
    """Operations must be keyed by machine and reflect this plan's starts."""
    frame, cfg = plan.copy(deep=True), deepcopy(config)
    _apply(frame, cfg, operations, event)
    report = evaluate_heat_recovery(frame, cfg)
    if not report["is_valid"]:
        raise ValueError(report["errors"])
    return dict(schedule=frame, config=cfg, recovery=report)
