"""Factory, navigation and analysis page shell."""

import csv
from html import escape
from pathlib import Path

from .formatting import clock, volume
from .navigation import NOTES, PAGES
from .state import MACHINES, View

DEMO = Path(__file__).resolve().parents[1] / "data" / "demo_schedule.csv"


try:
    EQUIPMENT = Path(__file__).with_name("equipment.svg").read_text(encoding="utf-8")
except (OSError, UnicodeError):
    EQUIPMENT = ""


def demo_rows():
    with DEMO.open(encoding="utf-8-sig", newline="") as stream:
        return {row["machine_id"]: row for row in csv.DictReader(stream)}


def header(view):
    current = "Schedule" if view.page == "Lab" else view.page
    links = "".join(
        f'<button data-choice="{page}" aria-current="{("page" if page == current else "false")}">{page}</button>'
        for page in PAGES
    )
    title, subtitle = (("Prediction Lab", "Independent production duration experiment · Synthetic batches")
                       if view.page == "Lab" else PAGES[current])
    return f"""
    <header>
      <strong><img alt="" src="app/static/relay.svg" width="42" height="34">HeatRelay</strong>
      <nav aria-label="Workspace">{links}</nav>
      <span class="mode">Simulation</span>
    </header>
    <div class="heading"><h1>{title}</h1><div>{subtitle}</div></div>"""


def machine_button(key, row, selected):
    name = escape(row["process_type"])
    return f"""
    <button class="pick machine-{key}" data-choice="{key}" aria-pressed="{str(selected).lower()}"
            aria-label="Machine {key}, {name}"><span>{key}<b> · {name}</b></span></button>"""


def factory(view, rows, controls="", panel="", sequence="", playground=""):
    if not EQUIPMENT:
        return (controls + '<p role="alert">Factory artwork unavailable (equipment.svg). '
                'Use the recovery tables below.</p>' + panel + sequence)
    machines = "".join(machine_button(k, rows[k], view.machine == k) for k in MACHINES)
    row = rows[view.machine]
    return f"""
    {controls}
    <div class="workspace">
      <div class="factory-tools">
        {playground}
        <button class="tour">Judge walkthrough</button>
        <button class="expand" aria-pressed="false">Fullscreen</button>
        <button class="skip" hidden>Skip</button>
        <span class="guide" role="status"></span>
      </div>
      <section class="visual" aria-label="Simulated heat transfer. Fans and particle motion are illustrative.">
        <div class="scene" title="Decorative fans · Particle speed illustrates relative transfer power">
          <img src="app/static/deck.svg" alt="">
          {EQUIPMENT}
          {machines}
        </div>
      </section>
      <section class="detail">
        {panel}
        <section class="player" aria-label="Simulation playback">
          <label class="route">Compare stage<select class="scenario"></select></label>
          <div class="readout"><time></time><span class="status" role="status"></span></div>
          <input type="range" step="1" aria-label="Simulation time">
          <div class="tools">
            <button class="prev" aria-label="Previous event">|‹</button>
            <button class="play">Play</button>
            <button class="next" aria-label="Next event">›|</button>
            <button class="replay">Replay</button><button class="reset">Reset</button>
          </div>
          <div class="settings">
            <label>Speed <select class="speed" aria-label="Simulated minutes per second">
              <option>1</option><option selected>5</option><option>10</option><option>30</option>
            </select> min/s</label>
            <label><input type="checkbox" class="reduce"> Reduce motion</label>
          </div>
          <div class="activity" role="status"></div>
          <div class="change" role="status"></div>
          <div class="shift" hidden><span class="shift-label"></span>
            <div class="shift-track" aria-hidden="true"><i class="old-slot"></i><i class="new-slot"></i><b></b></div>
          </div>
          <div class="stage-total"></div>
        </section>
        <details class="inspection">
        <summary>Machine inputs · <span class="selected-name">{view.machine} · {escape(row["process_type"])}</span></summary>
        <div class="machine-info" aria-live="polite">
        <div class="eyebrow">Machine {view.machine} · {escape(row["role"])}</div>
        <h2>{escape(row["process_type"])}</h2>
        <dl>
          <dt>Water volume</dt><dd class="litres">{volume(int(row["water_volume_l"]))}</dd>
          <dt>Initial temperature</dt><dd>{int(row["initial_temp_c"])} °C</dd>
          <dt>Target temperature</dt><dd>{int(row["target_temp_c"])} °C</dd>
          <dt>Thermal window</dt><dd>{int(row["window_duration_min"])} min</dd>
        </dl>
        <p class="scope">Thermal interval <span class="interval"></span></p>
        </div>
        </details>
        <button class="action" data-choice="Schedule">Explore scheduling <span aria-hidden="true">→</span></button>
      </section>
    </div>{sequence}"""


def schedule(rows):
    body = "".join(
        f'<tr><th scope="row">{key}</th>'
        f'<td>{clock(int(rows[key]["operation_start_min"]))}</td>'
        f'<td>{clock(int(rows[key]["planned_start_min"]))}</td></tr>'
        for key in sorted(MACHINES)
    )
    return f"""<table aria-label="Original demo start times">
      <thead><tr><th>Machine</th><th>Production start</th><th>Thermal start</th></tr></thead>
      <tbody>{body}</tbody></table>"""


def render(view: View, rows=None, *, factory_parts=(), analysis=None) -> str:
    if view.page == "Factory":
        body = factory(view, demo_rows() if rows is None else rows, *factory_parts)
    elif analysis is not None:
        body = f'<section class="analysis">{analysis}</section>'
    elif view.page == "Schedule":
        body = schedule(demo_rows() if rows is None else rows)
    else:
        body = "".join(
            f'<section class="note"><h2>{title}</h2><p>{text}</p></section>'
            for title, text in NOTES[view.page]
        )
    return f"""<div class="shell">{header(view)}{body}
        <footer>Synthetic demonstration · No measured plant data</footer></div>"""
