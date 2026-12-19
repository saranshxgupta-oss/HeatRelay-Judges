"""Run from the repository root with python -m streamlit run app.py."""

import json
from html import escape
from io import BytesIO

import pandas as pd
import streamlit as st

from dashboard import charts, prediction_lab, storage_view, theme, uncertainty, views
from dashboard.analytics import Settings, assess, sensitivity
from dashboard.coordinator import ScheduleError, prepare
from dashboard.scenarios import CASES, optimize
from dashboard.shell import DEMO, render
from dashboard.state import View

st.set_page_config(page_title="HeatRelay", layout="wide")
st.html(theme.HOST_STYLE)
assets = DEMO.parents[1] / "static"
required = [DEMO, DEMO.with_name("historical_batches.csv")]
required.extend(assets / name for name in (
    "deck.svg", "relay.svg", "cooling.png", "discharge.png", "exchanger.png",
    "preheat.png", "wash.png", "fonts/plex-mono-500.woff2",
    "fonts/plex-sans-400.woff2", "fonts/plex-sans-600.woff2", "fonts/plex-sans-700.woff2",
))
missing = [p.name for p in required if not p.is_file()]
if missing:
    st.warning("Missing local demo files · " + ", ".join(missing))
session = st.session_state


def select():
    event = session.shell.choice
    # Streamlit may dispatch the same component trigger to prior callbacks
    # before the next script run. Apply a user action once per rerun.
    if session.get("handled_choice") == event:
        return
    session.handled_choice = event
    if event == "Demo":
        session.buffer_case = None
        session.buffer_index = 0
        session.preview = None
        session.reveal = session.show_band = False
        session.comparison.clear()
        session.settings = Settings()
        session.view = View()
        session.demo_revision += 1
        session.batch = prediction_lab.Batch()
        return
    if session.view.page == "Schedule" and event in ("CompareShort", "CompareLong", "Reveal"):
        session.reveal = event == "Reveal"
        if not session.reveal:
            session.preview = event.removeprefix("Compare")
        return
    if session.view.page == "Lab" and event == "Band":
        session.show_band = not session.show_band
        return
    if isinstance(event, str) and event.startswith("{"):
        try:
            fields = json.loads(event)
            if (session.view.page == "Schedule" and isinstance(fields, dict)
                    and set(fields) == {"storage", "step"}):
                case, step = fields["storage"], fields["step"]
                if (case is not None and case not in storage_view.CASES
                        or type(step) is not int or not 0 <= step < 4):
                    raise ValueError
                session.buffer_case, session.buffer_index = case, step
                return
            if session.view.page == "Lab":
                if set(fields) != {"machine", "shift", "volume", "temperature"} or not all(
                    isinstance(v, str) and len(v) <= 64 for v in fields.values()
                ):
                    raise ValueError
                session.batch = prediction_lab.Batch(**fields)
            else:
                session.settings = session.settings.update(fields)
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            session.invalid = True
    else:
        session.view = session.view.select(event)


def lab(view):
    try:
        history = DEMO.with_name("historical_batches.csv").read_bytes()
        if session.get("history") != history:
            session.pop("band_model", None)
            session.model_report = prediction_lab.train(history)
            session.history = history
        body = prediction_lab.render_lab(*session.model_report, session.batch)
        label = "Hide interval" if session.show_band else "Preview uncertainty interval"
        body += f'<button class="link" data-choice="Band">{label}</button>'
        if session.show_band:
            if "band_model" not in session:
                session.band_model = uncertainty.calibrate(history)
            body += '<section class="band">' + uncertainty.band(session.band_model, session.batch) + '</section>'
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        body = '<p role="alert">Prediction unavailable. Check the local historical batches.</p>'
    return dict(markup=render(view, analysis=body), snapshots={}, independent=True), None


def dashboard(source, view, settings):
    key = (source, settings.case, settings.trial)
    if session.get("source") != key:
        session.pop("bundle", None)
        session.bundle = prepare(source, settings.case, settings.trial)
        session.source = key
    reports, snapshots = session.bundle
    frame = pd.read_csv(BytesIO(source))
    rows = frame.set_index("machine_id").to_dict("index")
    rescue = reports["rescue"]
    figure = analysis = None
    parts = ()
    if view.page == "Schedule":
        report = optimize(frame, settings.experiment, settings.step, settings.limit)
        analysis = ('<button class="link" data-choice="Lab">Prediction Lab · Independent production study →</button>'
                    + views.schedule_view(settings, report))
        if report["is_valid"]:
            figure = charts.timeline(report)
            try:
                analysis += uncertainty.comparison(source, session.preview, session.reveal, session.comparison)
            except (ValueError, KeyError, ArithmeticError):
                session.comparison.clear()
                analysis += '<p role="alert">Comparison unavailable. Check the example inputs.</p>'
            try:
                analysis += storage_view.render(frame, session.buffer_case, session.buffer_index)
            except (ValueError, KeyError, ArithmeticError):
                analysis += '<p role="alert">Storage replay unavailable. Check the A and D inputs.</p>'
    elif view.page in ("Factory", "Impact"):
        result = assess(rescue, settings)
        if view.page == "Impact":
            curve, grid = sensitivity(rescue, settings)
            analysis = views.impact_view(settings, result, curve, grid)
            figure = charts.displacement(curve)
        else:
            preset = views.select(settings, "case", "Rescue scenario", CASES)
            controls = f'<form class="preset">{preset}<span>{views.REASONS[settings.case]}</span><button type="button" class="demo" data-choice="Demo" title="Restore Scenario A and default inputs across all pages">Reset demo · A</button></form>'
            if settings.trial:
                controls = '<button class="link" data-choice="Demo">Reset demo · A</button>'
            parts = (controls, *views.rescue_view(settings, rescue, result), views.playground(settings))
    markup = render(view, rows, factory_parts=parts, analysis=analysis)
    return dict(markup=markup, snapshots=snapshots), figure


session.pop("handled_choice", None)
session.setdefault("demo_revision", 0)
session.setdefault("comparison", {})
session.setdefault("buffer_case", None)
session.setdefault("buffer_index", 0)
session.setdefault("preview", None)
session.setdefault("show_band", False)
session.setdefault("reveal", False)
session.setdefault("batch", prediction_lab.Batch())
session.setdefault("view", View())
session.setdefault("settings", Settings())
shell = st.components.v2.component(
    "heatrelay_shell", html='<div id="workspace"></div>', css=theme.CSS, js=theme.JS
)
try:
    if session.view.page == "Lab":
        payload, chart = lab(session.view)
    else:
        payload, chart = dashboard(DEMO.read_bytes(), session.view, session.settings)
    payload["demo"] = session.demo_revision
except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as error:
    session.pop("source", None)
    session.pop("bundle", None)
    chart = None
    detail = escape(str(error)) if isinstance(error, ScheduleError) else "Check inputs and validation."
    payload = dict(markup=f'<p role="alert">Analysis unavailable. {detail}</p>',
                   snapshots={})
if session.pop("invalid", False):
    st.warning("Invalid settings. Previous assumptions retained.")
shell(key="shell", data=payload, on_choice_change=select)
if chart is not None:
    st.plotly_chart(chart, theme=None, config={"displaylogo": False, "scrollZoom": False})
