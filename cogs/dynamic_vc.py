"""
cogs/dynamic_vc.py — Feature 3: Dynamic Voice Channel Status
──────────────────────────────────────────────────────────────
Channel NAMES are permanent and expectation-based (set manually or by auto_vc).
Channel STATUSES update automatically to reflect actual activity level.

Activity Score System:
  - Tracks per-channel rolling score based on voice engagement signals
  - Score decays passively every 30s when quiet
  - Score sources:
      • Time spent unmuted   (accrued per second, cashed in on mute)
      • Screenshare active   (+20 flat bonus on start)
      • Webcam on            (+5 flat bonus on start)
  - Status updates every 2 minutes (Discord rate limit guard)

Score → Status thresholds:
  60+   →  🔥 Absolutely unhinged
  30-59 →  💬 Convo's flowing
  1-29  →  🌿 Pretty chill
  0     →  👻 Crickets

Commands:
  /vc name <channel> <name>     — Rename your channel (creator or admin only)
  /vc limit <channel> <number>  — Set user limit (creator or admin only)
  /vc status <channel>          — Show score, freeze state (admin only)
  /vc freeze <channel>          — Freeze status updates (admin only)
  /vc unfreeze <channel>        — Resume status updates (admin only)
  /vc set-status <channel>      — Manually set status (admin only)
  /vc presets                   — List status presets
  /vc preset-add <key> <name>   — Add preset (admin only)
  /vc preset-remove <key>       — Remove preset (admin only)
"""

import time
import asyncio
import discord
from discord import app_commands
from discord.ext import commands
from utils import config
from utils.constants import EPHEMERAL_TTL

# ── Constants ─────────────────────────────────────────────────────────────────

SCORE_DECAY_AMOUNT = 5
SCORE_DECAY_INTERVAL = 30        # seconds between decay ticks
STATUS_UPDATE_INTERVAL = 120     # seconds between status pushes (rate limit guard)
UNMUTE_POINTS_PER_SECOND = 0.5
SCREENSHARE_BONUS = 20
WEBCAM_BONUS = 5

DEFAULT_PRESETS = {
    "unhinged":  "🔥 Absolutely unhinged",
    "flowing":   "💬 Convo's flowing",
    "chill":     "🌿 Pretty chill",
    "crickets":  "👻 Crickets",
    "studying":  "📖 Heads down",
    "gaming":    "🎮 Getting games in",
    "movie":     "🎬 Movie time",
    "music":     "🎵 Vibing",
}

THRESHOLDS = [
    (60, "🔥 Absolutely unhinged"),
    (30, "💬 Convo's flowing"),
    (1,  "🌿 Pretty chill"),
    (0,  "👻 Crickets"),
]


def score_to_status(score: float) -> str:
    for minimum, label in THRESHOLDS:
        if score >= minimum:
            return label
    return "👻 Crickets"


# ── Per-channel runtime state (in memory) ─────────────────────────────────────

class ChannelState:
    def __init__(self):
        self.score: float = 0.0
        self.unmute_times: dict[int, float] = {}
        self.screensharing: set[int] = set()
        self.last_updated: float = 0.0

    def user_unmuted(self, user_id: int):
        self.unmute_times[user_id] = time.monotonic()

    def user_muted(self, user_id: int):
        start = self.unmute_times.pop(user_id, None)
        if start:
            self.score += (time.monotonic() - start) * UNMUTE_POINTS_PER_SECOND

    def screenshare_started(self, user_id: int):
        if user_id not in self.screensharing:
            self.screensharing.add(user_id)
            self.score += SCREENSHARE_BONUS

    def screenshare_ended(self, user_id: int):
        self.screensharing.discard(user_id)

    def webcam_started(self, user_id: int):
        self.score += WEBCAM_BONUS

    def decay(self):
        now = time.monotonic()
        for user_id, start in list(self.unmute_times.items()):
            self.score += (now - start) * UNMUTE_POINTS_PER_SECOND
            self.unmute_times[user_id] = now
        self.score = max(0.0, self.score - SCORE_DECAY_AMOUNT)

    def effective_score(self) -> float:
        now = time.monotonic()
        bonus = sum(
            (now - start) * UNMUTE_POINTS_PER_SECOND
            for start in self.unmute_times.values()
        )
        return self.score + bonus

    def can_update(self) -> bool:
        return (time.monotonic() - self.last_updated) >= STATUS_UPDATE_INTERVAL

    def mark_updated(self):
        self.last_updated = time.monotonic()


# ── Config helpers ────────────────────────────────────────────────────────────

def get_guild_cfg(guild_id: int) -> dict:
    section = config.get_section("dynamic_vc")
    return section.get(str(guild_id), {})


def save_guild_cfg(guild_id: int, data: dict):
    section = config.get_section("dynamic_vc")
    section[str(guild_id)] = data
    config.update_section("dynamic_vc", section)


def get_presets(guild_id: int) -> dict:
    return get_guild_cfg(guild_id).get("presets", DEFAULT_PRESETS.copy())


def is_frozen(guild_id: int, channel_id: int) -> bool:
    return channel_id in get_guild_cfg(guild_id).get("frozen", [])


def is_excluded(guild_id: int, channel_id: int) -> bool:
    return channel_id in get_guild_cfg(guild_id).get("excluded", [])


# ── Cog ───────────────────────────────────────────────────────────────────────

class DynamicVC(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.channel_states: dict[int, ChannelState] = {}
        self._decay_task: asyncio.Task | None = None

    async def cog_load(self):
        self._decay_task = asyncio.create_task(self._background_loop())

    async def cog_unload(self):
        if self._decay_task:
            self._decay_task.cancel()

    def _get_state(self, channel_id: int) -> ChannelState:
        if channel_id not in self.channel_states:
            self.channel_states[channel_id] = ChannelState()
        return self.channel_states[channel_id]

    # ── Background loop ───────────────────────────────────────────────────────

    async def _background_loop(self):
        await self.bot.wait_until_ready()
        while True:
            await asyncio.sleep(SCORE_DECAY_INTERVAL)
            for state in self.channel_states.values():
                state.decay()
            await asyncio.sleep(STATUS_UPDATE_INTERVAL - SCORE_DECAY_INTERVAL)
            await self._update_all_statuses()

    async def _update_all_statuses(self):
        for guild in self.bot.guilds:
            for channel in guild.voice_channels:
                await self._maybe_update_status(channel)

    async def _maybe_update_status(self, channel: discord.VoiceChannel):
        guild_id = channel.guild.id
        if is_excluded(guild_id, channel.id) or is_frozen(guild_id, channel.id):
            return
        state = self._get_state(channel.id)
        if not state.can_update():
            return
        new_status = score_to_status(state.effective_score())
        await self._set_channel_status(channel, new_status)
        state.mark_updated()

    async def _set_channel_status(self, channel: discord.VoiceChannel, status: str):
        try:
            await channel.edit(status=status)
        except (discord.Forbidden, discord.HTTPException):
            pass

    # ── Voice state listener ──────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if before.channel:
            self._process_signals(member.id, before, after, before.channel)
        if after.channel and after.channel != before.channel:
            self._process_signals(member.id, before, after, after.channel)

    def _process_signals(
        self,
        user_id: int,
        before: discord.VoiceState,
        after: discord.VoiceState,
        channel: discord.VoiceChannel,
    ):
        if is_excluded(channel.guild.id, channel.id):
            return

        state = self._get_state(channel.id)
        is_current = (after.channel == channel)

        was_unmuted = not before.self_mute and not before.mute
        is_unmuted = not after.self_mute and not after.mute and is_current

        if not was_unmuted and is_unmuted:
            state.user_unmuted(user_id)
        elif was_unmuted and not is_unmuted:
            state.user_muted(user_id)

        if not is_current:
            state.user_muted(user_id)
            state.screenshare_ended(user_id)

        if not before.self_stream and after.self_stream and is_current:
            state.screenshare_started(user_id)
        elif before.self_stream and not after.self_stream:
            state.screenshare_ended(user_id)

        if not before.self_video and after.self_video and is_current:
            state.webcam_started(user_id)

    # ── Slash command group ───────────────────────────────────────────────────

    vc_group = app_commands.Group(name="vc", description="Voice channel management")

    # ── Creator or admin commands ─────────────────────────────────────────────

    @vc_group.command(name="name", description="Rename your voice channel")
    @app_commands.describe(
        channel="The voice channel to rename",
        name="New name for the channel",
    )
    async def vc_name(
        self,
        interaction: discord.Interaction,
        channel: discord.VoiceChannel,
        name: str,
    ):
        from cogs.auto_vc import is_creator_or_admin
        if not is_creator_or_admin(interaction.user, channel.id):
            await interaction.response.send_message(
                "❌ Only the room creator or an admin can rename this channel.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        await channel.edit(name=name, reason=f"Renamed by {interaction.user}")
        await interaction.response.send_message(f"✅ Room renamed to **{name}**.", ephemeral=True, delete_after=EPHEMERAL_TTL)

    @vc_group.command(name="limit", description="Set the user limit for your voice channel")
    @app_commands.describe(
        channel="The voice channel to update",
        limit="Max users (0 = unlimited)",
    )
    async def vc_limit(
        self,
        interaction: discord.Interaction,
        channel: discord.VoiceChannel,
        limit: int,
    ):
        from cogs.auto_vc import is_creator_or_admin
        if not is_creator_or_admin(interaction.user, channel.id):
            await interaction.response.send_message(
                "❌ Only the room creator or an admin can change this channel's limit.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        if limit < 0 or limit > 99:
            await interaction.response.send_message(
                "❌ Limit must be between 0 (unlimited) and 99.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        await channel.edit(user_limit=limit, reason=f"Limit set by {interaction.user}")
        label = "unlimited" if limit == 0 else str(limit)
        await interaction.response.send_message(
            f"✅ User limit set to **{label}**.", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    # ── Admin-only commands ───────────────────────────────────────────────────

    @vc_group.command(name="status", description="Show activity score and state for a voice channel")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.describe(channel="The voice channel to inspect")
    async def vc_status(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        guild_id = interaction.guild.id
        state = self.channel_states.get(channel.id)

        score = state.effective_score() if state else 0.0
        frozen = is_frozen(guild_id, channel.id)
        excluded = is_excluded(guild_id, channel.id)
        unmuted_count = len(state.unmute_times) if state else 0
        screensharing_count = len(state.screensharing) if state else 0

        embed = discord.Embed(
            title=f"📊 Activity Status — {channel.name}",
            color=discord.Color.og_blurple(),
        )
        embed.add_field(name="Score", value=f"`{score:.1f}` → {score_to_status(score)}", inline=False)
        embed.add_field(name="Unmuted users", value=str(unmuted_count), inline=True)
        embed.add_field(name="Screensharing", value=str(screensharing_count), inline=True)
        embed.add_field(name="Frozen", value="🧊 Yes" if frozen else "▶️ No", inline=True)
        embed.add_field(name="Excluded (lobby)", value="Yes" if excluded else "No", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True, delete_after=EPHEMERAL_TTL)

    @vc_group.command(name="freeze", description="Freeze automatic status updates for a voice channel")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.describe(channel="The voice channel to freeze")
    async def vc_freeze(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        cfg = get_guild_cfg(interaction.guild.id)
        frozen = cfg.get("frozen", [])
        if channel.id not in frozen:
            frozen.append(channel.id)
        cfg["frozen"] = frozen
        save_guild_cfg(interaction.guild.id, cfg)
        await interaction.response.send_message(
            f"🧊 Status updates **frozen** for **{channel.name}**.", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    @vc_group.command(name="unfreeze", description="Resume automatic status updates for a voice channel")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.describe(channel="The voice channel to unfreeze")
    async def vc_unfreeze(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        cfg = get_guild_cfg(interaction.guild.id)
        cfg["frozen"] = [c for c in cfg.get("frozen", []) if c != channel.id]
        save_guild_cfg(interaction.guild.id, cfg)
        await interaction.response.send_message(
            f"✅ Status updates **resumed** for **{channel.name}**.", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    @vc_group.command(name="set-status", description="Manually set a voice channel's status")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.describe(
        channel="The voice channel to update",
        preset="Pick a preset status",
        custom="Or type a fully custom status",
    )
    async def vc_set_status(
        self,
        interaction: discord.Interaction,
        channel: discord.VoiceChannel,
        preset: str | None = None,
        custom: str | None = None,
    ):
        presets = get_presets(interaction.guild.id)
        if preset and preset in presets:
            new_status = presets[preset]
        elif custom:
            new_status = custom
        else:
            preset_list = "\n".join(f"`{k}` → {v}" for k, v in presets.items())
            await interaction.response.send_message(
                f"Please provide a `preset` or `custom` status.\n\n**Available presets:**\n{preset_list}",
                ephemeral=True,
            delete_after=EPHEMERAL_TTL,
            )
            return
        await self._set_channel_status(channel, new_status)
        await interaction.response.send_message(
            f"✅ Status set to **{new_status}** for **{channel.name}**.\n"
            f"Auto-tracking continues — use `/vc freeze` to lock it.",
            ephemeral=True,
        delete_after=EPHEMERAL_TTL,
        )

    @vc_set_status.autocomplete("preset")
    async def preset_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        presets = get_presets(interaction.guild.id)
        return [
            app_commands.Choice(name=f"{v}  ({k})", value=k)
            for k, v in presets.items()
            if current.lower() in k.lower() or current.lower() in v.lower()
        ][:25]

    @vc_group.command(name="presets", description="List all available status presets")
    async def vc_presets(self, interaction: discord.Interaction):
        presets = get_presets(interaction.guild.id)
        lines = [f"`{k}` → {v}" for k, v in presets.items()]
        embed = discord.Embed(
            title="🏷️ VC Status Presets",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True, delete_after=EPHEMERAL_TTL)

    @vc_group.command(name="preset-add", description="Add a new status preset")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.describe(key="Short key (e.g. 'gaming')", name="Full status text (e.g. '🎮 Getting games in')")
    async def vc_preset_add(self, interaction: discord.Interaction, key: str, name: str):
        cfg = get_guild_cfg(interaction.guild.id)
        presets = cfg.get("presets", DEFAULT_PRESETS.copy())
        presets[key.lower()] = name
        cfg["presets"] = presets
        save_guild_cfg(interaction.guild.id, cfg)
        await interaction.response.send_message(
            f"✅ Added preset `{key.lower()}` → **{name}**", ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    @vc_group.command(name="preset-remove", description="Remove a status preset")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.describe(key="The preset key to remove")
    async def vc_preset_remove(self, interaction: discord.Interaction, key: str):
        cfg = get_guild_cfg(interaction.guild.id)
        presets = cfg.get("presets", DEFAULT_PRESETS.copy())
        if key not in presets:
            await interaction.response.send_message(
                f"❌ No preset found with key `{key}`.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        del presets[key]
        cfg["presets"] = presets
        save_guild_cfg(interaction.guild.id, cfg)
        await interaction.response.send_message(f"✅ Removed preset `{key}`.", ephemeral=True, delete_after=EPHEMERAL_TTL)

    @vc_preset_remove.autocomplete("key")
    async def preset_remove_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        presets = get_presets(interaction.guild.id)
        return [
            app_commands.Choice(name=f"{k} → {v}", value=k)
            for k, v in presets.items()
            if current.lower() in k.lower()
        ][:25]

    @vc_status.error
    @vc_freeze.error
    @vc_unfreeze.error
    @vc_set_status.error
    @vc_preset_add.error
    @vc_preset_remove.error
    async def admin_command_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message(
                "❌ You need the **Manage Channels** permission.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(DynamicVC(bot))
