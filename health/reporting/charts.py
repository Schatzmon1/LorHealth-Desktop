"""Charts for the correlation analysis. Matplotlib only, no Qt, no network.

Two views, answering different questions:

* `forest_plot`  — across many food→symptom pairs: how big is each risk
  difference, how wide is its interval, and which survive correction. Pairing a
  point estimate with its interval is the point; a bar chart of "correlation
  strength" hides exactly the uncertainty that matters.
* `day_ribbon`   — for one pair: every day as a column, showing exposure,
  symptom-in-window, and *no data*. Unlogged days are drawn as a distinct grey
  rail rather than left blank, because a blank reads as "no symptom".
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

from ..analytics.exposure import ExposureResult
from ..domain.timeutil import day_range

LEVEL_STYLE = {
    "repeated_association": ("#8c2f39", "repeats"),
    "possible_association": ("#b08820", "possible"),
    "no_clear_pattern": ("#6f7b87", "no pattern"),
    "insufficient_data": ("#c9d3db", "too few"),
}
TEXT = "#12181f"
MUTED = "#76828e"
GRID = "#e9edf1"


def _short(text: str, n: int = 26) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def forest_plot(results: list[ExposureResult], path, *, title: str = "",
                max_pairs: int = 10) -> dict:
    rows = results[:max_pairs]
    if not rows:
        raise ValueError("no results to plot")
    height = 1.5 + 0.44 * len(rows)
    fig, ax = plt.subplots(figsize=(9.2, height), dpi=200)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    ys = list(range(len(rows)))
    for y, r in zip(ys, rows):
        colour, _ = LEVEL_STYLE.get(r.level, ("#6f7b87", r.level))
        lo = min(r.ci_low, r.risk_diff)
        hi = max(r.ci_high, r.risk_diff)
        ax.plot([lo, hi], [y, y], color=colour, lw=2.2, solid_capstyle="butt",
                zorder=2, alpha=0.85)
        ax.plot([lo, lo], [y - 0.13, y + 0.13], color=colour, lw=1.4, zorder=2)
        ax.plot([hi, hi], [y - 0.13, y + 0.13], color=colour, lw=1.4, zorder=2)
        ax.plot([r.risk_diff], [y], "o", ms=6.5, color=colour,
                markerfacecolor=colour, zorder=3)

    ax.axvline(0, color=TEXT, lw=1.0, ls=(0, (4, 3)), zorder=1)
    ax.set_yticks(ys)
    ax.set_yticklabels([f"{_short(r.food, 22)} → {_short(r.symptom, 16)}"
                        for r in rows], fontsize=8.5, color=TEXT)
    ax.invert_yaxis()
    ax.set_xlim(-1.02, 1.02)
    ax.set_xlabel("risk difference in symptom days (exposed − unexposed), 95% CI",
                  fontsize=8.5, color=MUTED)
    ax.grid(axis="x", color=GRID, lw=0.8, zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(axis="y", length=0, pad=6)
    ax.tick_params(axis="x", colors=MUTED, labelsize=7.5)

    for y, r in zip(ys, rows):
        q = "—" if r.q_value is None else f"{r.q_value:.3f}"
        ax.text(1.04, y, f"{r.exposed_with}/{r.exposed_days} vs "
                         f"{r.unexposed_with}/{r.unexposed_days}",
                fontsize=7.2, color=MUTED, va="center", transform=ax.get_yaxis_transform())
        ax.text(1.36, y, f"p {r.p_value:.3f}  q {q}",
                fontsize=7.2, color=MUTED, va="center", transform=ax.get_yaxis_transform())

    if title:
        ax.set_title(title, fontsize=9.5, color=TEXT, loc="left", pad=10)
    fig.text(0.005, 0.005,
             "Association in recorded days, not causation. Intervals exclude zero "
             "only where the bar clears the dashed line.",
             fontsize=6.6, color=MUTED)
    fig.tight_layout(rect=(0, 0.02, 1, 1))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, facecolor=fig.get_facecolor())
    plt.close(fig)
    return {"path": str(out), "pairs": len(rows)}


def day_ribbon(con, food: str, symptom: str, start: str, end: str,
               lag_hours: float, path, *, title: str = "") -> dict:
    """Every day as a column: exposure, symptom in window, or no data."""
    days = [date.fromisoformat(d) for d in day_range(start, end)]
    logged = {r[0] for r in con.execute(
        """select distinct e.local_date from health_event e
           join meal_item mi on mi.event_id = e.event_id
           where e.event_type='meal' and e.deleted_at_utc is null
             and mi.voided_at_utc is null and e.local_date between ? and ?""",
        (start, end))}
    intakes = {}
    for r in con.execute(
            """select e.local_date, e.occurred_at_utc from health_event e
               join meal_item mi on mi.event_id = e.event_id
               where e.deleted_at_utc is null and mi.voided_at_utc is null
                 and mi.food_name_snapshot like ?
                 and e.local_date between ? and ?""",
            (f"%{food}%", start, end)):
        intakes.setdefault(r["local_date"], []).append(r["occurred_at_utc"])
    from ..domain.timeutil import parse_utc
    symptoms = [parse_utc(r["occurred_at_utc"]) for r in con.execute(
        """select e.occurred_at_utc from health_event e
           join symptom_event s on s.event_id = e.event_id
           where e.deleted_at_utc is null and s.symptom_name like ?
             and e.local_date between ? and ?""",
        (f"%{symptom}%", start, end))]

    window = timedelta(hours=lag_hours)
    cols = len(days)
    fig_w = max(6.0, min(22.0, cols * 0.115))
    fig, ax = plt.subplots(figsize=(fig_w, 2.5), dpi=200)
    fig.patch.set_facecolor("white")

    exp_c, sym_c, nod_c = "#0b5f52", "#8c2f39", "#e9edf1"
    for i, d in enumerate(days):
        iso = d.isoformat()
        if iso not in logged:
            ax.add_patch(Rectangle((i + 0.08, 0.05), 0.84, 1.9, facecolor=nod_c,
                                   edgecolor="none"))
            continue
        hit = False
        if iso in intakes:
            ax.add_patch(Rectangle((i + 0.08, 1.0), 0.84, 0.95, facecolor=exp_c,
                                   edgecolor="none"))
            hit = any(any(parse_utc(t) <= s <= parse_utc(t) + window
                          for s in symptoms) for t in intakes[iso])
        if hit or (iso not in intakes and any(
                s.date().isoformat() == iso for s in symptoms)):
            ax.add_patch(Rectangle((i + 0.08, 0.05), 0.84, 0.9, facecolor=sym_c,
                                   edgecolor="none"))

    labels = [d.strftime("%d") for d in days if d.weekday() == 0]
    ticks = [i for i, d in enumerate(days) if d.weekday() == 0]
    ax.set_xticks(ticks)
    ax.set_xticklabels([d.strftime("%d %b") for d, i in zip(days, range(len(days)))
                        if d.weekday() == 0], fontsize=6.5, color=MUTED)
    ax.set_yticks([1.48, 0.5])
    ax.set_yticklabels([_short(food, 18), _short(symptom, 18)], fontsize=7.5,
                       color=TEXT)
    ax.set_xlim(0, cols)
    ax.set_ylim(0, 2.0)
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.tick_params(length=0, pad=4)
    if title:
        ax.set_title(title, fontsize=9.5, color=TEXT, loc="left", pad=10)

    handles = [plt.Rectangle((0, 0), 1, 1, facecolor=exp_c, edgecolor="none"),
               plt.Rectangle((0, 0), 1, 1, facecolor=sym_c, edgecolor="none"),
               plt.Rectangle((0, 0), 1, 1, facecolor=nod_c, edgecolor="none")]
    ax.legend(handles, [f"{food} logged", f"{symptom} within {lag_hours:g} h",
                        "no data — excluded, not 'no symptom'"],
              loc="upper center", bbox_to_anchor=(0.5, 1.34), ncol=3, frameon=False,
              fontsize=6.8, labelcolor=TEXT, handlelength=1.1, handleheight=0.9)
    fig.tight_layout()
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, facecolor=fig.get_facecolor())
    plt.close(fig)
    return {"path": str(out), "days": cols, "logged": len(logged),
            "exposed": len([d for d in intakes if d in logged]),
            "unlogged": cols - len(logged)}
