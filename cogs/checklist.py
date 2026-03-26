"""
cogs/checklist.py — Checklist items, timers, and stopwatches for daily goals
──────────────────────────────────────────────────────────────────────────────
Commands:
  /checklist add <text>         — Add an item to today's checklist
  /checklist set <items>        — Set all items at once (comma-separated, replaces existing)
  /checklist show               — Show interactive checklist with toggle buttons
  /checklist remove <number>    — Remove item by number 
  /checklist clear              — Clear all items
  /checklist done <number>      — Mark item as done by number

  /timer start <minutes> [item] — Start a countdown timer for your goal or a checklist item
  /timer cancel                 — Cancel your active timer or stopwatch

  /stopwatch start [item]       — Start a stopwatch with hourly check-ins
  /stopwatch stop               — Stop stopwatch and record elapsed time

  /log-time <minutes> [item]    — Manually record or overwrite time (whole goal or specific item)

Timer/stopwatch behavior:
  - Check-ins are sent via DM; falls back to #bot-commands if DMs are closed
  - Timer: on expiry, prompts Done or Need More Time; extends and rechecks until done
  - No response within 5 hours of any check-in = timer abandoned, no time recorded
  - Stopwatch: hourly check-ins; /stopwatch stop records elapsed time immediately
  - Times stored in whole minutes, displayed as Xh Ym
"""

import asyncio
import discord
from discord import app_commands
from discord.ext import commands
from datetime import datetime

from utils import goals_store
from utils import user_prefs
from utils.user_prefs import AKKARA_BOT_CHANNEL_ID
from utils.constants import EPHEMERAL_TTL

CHECKLIST_GUIDE = """
**📋 Checklist — How it works**

Break your daily goal into smaller steps, track time on each one, and check them off as you go.

**Setting up your checklist:**
• `/checklist set Read docs, Write tests, Deploy` — set all items at once (comma-separated)
• `/checklist add Read docs` — add one item at a time
• `/checklist remove 2` — remove item #2
• `/checklist clear` — clear all items
• `/checklist show` — view your checklist with clickable ☐/✅ toggle buttons
• `/checklist done` — mark an item as done by number (e.g. `/checklist done 1`) 

**Tracking time:**
• `/timer start 25` — start a 25-min countdown (classic pomodoro)
• `/timer start 25 item:2` — track time for item 2 specifically
• `/stopwatch start` — track freely; bot checks in every hour
• `/stopwatch start item:3` — stopwatch for a specific item
• `/stopwatch stop` — stop and record elapsed time
• `/log-time 45` — manually record time for your goal
• `/log-time 20 item:1` — manually record time for item 1
• `/timer cancel` — cancel timer/stopwatch without recording

**Timer check-in behavior:**
When time's up, the bot asks if you're done or need more time.
If you need more time, pick an extension and it checks in again.
No response within 5 hours → timer is abandoned, time is **not** recorded.

**Stopwatch behavior:**
Checks in every hour. Use `/stopwatch stop` any time to record immediately.
No response to a check-in within 5 hours → stopped, time **not** recorded.
""".strip()
CHECKIN_TIMEOUT = 18000        # 5 hours to respond to a check-in
STOPWATCH_INTERVAL = 3600    # 1 hour between stopwatch check-ins


# ── Helpers ───────────────────────────────────────────────────────────────────

def fmt_time(minutes: int) -> str:
    if minutes == 0:
        return "0 min"
    if minutes < 60:
        return f"{minutes} min"
    h, m = divmod(minutes, 60)
    return f"{h}h {m}m" if m else f"{h}h"


def round_minutes(seconds: float) -> int:
    return round(seconds / 60)


# ── Timer session ─────────────────────────────────────────────────────────────

class TimerSession:
    def __init__(self, guild_id: int, user_id: int, mode: str, item_index: int | None):
        self.guild_id = guild_id
        self.user_id = user_id
        self.mode = mode              # "timer" | "stopwatch"
        self.item_index = item_index  # None = whole goal; 0-based
        self.started_at = datetime.now()
        self.accumulated_min = 0      # timer: total elapsed across all periods
        self.duration_min: int | None = None
        self.task: asyncio.Task | None = None
        self._event = asyncio.Event()
        self._result = None           # "done" | "no_record" | "continue" | int (extend) | "timeout"

    def set_result(self, value) -> bool:
        """Set result if not already set. Returns True if this was the first setter."""
        if self._result is None:
            self._result = value
            self._event.set()
            return True
        return False

    def reset(self):
        self._event = asyncio.Event()
        self._result = None


# ── Checklist embed + view ────────────────────────────────────────────────────

def build_checklist_embed(entry: dict) -> discord.Embed:
    checklist = entry.get("checklist", [])
    has_times = any(item.get("time_minutes") for item in checklist)
    checklist_total_time = sum(item.get("time_minutes") or 0 for item in checklist) if has_times else None
    goal_time = entry.get("time_minutes") or checklist_total_time

    embed = discord.Embed(
        title="📋 Checklist",
        description=f"*\nToday's Goal:** {entry.get('goal_text', '')}",
        color=discord.Color.blurple(),
    )

    if not checklist:
        embed.add_field(name="No items yet", value="Use `/checklist add` to add items.", inline=False)
    else:
        lines = []
        for i, item in enumerate(checklist):
            icon = "✅" if item["done"] else "☐"
            time_str = f"  ⏱️ {fmt_time(item['time_minutes'])}" if item.get("time_minutes") else ""
            lines.append(f"{icon} **{i + 1}.** {item['text']}{time_str}")

        done_count = sum(1 for item in checklist if item["done"])
        embed.add_field(name="\u200b", value="\n".join(lines), inline=False)

        footer = f"Progress: {done_count}/{len(checklist)} done"
        if goal_time:
            footer += f"  •  Time logged: {fmt_time(goal_time)}"
        embed.set_footer(text=footer)

    return embed


class ChecklistView(discord.ui.View):
    """One toggle button per checklist item. Edits the message in-place on click."""

    def __init__(self, guild_id: int, user_id: int, checklist: list[dict]):
        super().__init__(timeout=600)
        self.guild_id = guild_id
        self.user_id = user_id
        self._build(checklist)

    def _build(self, checklist: list[dict]):
        self.clear_items()
        for i, item in enumerate(checklist[:25]):
            label = item["text"]
            if len(label) > 70:
                label = label[:67] + "..."
            label = f"{'✅' if item['done'] else '☐'} {label}"
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.success if item["done"] else discord.ButtonStyle.secondary,
                custom_id=f"cl_toggle_{i}",
                row=i // 5,
            )
            btn.callback = self._make_cb(i)
            self.add_item(btn)

    def _make_cb(self, index: int):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id != self.user_id:
                await interaction.response.send_message("This isn't your checklist!", ephemeral=True, delete_after=EPHEMERAL_TTL)
                return
            new_state = goals_store.toggle_checklist_item(self.guild_id, self.user_id, index)
            if new_state is None:
                await interaction.response.send_message("Item not found.", ephemeral=True, delete_after=EPHEMERAL_TTL)
                return
            entry = goals_store.get_today_goal(self.guild_id, self.user_id)
            checklist = entry.get("checklist", []) if entry else []
            self._build(checklist)
            embed = build_checklist_embed(entry) if entry else discord.Embed(title="No goal set.")
            await interaction.response.edit_message(embed=embed, view=self)
        return callback


# ── Timer check-in views ──────────────────────────────────────────────────────

class TimerCheckinView(discord.ui.View):
    def __init__(self, session: TimerSession):
        super().__init__(timeout=CHECKIN_TIMEOUT)
        self.session = session

    def _disable_all(self):
        for child in self.children:
            child.disabled = True

    @discord.ui.button(label="✅ Done!", style=discord.ButtonStyle.success)
    async def done(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.session.user_id:
            await interaction.response.send_message("This isn't your timer!", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        if not self.session.set_result("done"):
            return
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="⏳ Need more time", style=discord.ButtonStyle.secondary)
    async def extend(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.session.user_id:
            await interaction.response.send_message("This isn't your timer!", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        if not self.session.set_result("extend_pending"):
            return
        self._disable_all()
        extend_view = ExtendView(self.session)
        await interaction.response.edit_message(content="How much more time do you need?", view=extend_view)
        self.stop()


class ExtendView(discord.ui.View):
    PRESETS = [5, 10, 15, 30]

    def __init__(self, session: TimerSession):
        super().__init__(timeout=CHECKIN_TIMEOUT)
        self.session = session
        for minutes in self.PRESETS:
            btn = discord.ui.Button(label=f"{minutes} min", style=discord.ButtonStyle.primary)
            btn.callback = self._make_cb(minutes)
            self.add_item(btn)
        custom_btn = discord.ui.Button(label="Custom…", style=discord.ButtonStyle.secondary)
        custom_btn.callback = self._custom_cb
        self.add_item(custom_btn)

    def _make_cb(self, minutes: int):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id != self.session.user_id:
                await interaction.response.send_message("This isn't your timer!", ephemeral=True, delete_after=EPHEMERAL_TTL)
                return
            self.session._result = minutes
            self.session._event.set()
            for child in self.children:
                child.disabled = True
            await interaction.response.edit_message(
                content=f"⏱ Extended by {minutes} min. I'll check in when done.", view=self
            )
            self.stop()
        return callback

    async def _custom_cb(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.user_id:
            await interaction.response.send_message("This isn't your timer!", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        await interaction.response.send_modal(CustomTimeModal(self.session))
        self.stop()


class CustomTimeModal(discord.ui.Modal, title="Custom Extension"):
    minutes_input = discord.ui.TextInput(
        label="How many more minutes?",
        placeholder="e.g. 45",
        max_length=3,
    )

    def __init__(self, session: TimerSession):
        super().__init__()
        self.session = session

    async def on_submit(self, interaction: discord.Interaction):
        try:
            minutes = int(self.minutes_input.value.strip())
            if not (1 <= minutes <= 480):
                raise ValueError
        except ValueError:
            await interaction.response.send_message(
                "❌ Enter a whole number between 1 and 480.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        self.session._result = minutes
        self.session._event.set()
        await interaction.response.send_message(
            f"⏱ Extended by {minutes} min. I'll check in when done.", ephemeral=True, delete_after=EPHEMERAL_TTL
        )


# ── Stopwatch check-in view ───────────────────────────────────────────────────

class StopwatchCheckinView(discord.ui.View):
    def __init__(self, session: TimerSession):
        super().__init__(timeout=CHECKIN_TIMEOUT)
        self.session = session

    def _disable_all(self):
        for child in self.children:
            child.disabled = True

    @discord.ui.button(label="🏃 Still going", style=discord.ButtonStyle.primary)
    async def still_going(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.session.user_id:
            await interaction.response.send_message("This isn't your stopwatch!", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        if not self.session.set_result("continue"):
            return
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="✅ Done, record time", style=discord.ButtonStyle.success)
    async def done(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.session.user_id:
            await interaction.response.send_message("This isn't your stopwatch!", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        if not self.session.set_result("done"):
            return
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="❌ Stop, don't record", style=discord.ButtonStyle.danger)
    async def stop_no_record(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.session.user_id:
            await interaction.response.send_message("This isn't your stopwatch!", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        if not self.session.set_result("no_record"):
            return
        self._disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()


# ── Cog ───────────────────────────────────────────────────────────────────────

class ChecklistCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active: dict[tuple[int, int], TimerSession] = {}

    def _key(self, guild_id: int, user_id: int) -> tuple:
        return (guild_id, user_id)

    def _item_label(self, session: TimerSession, entry: dict) -> str:
        if session.item_index is None:
            return f"**{entry.get('goal_text', 'your goal')}**"
        checklist = entry.get("checklist", [])
        if 0 <= session.item_index < len(checklist):
            return f"item **{session.item_index + 1}**: {checklist[session.item_index]['text']}"
        return "your goal"

    async def _send_checkin(self, session: TimerSession, content: str, view: discord.ui.View):
        """Send check-in per user's notification preference. Returns the message."""
        return await user_prefs.send_notification(
            self.bot, session.guild_id, session.user_id, content, AKKARA_BOT_CHANNEL_ID, view=view
        )

    async def _confirm(self, session: TimerSession, text: str):
        """Send a plain confirmation per user's notification preference."""
        await user_prefs.send_notification(
            self.bot, session.guild_id, session.user_id, text, AKKARA_BOT_CHANNEL_ID
        )

    async def _wait_checkin(self, session: TimerSession, content: str, view: discord.ui.View):
        """
        Send a check-in and wait for response (up to CHECKIN_TIMEOUT).
        Returns session._result, or "timeout" if no response.
        Handles the 'extend_pending' → ExtendView two-step.
        """
        msg = await self._send_checkin(session, content, view)

        try:
            await asyncio.wait_for(session._event.wait(), timeout=CHECKIN_TIMEOUT)
        except asyncio.TimeoutError:
            session._result = "timeout"
            if msg:
                try:
                    for child in view.children:
                        child.disabled = True
                    await msg.edit(
                        content=content + "\n\n⏰ **No response for 5 hr — timer abandoned, no time recorded.**",
                        view=view,
                    )
                except (discord.NotFound, discord.HTTPException):
                    pass
            return "timeout"

        result = session._result

        # "extend_pending" means the user clicked "Need more time" and ExtendView is now shown.
        # Wait for ExtendView to resolve with the actual extension minutes.
        if result == "extend_pending":
            session.reset()
            try:
                await asyncio.wait_for(session._event.wait(), timeout=CHECKIN_TIMEOUT)
            except asyncio.TimeoutError:
                session._result = "timeout"
                return "timeout"
            result = session._result

        return result

    async def _record(self, session: TimerSession, minutes: int):
        entry = goals_store.get_today_goal(session.guild_id, session.user_id)
        goals_store.log_time(session.guild_id, session.user_id, minutes, session.item_index)

        item_label = ""
        if entry and session.item_index is not None:
            checklist = entry.get("checklist", [])
            if 0 <= session.item_index < len(checklist):
                item_label = f" for item {session.item_index + 1}"

        await self._confirm(session, f"✅ Recorded **{fmt_time(minutes)}**{item_label}.")

    # ── Timer background task ─────────────────────────────────────────────────

    async def _run_timer(self, key: tuple, session: TimerSession):
        try:
            while True:
                await asyncio.sleep(session.duration_min * 60)

                session.accumulated_min += session.duration_min

                entry = goals_store.get_today_goal(session.guild_id, session.user_id)
                label = self._item_label(session, entry) if entry else "your goal"

                session.reset()
                view = TimerCheckinView(session)
                content = (
                    f"⏰ **Time's up!** ({fmt_time(session.duration_min)})\n"
                    f"📌 Tracking: {label}\n\nDid you finish?"
                )
                result = await self._wait_checkin(session, content, view)

                if result == "done":
                    await self._record(session, session.accumulated_min)
                    return
                elif isinstance(result, int):
                    session.duration_min = result  # extend and loop
                else:
                    return  # timeout or cancelled
        except asyncio.CancelledError:
            pass
        finally:
            self.active.pop(key, None)

    # ── Stopwatch background task ─────────────────────────────────────────────

    async def _run_stopwatch(self, key: tuple, session: TimerSession):
        try:
            while True:
                await asyncio.sleep(STOPWATCH_INTERVAL)

                elapsed_min = round_minutes((datetime.now() - session.started_at).total_seconds())
                entry = goals_store.get_today_goal(session.guild_id, session.user_id)
                label = self._item_label(session, entry) if entry else "your goal"

                session.reset()
                view = StopwatchCheckinView(session)
                content = (
                    f"⌛ **Check-in** — {fmt_time(elapsed_min)} elapsed\n"
                    f"📌 Tracking: {label}\n\nStill going?"
                )
                result = await self._wait_checkin(session, content, view)

                if result == "done":
                    total = round_minutes((datetime.now() - session.started_at).total_seconds())
                    await self._record(session, total)
                    return
                elif result in ("no_record", "timeout"):
                    if result == "no_record":
                        await self._confirm(session, "⏹ Stopwatch stopped. No time recorded.")
                    return
                # "continue" → loop
        except asyncio.CancelledError:
            pass
        finally:
            self.active.pop(key, None)

    # ── Command groups ────────────────────────────────────────────────────────

    checklist_group = app_commands.Group(name="checklist", description="Manage your daily goal checklist")
    timer_group     = app_commands.Group(name="timer",     description="Countdown timer for your goal")
    stopwatch_group = app_commands.Group(name="stopwatch", description="Stopwatch with hourly check-ins")

    # ── /checklist add ────────────────────────────────────────────────────────

    @checklist_group.command(name="add", description="Add an item to today's checklist")
    @app_commands.describe(text="The checklist item text")
    async def checklist_add(self, interaction: discord.Interaction, text: str):
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message("❌ Set a goal first with `/goal set`.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        checklist = entry.get("checklist", [])
        if len(checklist) >= 25:
            await interaction.response.send_message("❌ Maximum 25 checklist items.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        checklist.append({"text": text, "done": False, "time_minutes": None})
        goals_store.set_checklist(interaction.guild.id, interaction.user.id, checklist)
        await interaction.response.send_message(
            f"✅ Added item **{len(checklist)}**: {text}", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    # ── /checklist set ────────────────────────────────────────────────────────

    @checklist_group.command(name="set", description="Set all checklist items at once (comma-separated, replaces existing)")
    @app_commands.describe(items="Items separated by commas, e.g.: Read docs, Write tests, Deploy")
    async def checklist_set(self, interaction: discord.Interaction, items: str):
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message("❌ Set a goal first with `/goal set`.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        parsed = [t.strip() for t in items.split(",") if t.strip()]
        if not parsed:
            await interaction.response.send_message("❌ No items found.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        if len(parsed) > 25:
            await interaction.response.send_message("❌ Maximum 25 items.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        checklist = [{"text": t, "done": False, "time_minutes": None} for t in parsed]
        goals_store.set_checklist(interaction.guild.id, interaction.user.id, checklist)
        lines = "\n".join(f"☐ {i + 1}. {t}" for i, t in enumerate(parsed))
        await interaction.response.send_message(
            f"📋 Checklist set ({len(parsed)} items):\n{lines}", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    # ── /checklist show ───────────────────────────────────────────────────────

    @checklist_group.command(name="show", description="Show your checklist with toggle buttons")
    async def checklist_show(self, interaction: discord.Interaction):
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message(
                "❌ No goal set today. Use `/goal set` to get started.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        checklist = entry.get("checklist", [])
        embed = build_checklist_embed(entry)
        view = ChecklistView(interaction.guild.id, interaction.user.id, checklist) if checklist else None
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True, delete_after=EPHEMERAL_TTL)

    # ── /checklist remove ─────────────────────────────────────────────────────

    @checklist_group.command(name="remove", description="Remove a checklist item by number")
    @app_commands.describe(number="Item number to remove (see `/checklist show` for numbers)")
    async def checklist_remove(self, interaction: discord.Interaction, number: int):
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message("❌ No goal set today.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        checklist = entry.get("checklist", [])
        if not (1 <= number <= len(checklist)):
            await interaction.response.send_message(
                f"❌ Item {number} doesn't exist. You have {len(checklist)} item(s).", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        removed = checklist.pop(number - 1)
        goals_store.set_checklist(interaction.guild.id, interaction.user.id, checklist)
        await interaction.response.send_message(
            f"✅ Removed item {number}: ~~{removed['text']}~~", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    # ── /checklist clear ──────────────────────────────────────────────────────

    @checklist_group.command(name="clear", description="Clear all checklist items")
    async def checklist_clear(self, interaction: discord.Interaction):
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message("❌ No goal set today.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        goals_store.set_checklist(interaction.guild.id, interaction.user.id, [])
        await interaction.response.send_message("✅ Checklist cleared.", ephemeral=True, delete_after=EPHEMERAL_TTL)

    # ── /checklist done ─────────────────────────────────────────────────────

    @checklist_group.command(name="done", description="Mark a checklist item as done")
    @app_commands.describe(number="Item number to mark as done (see `/checklist show` for numbers)")
    async def checklist_done(self, interaction: discord.Interaction, number: int):
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message("❌ No goal set today.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        checklist = entry.get("checklist", [])
        if not (1 <= number <= len(checklist)):
            await interaction.response.send_message(
                f"❌ Item {number} doesn't exist. You have {len(checklist)} item(s).", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        success = goals_store.set_checklist_item_state(interaction.guild.id, interaction.user.id, number - 1, done=True)
        if not success:
            await interaction.response.send_message("❌ Failed to update checklist item. Unknown Error.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        checklist = entry.get("checklist", [])
        embed = build_checklist_embed(entry)
        view = ChecklistView(interaction.guild.id, interaction.user.id, checklist) if checklist else None
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True, delete_after=EPHEMERAL_TTL)

    # ── /checklist help ───────────────────────────────────────────────────────

    @checklist_group.command(name="help", description="Show checklist and timer instructions")
    async def checklist_help(self, interaction: discord.Interaction):
        await interaction.response.send_message(CHECKLIST_GUIDE, ephemeral=True, delete_after=EPHEMERAL_TTL)

    # ── /timer start ──────────────────────────────────────────────────────────

    @timer_group.command(name="start", description="Start a countdown timer for your goal or a checklist item")
    @app_commands.describe(
        minutes="Duration in minutes (1–480)",
        item="Checklist item number to track (omit to track the whole goal)",
    )
    async def timer_start(self, interaction: discord.Interaction, minutes: int, item: int | None = None):
        if not (1 <= minutes <= 480):
            await interaction.response.send_message("❌ Duration must be 1–480 minutes.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message("❌ Set a goal first with `/goal set`.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return

        key = self._key(interaction.guild.id, interaction.user.id)
        if key in self.active:
            mode = self.active[key].mode
            await interaction.response.send_message(
                f"❌ You already have an active {mode}. Use `/timer cancel` to stop it first.",
                ephemeral=True,
            delete_after=EPHEMERAL_TTL,
            )
            return

        item_index = None
        if item is not None:
            checklist = entry.get("checklist", [])
            if not (1 <= item <= len(checklist)):
                await interaction.response.send_message(f"❌ Item {item} doesn't exist.", ephemeral=True, delete_after=EPHEMERAL_TTL)
                return
            item_index = item - 1

        session = TimerSession(interaction.guild.id, interaction.user.id, "timer", item_index)
        session.duration_min = minutes
        self.active[key] = session
        session.task = asyncio.create_task(self._run_timer(key, session))

        label = self._item_label(session, entry)
        await interaction.response.send_message(
            f"⏱ Timer started! **{fmt_time(minutes)}** for {label}\nI'll DM you when time's up.",
            ephemeral=True,
        delete_after=EPHEMERAL_TTL,
        )

    # ── /timer cancel ─────────────────────────────────────────────────────────

    @timer_group.command(name="cancel", description="Cancel your active timer or stopwatch (no time recorded)")
    async def timer_cancel(self, interaction: discord.Interaction):
        key = self._key(interaction.guild.id, interaction.user.id)
        session = self.active.pop(key, None)
        if not session:
            await interaction.response.send_message("❌ No active timer or stopwatch.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        if session.task:
            session.task.cancel()
        mode = "Timer" if session.mode == "timer" else "Stopwatch"
        await interaction.response.send_message(f"⏹ {mode} cancelled. No time recorded.", ephemeral=True, delete_after=EPHEMERAL_TTL)

    # ── /stopwatch start ──────────────────────────────────────────────────────

    @stopwatch_group.command(name="start", description="Start a stopwatch with hourly check-ins")
    @app_commands.describe(item="Checklist item number to track (omit to track the whole goal)")
    async def stopwatch_start(self, interaction: discord.Interaction, item: int | None = None):
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message("❌ Set a goal first with `/goal set`.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return

        key = self._key(interaction.guild.id, interaction.user.id)
        if key in self.active:
            mode = self.active[key].mode
            await interaction.response.send_message(
                f"❌ You already have an active {mode}. Use `/timer cancel` to stop it first.",
                ephemeral=True,
            delete_after=EPHEMERAL_TTL,
            )
            return

        item_index = None
        if item is not None:
            checklist = entry.get("checklist", [])
            if not (1 <= item <= len(checklist)):
                await interaction.response.send_message(f"❌ Item {item} doesn't exist.", ephemeral=True, delete_after=EPHEMERAL_TTL)
                return
            item_index = item - 1

        session = TimerSession(interaction.guild.id, interaction.user.id, "stopwatch", item_index)
        self.active[key] = session
        session.task = asyncio.create_task(self._run_stopwatch(key, session))

        label = self._item_label(session, entry)
        await interaction.response.send_message(
            f"⏱ Stopwatch started for {label}\n"
            f"I'll check in hourly. Use `/stopwatch stop` to stop and record, or `/timer cancel` to discard.",
            ephemeral=True,
        delete_after=EPHEMERAL_TTL,
        )

    # ── /stopwatch stop ───────────────────────────────────────────────────────

    @stopwatch_group.command(name="stop", description="Stop your stopwatch and record elapsed time")
    async def stopwatch_stop(self, interaction: discord.Interaction):
        key = self._key(interaction.guild.id, interaction.user.id)
        session = self.active.pop(key, None)
        if not session or session.mode != "stopwatch":
            await interaction.response.send_message(
                "❌ No active stopwatch. Use `/timer cancel` to cancel a timer.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        if session.task:
            session.task.cancel()

        elapsed_min = round_minutes((datetime.now() - session.started_at).total_seconds())
        if elapsed_min == 0:
            await interaction.response.send_message(
                "⏹ Stopped. Less than a minute elapsed — nothing recorded.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return

        goals_store.log_time(session.guild_id, session.user_id, elapsed_min, session.item_index)

        entry = goals_store.get_today_goal(session.guild_id, session.user_id)
        item_label = ""
        if entry and session.item_index is not None:
            checklist = entry.get("checklist", [])
            if 0 <= session.item_index < len(checklist):
                item_label = f" for item {session.item_index + 1}"

        await interaction.response.send_message(
            f"⏹ Stopped. Recorded **{fmt_time(elapsed_min)}**{item_label}.", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    # ── /log-time ─────────────────────────────────────────────────────────────

    @app_commands.command(name="log-time", description="Manually record or overwrite time for today's goal or a checklist item")
    @app_commands.describe(
        minutes="Time in minutes to record (0 to clear)",
        item="Checklist item number (omit to log for the whole goal)",
    )
    async def log_time(self, interaction: discord.Interaction, minutes: int, item: int | None = None):
        if not (0 <= minutes <= 1440):
            await interaction.response.send_message("❌ Minutes must be 0–1440.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message("❌ No goal set today. Use `/goal set` first.", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return

        item_index = None
        item_label = "your goal"
        if item is not None:
            checklist = entry.get("checklist", [])
            if not (1 <= item <= len(checklist)):
                await interaction.response.send_message(f"❌ Item {item} doesn't exist.", ephemeral=True, delete_after=EPHEMERAL_TTL)
                return
            item_index = item - 1
            item_label = f"item {item}"

        goals_store.log_time(interaction.guild.id, interaction.user.id, minutes, item_index)
        await interaction.response.send_message(
            f"✅ Recorded **{fmt_time(minutes)}** for {item_label}.", ephemeral=True, delete_after=EPHEMERAL_TTL
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(ChecklistCog(bot))
