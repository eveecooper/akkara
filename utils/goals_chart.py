"""
utils/goals_chart.py — Chart generation for /my-stats
───────────────────────────────────────────────────────
Generates a PNG image showing 30-day goal completion history.
Returns a discord.File object ready to send.
"""

import io
import discord
import matplotlib
matplotlib.use("Agg")  # Non-interactive backend — required for bots
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from datetime import date, timedelta

# ── Color palette ─────────────────────────────────────────────────────────────
COLOR_DONE    = "#57F287"  # Discord green
COLOR_PENDING = "#FEE75C"  # Discord yellow
COLOR_SKIPPED = "#EB459E"  # Discord pink
COLOR_NA      = "#4F545C"  # Discord dark grey
COLOR_BG      = "#2B2D31"  # Discord dark background
COLOR_TEXT    = "#DCDDDE"  # Discord light text


def generate_stats_chart(username: str, entries: list[dict], stats: dict) -> discord.File:
    """
    Generate a 30-day completion chart.
    Returns a discord.File ready to attach to a message.
    """
    today = date.today()
    days = [(today - timedelta(days=i)) for i in range(29, -1, -1)]

    # Build a lookup from date string → status
    status_map = {e["date"]: e["status"] for e in entries}

    # Assign colors per day
    colors = []
    for d in days:
        status = status_map.get(d.isoformat(), "none")
        if status == "done":
            colors.append(COLOR_DONE)
        elif status == "pending":
            colors.append(COLOR_PENDING)
        elif status == "skipped":
            colors.append(COLOR_SKIPPED)
        elif status == "na":
            colors.append(COLOR_NA)
        else:
            colors.append("#23272A")  # No data

    # ── Build figure ──────────────────────────────────────────────────────────
    fig, (ax_bar, ax_stats) = plt.subplots(
        1, 2,
        figsize=(12, 4),
        gridspec_kw={"width_ratios": [3, 1]},
        facecolor=COLOR_BG,
    )

    # ── Bar chart (left panel) ─────────────────────────────────────────────────
    ax_bar.set_facecolor(COLOR_BG)
    x = range(len(days))
    bars = ax_bar.bar(x, [1] * len(days), color=colors, width=0.8, edgecolor="none")

    # X-axis labels — show every 5th day
    ax_bar.set_xticks([i for i in range(0, 30, 5)])
    ax_bar.set_xticklabels(
        [days[i].strftime("%b %d") for i in range(0, 30, 5)],
        color=COLOR_TEXT, fontsize=8,
    )
    ax_bar.set_yticks([])
    ax_bar.set_xlim(-0.5, 29.5)
    ax_bar.set_ylim(0, 1.4)
    ax_bar.set_title(f"📅 {username}'s Last 30 Days", color=COLOR_TEXT, fontsize=13, pad=12)
    for spine in ax_bar.spines.values():
        spine.set_visible(False)

    # Legend
    legend_items = [
        mpatches.Patch(color=COLOR_DONE,    label="✅ Done"),
        mpatches.Patch(color=COLOR_PENDING, label="⏳ Pending"),
        mpatches.Patch(color=COLOR_SKIPPED, label="⏭ Skipped"),
        mpatches.Patch(color=COLOR_NA,      label="— No response"),
    ]
    ax_bar.legend(
        handles=legend_items, loc="upper left",
        facecolor=COLOR_BG, labelcolor=COLOR_TEXT,
        fontsize=8, framealpha=0.5,
    )

    # ── Stats panel (right panel) ─────────────────────────────────────────────
    ax_stats.set_facecolor(COLOR_BG)
    ax_stats.axis("off")

    stat_lines = [
        ("Completion Rate", f"{stats['completion_rate']}%"),
        ("Current Streak",  f"{stats['current_streak']} days 🔥"),
        ("Goals Set",       str(stats['total_set'])),
        ("Goals Done",      str(stats['total_done'])),
    ]

    y = 0.85
    for label, value in stat_lines:
        ax_stats.text(0.1, y, label, color="#72767D", fontsize=9, transform=ax_stats.transAxes)
        ax_stats.text(0.1, y - 0.1, value, color=COLOR_TEXT, fontsize=13, fontweight="bold", transform=ax_stats.transAxes)
        y -= 0.25

    plt.tight_layout(pad=1.5)

    # ── Save to buffer and return as discord.File ─────────────────────────────
    buf = io.BytesIO()
    plt.savefig(buf, format="png", facecolor=COLOR_BG, dpi=150)
    buf.seek(0)
    plt.close(fig)

    return discord.File(buf, filename="stats.png")
