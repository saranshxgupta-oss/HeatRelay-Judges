"""Optional local comparison, independent of competition playback."""
from src.storage_rescue import prepare, design, rescue, impact, GAS, ELECTRIC
from .views import metrics, table, number, money, carbon
from .formatting import clock

CASES = {"BufferNormal": (705, 8), "BufferLate": (735, 4), "BufferLimit": (750, 2)}
LABELS = ("11:45 · 8 kW", "12:15 · 4 kW", "12:30 · 2 kW")


def render(frame, choice, index):
    toggle = ('<button class="link" data-choice="Buffer" aria-expanded="'
              + ('true' if choice else 'false') + '">' +
              ('Close storage study' if choice else 'Explore thermal storage') + '</button>')
    if not choice:
        return toggle
    release, cap = CASES[choice]
    study = prepare(frame, .1)
    selected = design(study)
    buttons = "".join(f'<button class="apply" data-choice="{key}" '
                      f'aria-pressed="{str(key == choice).lower()}">{label}</button>'
                      for key, label in zip(CASES, LABELS))
    html = toggle + f"""<section class="storage" aria-label="Synthetic storage study"
    data-index="{index}" data-count="4">
    <h2>Storage · synthetic A–D study</h2>
    <p>Separate tank simulation · no plant feed. A charges at 10:00.
    At 10:30 we learn D’s release and the discharge limit. Factory playback stays unchanged.</p>
    <div class="preset">{buttons}</div>"""
    rows = []
    for name, key in (("Nominal", "nominal_kw"), ("Minimax", "robust_kw")):
        plan = rescue(study, selected[key], release, cap)
        rows.append((name, selected[key], number(plan["winner"]["useful_kj"]/3600)
                     if plan["feasible"] else "Infeasible"))
    html += table(["Advance plan", "Charge kW", "Delivered kWh"], rows)
    if not plan["feasible"]:
        return html + ('<p role="status">Discharge limit prevents an empty finish. '
                       'No feasible minimax replay or impact estimate. Idle bypass remains possible.</p></section>')
    best = plan["winner"]
    ledger = best["ledger"]
    html += metrics([("Minimax delivery", number(best["useful_kj"]/3600)+" kWh"),
                     ("Restored vs 12:30", number(plan["restored_kj"]/3600)+" kWh"),
                     ("Total loss", number(best["loss_kj"]/3600)+" kWh")])
    i = min(index, len(ledger)-1)
    step = ledger[i]
    html += f"""<h3>Tank inventory</h3>
    <p role="status">Step {i+1} of {len(ledger)} · {clock(step['end_min'])} ·
    {number(step['end_kj']/3600)} kWh · {number(step['end_c'], 2)} °C</p>
    <meter aria-label="Usable inventory in kWh" min="0" max="{study.tank.capacity_kj/3600}"
    value="{step['end_kj']/3600}"></meter>
    <div class="preset"><button class="link" data-choice="BufferPrev">Previous step</button>
    <button class="link" data-choice="BufferNext">Next step</button></div>"""
    html += table(["Interval", "Mode", "Rate kW", "End °C", "End kWh"], [
        (clock(s["start_min"])+"–"+clock(s["end_min"]),
         {"A": "Charge", "D": "Discharge", None: "Idle"}[s["machine"]],
         number(s["power_kw"]), number(s["end_c"], 2), number(s["end_kj"]/3600))
        for s in ledger])
    rows = []
    for label, heater in (("Gas", GAS), ("Electric", ELECTRIC)):
        for f in (0, .5, 1):
            values = impact(plan, heater, f)
            rows.append((label, f"{f:.0%}", money(values["net_operating_benefit_inr"]),
                         carbon(values["net_avoided_co2_kg"])))
    return html + """<h3>Cycle impact vs bypass</h3><p>Estimates for the minimax plan.
    Indian grid reference, hypothetical prices, 1 kWh auxiliary electricity and ₹5 extra cost.
    Restored energy is already included.</p>""" + table(
        ["Heating", "Displaced", "Net INR", "Avoided CO₂"], rows) + "</section>"
