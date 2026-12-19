"""Interactive companions to the accessible numerical tables."""

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .formatting import clock
from .theme import PALETTE


def style(fig, title):
    fig.update_layout(
        title=title, title_font_size=15, height=400, margin=dict(l=70, r=24, t=68, b=48),
        paper_bgcolor=PALETTE["canvas"], plot_bgcolor=PALETTE["panel"],
        font=dict(family="IBM Plex Sans", color=PALETTE["ink"]),
        legend=dict(orientation="h", y=-0.25, font_size=11),
    )
    fig.update_xaxes(gridcolor=PALETTE["line"])
    fig.update_yaxes(gridcolor=PALETTE["line"], automargin=True, title_standoff=10)
    return fig


def timeline(result):
    fig = go.Figure()
    times = []
    for key, colour in (("original", "copper"), ("optimized", "green")):
        frame = result[key + "_schedule"]
        starts = list(frame.planned_start_min)
        lengths = list(frame.window_duration_min)
        ends = [s + d for s, d in zip(starts, lengths)]
        times.extend(starts + ends)
        fig.add_bar(name=key.title(), orientation="h", y=list(frame.machine_id),
                    x=lengths, base=starts, marker_color=PALETTE[colour],
                    customdata=[f"{clock(a)} – {clock(b)}" for a, b in zip(starts, ends)],
                    hovertemplate="%{y} · %{customdata}<extra>%{fullData.name}</extra>")
    # Keep tick spacing legible on narrow zoomed screens. Exact endpoints
    # remain available in the interval table and bar hover labels.
    ticks = list(range(((min(times) + 59) // 60) * 60, max(times) + 1, 60))
    fig.update_layout(barmode="group")
    fig.update_yaxes(autorange="reversed")
    fig.update_xaxes(tickvals=ticks, ticktext=[clock(x) for x in ticks], tickangle=-60, automargin=True)
    return style(fig, "Thermal windows")


def displacement(curve):
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True)
    for index, (key, unit, colour) in enumerate([
        ("net_operating_benefit_inr", "Net INR", "green"),
        ("net_avoided_co2_kg", "Net kg CO₂", "copper")
    ], 1):
        values = [p[key] for _, p in curve]
        if all(v is None for v in values):
            fig.add_annotation(text="CO₂ unavailable", x=50, y=0, showarrow=False, row=index, col=1)
        fig.add_scatter(x=[x for x, _ in curve], y=values, name=unit,
                        line_color=PALETTE[colour], row=index, col=1)
        fig.update_yaxes(title_text=unit, row=index, col=1)
    fig.update_xaxes(ticksuffix="%", tickvals=[0, 50, 100], automargin=True)
    fig.update_layout(showlegend=False)
    return style(fig, "Displacement per event")
