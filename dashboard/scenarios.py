"""Synthetic M7 and M8 inputs. Every modification is confined to a copy."""

from src.heat_recovery import evaluate_heat_recovery, synthetic_demo_config
from src.heat_rescue import evaluate_heat_rescue
from src.schedule_optimizer import optimize_thermal_schedule

EXPERIMENTS = {
    "A": "Original demo", "B": "Window mismatch", "C": "Fixed schedule",
    "D": "Hygiene restriction", "E": "Two flexible windows", "Z": "All routes closed",
}
CASES = {
    "A": "Full rescue", "B": "Partial rescue", "C": "Fixed consumer",
    "D": "No disruption", "E": "Connection outage", "F": "Source degradation",
    "G": "Late decision", "H": "Additional opportunity",
}
REASONS = {
    "A": "B’s thermal supply is delayed 30 min. D can shift its thermal start to 12:00.",
    "B": "B is delayed 30 min. D can shift only 15 min, leaving partial overlap.",
    "C": "B is delayed 30 min. D is fixed at 11:30, so the overlap cannot be restored.",
    "D": "No disruption occurred. With zero lost heat, a rescue percentage is undefined.",
    "E": "B → D is unavailable. Changing times cannot override a connection outage.",
    "F": "B loses 400 L of source water. Moving a window cannot replace the lost volume.",
    "G": "B is delayed 30 min. At the 11:30 decision, D’s window is already frozen.",
    "H": "B → D remains unavailable. Advancing C restores A → C overlap and compensates at schedule level.",
}


def window(frame, machine, low, start, high):
    fields = ["earliest_start_min", "planned_start_min", "latest_start_min", "flexible"]
    frame.loc[frame.machine_id == machine, fields] = [low, start, high, low != high]


def optimize(demo, case, step=5, limit=10000):
    if case not in EXPERIMENTS:
        raise ValueError("Unknown experiment")
    frame, cfg = demo.copy(), synthetic_demo_config()
    if case in ("B", "D"):
        window(frame, "D", 690, 720, 720)
    if case == "D":
        cfg["hygiene_compatible_pairs"].remove(("B", "D"))
    if case in ("C", "E"):
        window(frame, "D", 690, 690, 690)
    if case == "E":
        window(frame, "A", 600, 600, 620)
        window(frame, "C", 610, 630, 630)
    if case == "Z":
        cfg["permitted_connections"].clear()
    result = optimize_thermal_schedule(frame, cfg, step_min=step, max_candidates=limit)
    if result["is_valid"]:
        for key in ("original", "optimized"):
            report = evaluate_heat_recovery(result[key + "_schedule"], cfg)
            if not report["is_valid"] or report["summary"] != result[key + "_summary"]:
                raise ValueError("Recovery and schedule disagree")
            result[key + "_recovery"] = report
    return result


def rescue_case(demo, case, trial=None):
    if case not in CASES:
        raise ValueError("Unknown rescue preset")
    frame = demo.copy()
    event = dict(type="source_delay", machine_id="B", delay_min=30)
    if trial is not None:
        delay, flex = trial
        if case != "A" or any(type(v) is not int or not 0 <= v <= 60 for v in trial):
            raise ValueError("Invalid hypothetical window")
        event = dict(event, delay_min=delay) if delay else None
        window(frame, "D", 690, 690, 690 + flex)
    elif case in "ABCG":
        window(frame, "D", 690, 690, {"B": 705, "C": 690}.get(case, 720))
    elif case == "D":
        event = None
    elif case in "EH":
        event = dict(type="connection_outage", source_id="B", consumer_id="D")
        if case == "H":
            window(frame, "C", 600, 630, 630)
    elif case == "F":
        event = dict(type="source_volume_reduction", machine_id="B", reduction_l=400)
    return evaluate_heat_rescue(frame, synthetic_demo_config(), event,
                                decision_time_min=690 if case == "G" else 590)
