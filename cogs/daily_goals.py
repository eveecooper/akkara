"""
cogs/daily_goals.py — Feature 4: Daily Goals & Check-ins
──────────────────────────────────────────────────────────
Commands:
  /goal set <text>     — Set your goal for today
  /goal done           — Mark today's goal as complete ✅
  /goal skip           — Mark today as a rest day
  /goal show          — Check your current goal status (ephemeral)
  /my-stats            — View your personal stats + 30-day chart
  /community-stats     — View aggregate community stats

Admin commands (Manage Guild):
  /goals-config time <HH:MM>              — Set daily prompt post time
  /goals-config days <everyday|weekdays>  — Set which days to post
  /goals-config nudge <ephemeral|dm>      — Set your nudge delivery method
"""

import asyncio
import discord
from discord import app_commands
from discord.ext import commands
from datetime import datetime, timedelta
import pytz

from utils import config
from utils import goals_store
from utils import user_prefs
from utils.user_prefs import AKKARA_BOT_CHANNEL_ID
from utils.goals_chart import generate_stats_chart
from utils.constants import EPHEMERAL_TTL
from cogs.checklist import CHECKLIST_GUIDE
from cogs.help_cmd import build_help_embed

# ── Constants ─────────────────────────────────────────────────────────────────

DAILY_GOALS_CHANNEL_ID = 1480322423927738489
DEFAULT_POST_TIME = "09:00"
DEFAULT_TIMEZONE  = "America/Los_Angeles"
DEFAULT_DAYS      = "weekdays"
DEFAULT_NUDGE     = "ephemeral"

INSTRUCTIONS = (
    "**Welcome to #daily-goals** 🎯\n\n"
    "This channel helps you stay accountable during your job search.\n\n"
    "**Setting your goal:**\n"
    "• `/goal set <text>` — set your goal for the day\n"
    "• `/goal done` — mark it complete when you've crushed it\n"
    "• `/goal skip` — mark today as a rest day\n"
    "• `/goal show` — see your current status\n\n"
    "**Breaking it down (optional):**\n"
    "• `/checklist set Apply to 3 jobs, Update resume, Prep answers` — add steps to your goal (comma-separated)\n"
    "• `/checklist show` — view your checklist with clickable ☐ / ✅ toggle buttons\n"
    "• `/checklist help` — full checklist & timer guide\n\n"
    "**Tracking your time (optional):**\n"
    "• `/timer start 25` — 25-min countdown; bot checks in when done\n"
    "• `/stopwatch start` — track freely; hourly check-ins\n"
    "• `/log-time 45` — manually record time spent\n\n"
    "**Stats:**\n"
    "• `/my-stats` — your personal progress chart\n"
    "• `/community-stats` — what we've accomplished together\n\n"
    "**Your goals are private** — only you and the bot can see them.\n"
    "Use `/notify` to choose how the bot reaches you (DM, channel mention, or quiet).\n\n"
    "Good luck out there. You've got this 💪"
)


# ── Config helpers ─────────────────────────────────────────────────────────────

def get_goals_config(guild_id: int) -> dict:
    section = config.get_section("goals_config")
    return section.get(str(guild_id), {
        "post_time":    DEFAULT_POST_TIME,
        "days":         DEFAULT_DAYS,
        "nudge_method": DEFAULT_NUDGE,
        "timezone":     DEFAULT_TIMEZONE,
        "pinned_message_id": None,
    })


def save_goals_config(guild_id: int, data: dict) -> None:
    section = config.get_section("goals_config")
    section[str(guild_id)] = data
    config.update_section("goals_config", section)



# ── DM welcome view (sent in DM after user opts in) ──────────────────────────

class DmWelcomeView(discord.ui.View):
    """Persistent help button included in the DM welcome message."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="📖 Show Help",
        style=discord.ButtonStyle.primary,
        custom_id="dm_welcome_help",
    )
    async def show_help(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(embed=build_help_embed(), ephemeral=True)


# ── DM opt-in view (posted in #akkara-bot on first goal) ─────────────────────

class DmOptInView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="🔒 Yes, send to my DMs",
        style=discord.ButtonStyle.secondary,
        custom_id="dm_opt_in",
    )
    async def enable_dms(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_prefs.set_pref(interaction.user.id, "dm")
        button.disabled = True
        await interaction.response.edit_message(view=self)

        # Send a DM welcome with a brief intro and help button
        intro_embed = discord.Embed(
            title="👋 Hey, I'm Akkara!",
            description=(
                "Your notifications are now set to **DM**. Here's a quick overview of what I can do:\n\n"
                "🎯 **Daily Goals** — set a goal each day, mark it done, track your streak\n"
                "📋 **Checklists** — break goals into steps with `/checklist`\n"
                "⏱️ **Timers & Stopwatches** — track time on tasks with check-ins\n"
                "🎙️ **Voice Rooms** — auto-created rooms when you join the lobby\n"
                "🔔 **Notifications** — change how I reach you anytime with `/notify`\n\n"
                "Hit **Show Help** below for the full command reference."
            ),
            color=discord.Color.blurple(),
        )
        intro_embed.set_footer(text="Use /help anytime to bring this back.")
        try:
            await interaction.user.send(embed=intro_embed, view=DmWelcomeView())
        except discord.Forbidden:
            pass  # DMs still closed — silently skip

        await interaction.followup.send(
            "✅ Got it! Check your DMs for a welcome message. "
            "Use `/notify` anytime to change this.",
            ephemeral=True,
            delete_after=EPHEMERAL_TTL,
        )


# ── Persistent view for the pinned instructions message ───────────────────────

class GoalsInstructionView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="📋 Checklist Guide",
        style=discord.ButtonStyle.secondary,
        custom_id="daily_goals_checklist_guide",
    )
    async def show_guide(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(CHECKLIST_GUIDE, ephemeral=True, delete_after=EPHEMERAL_TTL)


# ── Cog ───────────────────────────────────────────────────────────────────────

class DailyGoals(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._scheduler_task: asyncio.Task | None = None

    async def cog_load(self):
        self.bot.add_view(GoalsInstructionView())
        self.bot.add_view(DmOptInView())
        self.bot.add_view(DmWelcomeView())
        self._scheduler_task = asyncio.create_task(self._daily_scheduler())

    async def cog_unload(self):
        if self._scheduler_task:
            self._scheduler_task.cancel()

    # ── Welcome message: post once, edit on content change ───────────────────

    async def _sync_instructions(self, guild: discord.Guild):
        """Post instructions if never posted, or edit silently if content changed."""
        channel = guild.get_channel(DAILY_GOALS_CHANNEL_ID)
        if not channel:
            return

        cfg = get_goals_config(guild.id)
        stored_msg_id = cfg.get("pinned_message_id")

        if stored_msg_id:
            # Try to fetch the existing message and edit if content differs
            try:
                msg = await channel.fetch_message(stored_msg_id)
                if msg.content != INSTRUCTIONS:
                    await msg.edit(content=INSTRUCTIONS, view=GoalsInstructionView())
                return  # Message exists and is up to date (or just updated)
            except discord.NotFound:
                pass  # Message was deleted — fall through to repost

        # Post fresh and pin it
        msg = await channel.send(INSTRUCTIONS, view=GoalsInstructionView())
        try:
            await msg.pin()
        except discord.Forbidden:
            pass

        cfg["pinned_message_id"] = msg.id
        save_goals_config(guild.id, cfg)

    # ── Scheduler ─────────────────────────────────────────────────────────────

    async def _daily_scheduler(self):
        await self.bot.wait_until_ready()

        for guild in self.bot.guilds:
            await self._sync_instructions(guild)

        while True:
            await self._wait_until_next_post()
            for guild in self.bot.guilds:
                await self._run_daily_checkin(guild)

    async def _wait_until_next_post(self):
        guild = next(iter(self.bot.guilds), None)
        if not guild:
            await asyncio.sleep(60)
            return

        cfg = get_goals_config(guild.id)
        tz = pytz.timezone(cfg.get("timezone", DEFAULT_TIMEZONE))
        hour, minute = map(int, cfg.get("post_time", DEFAULT_POST_TIME).split(":"))

        now = datetime.now(tz)
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if now >= target:
            target += timedelta(days=1)

        await asyncio.sleep((target - now).total_seconds())

    async def _run_daily_checkin(self, guild: discord.Guild):
        cfg = get_goals_config(guild.id)
        tz = pytz.timezone(cfg.get("timezone", DEFAULT_TIMEZONE))
        today = datetime.now(tz)

        if cfg.get("days") == "weekdays" and today.weekday() >= 5:
            return

        # Mark yesterday's pending goals as NA
        for user_id in self._get_all_active_users(guild.id):
            goals_store.mark_na_for_yesterday(guild.id, user_id)

        # Post daily prompt in #akkara-bot (not #daily-goals — that's for instructions only)
        channel = guild.get_channel(AKKARA_BOT_CHANNEL_ID)
        if channel:
            await channel.send(
                "🌅 **Good morning!** It's a new day.\n"
                "Use `/goal set` to set your goal, `/goal done` when you've crushed it.\n"
                "*All responses are private — only you can see them.*"
            )

        # Nudge users who participated yesterday
        for user_id in self._get_all_active_users(guild.id):
            if goals_store.get_yesterday_goal(guild.id, user_id):
                await self._nudge_user(guild, user_id)

    def _get_all_active_users(self, guild_id: int) -> list[int]:
        import json, os
        path = os.path.join(os.path.dirname(__file__), "..", "goals.json")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            data = json.load(f)
        return [int(uid) for uid in data.get(str(guild_id), {}).keys()]

    async def _nudge_user(self, guild: discord.Guild, user_id: int):
        member = guild.get_member(user_id)
        if not member:
            return
        await user_prefs.send_notification(
            self.bot,
            guild.id,
            user_id,
            f"☀️ Hey {member.display_name}! Ready to set your goal for today? Use `/goal set`.",
            AKKARA_BOT_CHANNEL_ID,
        )

    # ── /goal commands ────────────────────────────────────────────────────────

    goal_group = app_commands.Group(name="goal", description="Daily goal tracking")

    @goal_group.command(name="set", description="Set your goal for today")
    @app_commands.describe(goal="What do you want to accomplish today?")
    async def goal_set(self, interaction: discord.Interaction, goal: str):
        is_first_ever = len(goals_store.get_user_goals(interaction.guild.id, interaction.user.id)) == 0
        existing = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        goals_store.set_goal(interaction.guild.id, interaction.user.id, goal)

        if existing and existing["status"] != "na":
            msg = f"✏️ Goal updated!\n**New goal:** {goal}"
        else:
            msg = f"✅ Goal set!\n**Goal:** {goal}\n\nUse `/goal done` when you've completed it."

        await interaction.response.send_message(msg, ephemeral=True, delete_after=EPHEMERAL_TTL)

        if is_first_ever:
            channel = interaction.guild.get_channel(AKKARA_BOT_CHANNEL_ID)
            if channel:
                await channel.send(
                    f"👋 Welcome {interaction.user.mention}! I'll post your notifications here by default.\n"
                    f"Want to receive them in your DMs instead?",
                    view=DmOptInView(),
                )

    @goal_group.command(name="done", description="Mark today's goal as complete ✅")
    async def goal_done(self, interaction: discord.Interaction):
        entry = goals_store.update_goal_status(interaction.guild.id, interaction.user.id, "done")
        if not entry:
            await interaction.response.send_message(
                "❌ You haven't set a goal today yet. Use `/goal set` first.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        stats = goals_store.get_user_stats(interaction.guild.id, interaction.user.id)
        streak_msg = f" 🔥 {stats['current_streak']} day streak!" if stats["current_streak"] > 1 else ""
        await interaction.response.send_message(
            f"🎉 Goal complete!{streak_msg}\n**Goal:** {entry['goal_text']}", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    @goal_group.command(name="skip", description="Mark today as a rest day")
    async def goal_skip(self, interaction: discord.Interaction):
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            goals_store.set_goal(interaction.guild.id, interaction.user.id, "Rest day")
        goals_store.update_goal_status(interaction.guild.id, interaction.user.id, "skipped")
        await interaction.response.send_message(
            "⏭️ Today marked as a rest day. Rest is part of the process 💙", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    @goal_group.command(name="show", description="Check your current goal status")
    async def goal_show(self, interaction: discord.Interaction):
        entry = goals_store.get_today_goal(interaction.guild.id, interaction.user.id)
        if not entry:
            await interaction.response.send_message(
                "You haven't set a goal today yet. Use `/goal set` to get started!", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        status_emoji = {"done": "✅", "pending": "⏳", "skipped": "⏭️", "na": "—"}.get(entry["status"], "?")
        await interaction.response.send_message(
            f"{status_emoji} **Today's goal:** {entry['goal_text']}\n**Status:** {entry['status'].title()}",
            ephemeral=True,
            delete_after=EPHEMERAL_TTL,
        )

    @goal_group.command(name="history", description="View your recent goal history")
    @app_commands.describe(days="How many days back to show (default 7, max 30)")
    async def goal_history(self, interaction: discord.Interaction, days: int = 7):
        days = max(1, min(days, 30))
        entries = goals_store.get_user_goals(interaction.guild.id, interaction.user.id)
        if not entries:
            await interaction.response.send_message(
                "No goal history yet. Use `/goal set` to get started!", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return

        from datetime import date, timedelta
        STATUS_EMOJI = {"done": "✅", "pending": "⏳", "skipped": "⏭️", "na": "—"}

        # Index entries by date for quick lookup
        by_date = {e["date"]: e for e in entries}

        today = date.today()
        lines = []
        for i in range(days):
            d = today - timedelta(days=i)
            key = d.isoformat()
            label = "Today" if i == 0 else ("Yesterday" if i == 1 else d.strftime("%a %b %d").replace(" 0", " "))
            entry = by_date.get(key)
            if not entry:
                lines.append(f"— **{label}** — no goal set")
                continue

            emoji = STATUS_EMOJI.get(entry["status"], "?")
            text = entry["goal_text"]
            checklist = entry.get("checklist", [])
            cl_summary = ""
            if checklist:
                done_count = sum(1 for item in checklist if item.get("done"))
                cl_summary = f"  `📋 {done_count}/{len(checklist)}`"
            time_min = entry.get("time_minutes")
            time_summary = ""
            if time_min:
                h, m = divmod(time_min, 60)
                time_summary = f"  `⏱ {h}h {m}m`" if h else f"  `⏱ {m}m`"

            lines.append(f"{emoji} **{label}** — {text}{cl_summary}{time_summary}")

        embed = discord.Embed(
            title=f"📅 {interaction.user.display_name}'s Last {days} Day{'s' if days != 1 else ''}",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="📋 = checklist progress  ⏱ = time logged")
        await interaction.response.send_message(embed=embed, ephemeral=True, delete_after=EPHEMERAL_TTL)

    # ── /my-stats ─────────────────────────────────────────────────────────────

    @app_commands.command(name="my-stats", description="View your personal goal stats and 30-day chart")
    async def my_stats(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, delete_after=EPHEMERAL_TTL)
        entries = goals_store.get_user_goals(interaction.guild.id, interaction.user.id)
        stats   = goals_store.get_user_stats(interaction.guild.id, interaction.user.id)

        if not entries:
            await interaction.followup.send(
                "You haven't set any goals yet! Use `/goal set` to get started.", ephemeral=True
            )
            return

        chart = generate_stats_chart(interaction.user.display_name, entries, stats)
        embed = discord.Embed(title=f"📊 {interaction.user.display_name}'s Stats", color=discord.Color.green())
        embed.add_field(name="Completion Rate", value=f"{stats['completion_rate']}%", inline=True)
        embed.add_field(name="Current Streak",  value=f"{stats['current_streak']} days 🔥", inline=True)
        embed.add_field(name="Goals Set",        value=str(stats["total_set"]), inline=True)
        embed.add_field(name="Goals Done",       value=str(stats["total_done"]), inline=True)
        embed.set_image(url="attachment://stats.png")
        await interaction.followup.send(embed=embed, file=chart, ephemeral=True)

    # ── /community-stats ──────────────────────────────────────────────────────

    @app_commands.command(name="community-stats", description="View this week's community progress")
    async def community_stats(self, interaction: discord.Interaction):
        stats = goals_store.get_community_stats(interaction.guild.id)
        embed = discord.Embed(
            title="🌍 Community Stats — This Week",
            color=discord.Color.blurple(),
            description="Here's what we've accomplished together 💪",
        )
        embed.add_field(name="Goals Set This Week",   value=str(stats["week_goals"]),        inline=True)
        embed.add_field(name="Goals Completed",        value=f"{stats['week_done']} ✅",      inline=True)
        embed.add_field(name="Active Members",         value=str(stats["week_active_users"]), inline=True)
        embed.add_field(name="All-Time Goals Set",     value=str(stats["all_time_set"]),      inline=False)
        embed.add_field(name="All-Time Completed",     value=str(stats["all_time_done"]),     inline=False)
        if stats["all_time_set"] > 0:
            rate = round(stats["all_time_done"] / stats["all_time_set"] * 100, 1)
            embed.set_footer(text=f"All-time completion rate: {rate}%")
        await interaction.response.send_message(embed=embed)

    # ── /goals-config ─────────────────────────────────────────────────────────

    goals_config_group = app_commands.Group(name="goals-config", description="Configure daily goals settings")

    @goals_config_group.command(name="time", description="Set the daily prompt post time (admin)")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(post_time="Time in HH:MM 24hr format, e.g. 09:00")
    async def config_time(self, interaction: discord.Interaction, post_time: str):
        try:
            hour, minute = map(int, post_time.split(":"))
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError
        except ValueError:
            await interaction.response.send_message("❌ Use HH:MM format, e.g. `09:00`", ephemeral=True, delete_after=EPHEMERAL_TTL)
            return
        cfg = get_goals_config(interaction.guild.id)
        cfg["post_time"] = post_time
        save_goals_config(interaction.guild.id, cfg)
        await interaction.response.send_message(f"✅ Daily prompt will post at **{post_time}**.", ephemeral=True, delete_after=EPHEMERAL_TTL)

    @goals_config_group.command(name="days", description="Set which days the prompt posts (admin)")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(days=[
        app_commands.Choice(name="Weekdays only (Mon–Fri)", value="weekdays"),
        app_commands.Choice(name="Every day",               value="everyday"),
    ])
    async def config_days(self, interaction: discord.Interaction, days: str):
        cfg = get_goals_config(interaction.guild.id)
        cfg["days"] = days
        save_goals_config(interaction.guild.id, cfg)
        label = "weekdays only" if days == "weekdays" else "every day"
        await interaction.response.send_message(f"✅ Daily prompt will post **{label}**.", ephemeral=True, delete_after=EPHEMERAL_TTL)


async def setup(bot: commands.Bot):
    await bot.add_cog(DailyGoals(bot))