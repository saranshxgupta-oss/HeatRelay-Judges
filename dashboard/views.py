"""Server-rendered, accessible analysis views. Only formatted outputs enter HTML."""

from html import escape

from .analytics import GRID, HEAT
from .formatting import clock
from .scenarios import CASES, EXPERIMENTS, REASONS


def number(value, digits=3):
    if value is None:
        return "Unavailable"
    if value and abs(value) < 0.5 * 10 ** -digits:
        return f"{value:.3g}"
    return f"{value:,.{digits}f}"


def money(value):
    return f"₹{number(value, 2)}"


def carbon(value):
    return "Unavailable" if value is None else f"{number(value)} kg CO₂"


def table(headers, rows):
    head = "".join(f'<th scope="col">{escape(h)}</th>' for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(x))}</td>" for x in row)
                   + "</tr>" for row in rows)
    return (f'<div class="scroll" tabindex="0"><table><thead><tr>{head}</tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


def metrics(items):
    return '<dl class="metrics">' + "".join(
        f'<div><dt>{label}</dt><dd>{value}</dd></div>' for label, value in items
    ) + '</dl>'


def select(settings, key, label, choices):
    options = ""
    for k, name in choices.items():
        selected = " selected" if getattr(settings, key) == k else ""
        prefix = f"{k} · " if key in ("case", "experiment") else ""
        options += f'<option value="{k}"{selected}>{prefix}{escape(name)}</option>'
    return f'<label>{label}<select name="{key}">{options}</select></label>'


def field(settings, key, label, low=0, high=1000000, step="any"):
    return (f'<label>{label}<input required type="number" name="{key}" min="{low}" '
            f'max="{high}" step="{step}" value="{getattr(settings, key)}"></label>')


def warnings(report):
    lines = dict.fromkeys(f'{w["rule_id"]} · {w["message"]}' for w in report["warnings"])
    if not lines:
        return ""
    return "<details><summary>Validation warnings</summary>" + "".join(
        f"<p>{escape(line)}</p>" for line in lines) + "</details>"


def movement(report):
    return " ".join(
        f'{r["machine_id"]} thermal start {clock(r["original_start_min"])} → '
        f'{clock(r["recommended_start_min"])} ({r["movement_min"]:+} min).'
        for r in report["recommendations"]
    ) or "No thermal start moved."


def recovery(report):
    data = report["summary"]
    summary = metrics([(label, number(data[key + "_kwh"], 4) + " kWh") for label, key in (
        ("Theoretical supply", "total_available_heat"), ("Demand", "total_thermal_demand"),
        ("Simulated recovery", "simulated_recovered_energy"), ("Unmet", "unmet_thermal_demand"),
        ("Unused supply", "unutilized_source_energy"))])
    pairs = table(["Route", "Potential kWh", "Allocated kWh", "Constraint / rejection"], [
        (r["source_id"] + " → " + r["consumer_id"], number(r["potential_energy_kwh"], 4),
         number(r["allocated_energy_kwh"], 4),
         ", ".join(r["rejection_reasons"] or [r["limiting_constraint"] or "None"]).replace("_", " ").lower())
        for r in report["candidates"]])
    transfers = table(["Route", "Interval", "Power kW", "Heat kWh"], [
        (r["source_id"] + " → " + r["consumer_id"], clock(r["start_min"]) + " – " + clock(r["end_min"]),
         number(r["transfer_power_kw"], 4), number(r["recovered_energy_kwh"], 4))
        for r in report["allocations"]]) if report["allocations"] else "<p>No allocated transfers.</p>"
    return summary + transfers + pairs + warnings(report)


def schedule_view(settings, report):
    form = f"""<form class="filters">
      {select(settings, 'experiment', 'Scheduling experiment', EXPERIMENTS)}
      {field(settings, 'step', 'Step · min', 1, 60, 1)}
      {field(settings, 'limit', 'Candidate limit', 1, 10000, 1)}
      <button class="apply">Run search</button></form>"""
    if not report["is_valid"]:
        return form + '<p role="alert">' + escape(report["errors"][0]["message"]) + "</p>"
    search = report["search"]
    summary = metrics([
        ("Original recovery", number(report["original_summary"]["simulated_recovered_energy_kwh"], 4) + " kWh"),
        ("Optimized recovery", number(report["optimized_summary"]["simulated_recovered_energy_kwh"], 4) + " kWh"),
        ("Absolute movement", str(report["comparison"]["total_absolute_shift_min"]) + " min"),
        ("Evaluated / candidates", f'{search["evaluated_count"]} / {search["candidate_count"]}'),
    ])
    before, after = report["original_schedule"], report["optimized_schedule"]
    timeline = table(["Machine", "Production start", "Allowed start", "Original interval", "Optimized interval", "Shift"], [
        (a.machine_id, clock(a.operation_start_min), clock(a.earliest_start_min) + " – " + clock(a.latest_start_min),
         clock(a.planned_start_min) + " – " + clock(a.planned_start_min + a.window_duration_min),
         clock(b.planned_start_min) + " – " + clock(b.planned_start_min + b.window_duration_min),
         f"{b.planned_start_min - a.planned_start_min:+} min")
        for a, b in zip(before.itertuples(), after.itertuples())])
    return f"""{form}{summary}<h2>{EXPERIMENTS[settings.experiment]} · Thermal windows</h2><p>{movement(report)} Production starts stay fixed.</p>
      {timeline}<p class="scope">{search['rejected_count']} candidates rejected. Preheating before production is disabled.
      Results cover the enumerated grid only. Pair potentials can compete for resources and cannot be added.</p>
      <details open><summary>Optimized allocations</summary>{recovery(report['optimized_recovery'])}</details>
      <details><summary>Original allocations</summary>{recovery(report['original_recovery'])}</details>"""


def trial_label(settings):
    if settings.trial:
        delay, flex = settings.trial
        return f"Hypothetical · B delayed {delay} min · D flexibility {flex} min"
    return f"Scenario {settings.case}"


def playground(settings):
    delay, flex = settings.trial or (30, 30)
    return f"""<details class="playground" {'open' if settings.trial else ''}>
      <summary>What-If Playground · Hypothetical</summary>
      <p>Start from A. Delay B and allow D to shift its thermal start from 11:30.
      Enter whole minutes from 0 to 60. Production starts stay fixed.</p>
      <form class="filters">
        <label>B delay · min<input required type="number" min="0" max="60" step="1" name="delay" value="{delay}"></label>
        <label>D flexibility · min<input required type="number" min="0" max="60" step="1" name="flex" value="{flex}"></label>
        <button class="apply">Recalculate</button>
        <button type="button" class="link" data-choice="Demo">Reset demo · A</button>
      </form></details>"""


def comparison(report, impact):
    rows = []
    for key, label in (("disrupted", "Before"), ("rescued", "After")):
        values = impact[key]["per_occurrence"]
        schedule = report[key]["schedule"]
        starts = " · ".join(f"{r.machine_id} {clock(int(r.planned_start_min))}"
                            for r in schedule.itertuples())
        rows.append((label, starts, number(report["energy"][key]["kwh"], 4),
                     money(values["net_operating_benefit_inr"]), carbon(values["net_avoided_co2_kg"])))
    return table(["Simulation", "Thermal starts", "Recovered kWh", "Estimated net", "Avoided CO₂"], rows)


def rescue_view(settings, report, impact):
    e = report["energy"]
    result = impact["incremental"]["per_occurrence"]
    status = report["classification"].replace("_", " ").capitalize()
    pct = e["rescue_percentage"]
    restored = number(e["rescued_energy"]["kwh"])
    totals = metrics([(label, number(e[key]["kwh"], 4) + " kWh") for key, label in (
        ("original", "Baseline"), ("disrupted", "Disrupted"), ("rescued", "Rescued"),
        ("lost_energy", "Lost"), ("remaining_loss", "Remaining loss"),
        ("additional_opportunity", "Additional opportunity"))])
    panels = "".join(f'<details><summary>{label} recovery</summary>{recovery(report[key]["recovery"])}</details>'
                     for label, key in (("Baseline", "original"), ("Disrupted", "disrupted"), ("Rescued", "rescued")))
    panel = f"""<section class="outcome">
        <h2>{status}</h2><p>{movement(report)}</p>
        <strong>Estimated intervention vs disruption</strong>
        <dl class="counters"><dt>Heat restored</dt><dd>{restored} kWh</dd>
        <dt>Net benefit</dt><dd>{money(result["net_operating_benefit_inr"])}</dd>
        <dt>CO₂ avoided</dt><dd>{carbon(result["net_avoided_co2_kg"])}</dd></dl>
        <p class="scope">{settings.displacement:g}% displacement · Illustrative operating costs</p>
        <button class="link" data-choice="Impact">View impact assumptions →</button></section>"""
    sequence = f"""<section class="sequence"><h2>Rescue sequence · {trial_label(settings)}</h2>
        <p>{trial_label(settings) if settings.trial else REASONS[settings.case]} {movement(report)} Production starts stay fixed.</p>
        <h3>Before vs after · Estimated per event</h3>{comparison(report, impact)}
        {totals}<p>Restored share · {'N/A' if pct is None else number(pct, 1) + '%'} ·
        Intervention gain {number(e['intervention_gain']['kwh'], 4)} kWh, including additional opportunity.</p>
        <p class="scope">Schedule-level compensation can leave the failed connection unavailable.
        The standard A preset allows D’s thermal window to start at 11:30–12:00. The original CSV allows 10:30–11:30.</p>
        {panels}</section>"""
    return panel, sequence


def threshold(data):
    if not data["available"]:
        return "Unavailable"
    if data["neutral_everywhere"]:
        return "Neutral throughout"
    if data["positive_at_zero"]:
        return "Positive even at zero"
    if data["threshold"] is None:
        return "No break-even"
    value = number(100 * data["threshold"], 3) + "%"
    if not data["neutral_achievable"]:
        return value + " · outside range"
    return value + (" · positive above" if data["positive_achievable"] else " · neutral only")


def impact_view(settings, analysis, curve, grid):
    result = analysis["incremental"]
    p = result["per_occurrence"]
    annual = result["annual_scenario_projection"]
    decision = result["break_even"]
    cfg = analysis["assumptions"]
    controls = f"""<form class="filters">
        {trial_label(settings) if settings.trial else select(settings, 'case', 'Rescue preset', CASES)}
        {select(settings, 'heat', 'Heating', HEAT)}
        {select(settings, 'grid', 'Grid reference', GRID)}
        {field(settings, 'displacement', 'Displacement %', high=100)}
        {field(settings, 'auxiliary', 'Extra electricity · kWh')}
        {field(settings, 'cost', 'Other cost · INR')}
        {field(settings, 'events', 'Events/year · 0 off', step=1)}
        <button class="apply">Apply assumptions</button></form>"""
    summary = metrics([
        ("Intervention gain", number(p["useful_recovered_thermal_energy_kwh"]) + " kWh"),
        ("Heat displaced", number(p["useful_heat_displaced_kwh"]) + " kWh"),
        ("Input avoided", number(p["avoided_input_energy_kwh"]) + " kWh"),
        ("Net operating benefit", money(p["net_operating_benefit_inr"])),
        ("Net avoided emissions", carbon(p["net_avoided_co2_kg"])),
    ])
    rows = []
    for name, stage in (("Baseline", "original"), ("Disrupted", "disrupted"),
                        ("Rescued", "rescued"), ("Incremental", "incremental")):
        item = analysis[stage]["per_occurrence"]
        rows.append((name, money(item["gross_avoided_energy_cost_inr"]),
                     money(item["auxiliary_electricity_cost_inr"]), money(item["additional_operating_cost_inr"]),
                     money(item["net_operating_benefit_inr"]), carbon(item["gross_avoided_co2_kg"]),
                     carbon(item["auxiliary_co2_kg"]), carbon(item["net_avoided_co2_kg"])))
    ledger = table(["Per event", "Gross", "Electricity", "Other", "Net", "Gross CO₂", "Auxiliary CO₂", "Net CO₂"], rows)
    both = {True: "Yes", False: "No", None: "Unavailable"}[decision["simultaneous_positive_achievable"]]
    limits = metrics([("Financial", threshold(decision["financial"])),
                      ("Environmental", threshold(decision["environmental"])),
                      ("Both positive achievable", both)])
    projection = "Enter an explicit annual event count to project repeated identical interventions."
    if annual:
        projection = (f'{settings.events:,} hypothetical events · {money(annual["net_operating_benefit_inr"])} net · '
                      f'{carbon(annual["net_avoided_co2_kg"])} net avoided. No measured annual savings.')
    unavailable = "" if result["emissions_available"] else "Grid factor missing. Affected CO₂ estimates are unavailable."
    source = ("CEA v22.0, Table S, FY 2025–26 weighted average · 0.675 kg CO₂/kWh (India)."
              if settings.grid == "cea" else "No grid reference supplied.")
    gas = "Natural gas · IPCC 2006 Vol. 2 Ch. 2 Table 2.3 · 0.20196 kg CO₂/kWh fuel." if settings.heat == "gas" else ""
    values = table(["Displacement", "Net INR", "Net CO₂"], [
        (str(x) + "%", money(y["net_operating_benefit_inr"]), carbon(y["net_avoided_co2_kg"])) for x, y in curve])
    gas_grid = table(["Efficiency", "INR/kWh", "Events", "Annual net INR"], [
        (f'{r["heating_efficiency"]:.0%}', r["energy_price_inr_per_kwh"], r["annual_occurrences"],
         money(r["annual_scenario_projection"]["net_operating_benefit_inr"])) for r in grid])
    return f"""{controls}<h2>{trial_label(settings)} · Rescued minus disrupted</h2>
      <p>Applied displacement {settings.displacement:g}% · {HEAT[settings.heat]} · Grid factor {GRID[settings.grid]}</p>{summary}
      <p>Only a recommended intervention incurs the entered incremental costs. Gain includes additional opportunity once. {unavailable}</p>
      {ledger}<h2>Break-even displacement</h2>{limits}
      <h2>Annual scenario</h2><p>{projection}</p>
      <h2>Reference factors and assumptions</h2>
      <p>{gas} {source} Published factors are reference values. Hypothetical heating price ₹{cfg['energy_price_inr_per_kwh']:g}/kWh,
      efficiency {cfg['heating_efficiency']:.0%} and auxiliary tariff ₹8/kWh. Industrial performance is unverified.</p>
      <details><summary>Displacement sensitivity · selected costs</summary>{values}</details>
      <details><summary>36 gas scenarios · zero overhead, selected displacement</summary>{gas_grid}</details>"""
