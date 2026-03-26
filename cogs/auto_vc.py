"""
cogs/auto_vc.py — Feature 2: Auto-Create Voice Channels
─────────────────────────────────────────────────────────
Commands (require Manage Channels OR be the channel creator):
  /set-lobby <channel>  — Designate the "join to create" lobby channel

Behavior:
  - User joins lobby → bot creates "{User}'s Room" in same category
  - Notification sent per user's /notify preference (DM by default)
  - Last user leaves → bot waits EMPTY_CHANNEL_TIMEOUT then deletes if still empty
  - Only the channel creator or admins can configure their channel
  - On startup, ghost channels (deleted outside bot) are cleaned from config
"""

import asyncio
import discord
from discord import app_commands
from discord.ext import commands
from utils import config
from utils import user_prefs
from utils.user_prefs import AKKARA_BOT_CHANNEL_ID

# ── Constants ─────────────────────────────────────────────────────────────────
EMPTY_CHANNEL_TIMEOUT = 300  # seconds before deleting empty channel (5 min)
EPHEMERAL_TTL = 300  # 5 minutes

# ── Config helpers ─────────────────────────────────────────────────────────────

def get_guild_data(guild_id: int) -> dict:
    """Always reads fresh from disk."""
    section = config.get_section("auto_vc")
    return section.get(str(guild_id), {"lobby_channel_id": None, "active_channels": []})


def save_guild_data(guild_id: int, data: dict) -> None:
    """Reads fresh before writing to avoid overwriting concurrent changes."""
    section = config.get_section("auto_vc")
    section[str(guild_id)] = data
    config.update_section("auto_vc", section)



def next_room_number(active_channels_data: list[dict]) -> int:
    """Return the lowest available room number (fills gaps)."""
    used = {ch["number"] for ch in active_channels_data}
    n = 1
    while n in used:
        n += 1
    return n


def get_creator_id(guild_id: int, channel_id: int) -> int | None:
    """Return the user ID of whoever created this auto-VC."""
    data = get_guild_data(guild_id)
    for ch in data.get("active_channels", []):
        if ch["channel_id"] == channel_id:
            return ch.get("creator_id")
    return None


def is_creator_or_admin(member: discord.Member, channel_id: int) -> bool:
    """Check if member is the channel creator or has admin permissions."""
    if member.guild_permissions.administrator or member.guild_permissions.manage_channels:
        return True
    creator_id = get_creator_id(member.guild.id, channel_id)
    return creator_id == member.id


# ── Modal: configure channel name + limit ─────────────────────────────────────

class ConfigureChannelModal(discord.ui.Modal, title="Configure Your Room"):
    channel_name = discord.ui.TextInput(
        label="Room Name",
        placeholder="e.g. Chill Zone, Game Night...",
        max_length=100,
        required=False,
    )
    user_limit = discord.ui.TextInput(
        label="User Limit (0 = unlimited)",
        placeholder="e.g. 5",
        max_length=2,
        required=False,
    )

    def __init__(self, channel: discord.VoiceChannel):
        super().__init__()
        self.channel = channel
        self.channel_name.default = channel.name
        self.user_limit.default = str(channel.user_limit) if channel.user_limit else "0"

    async def on_submit(self, interaction: discord.Interaction):
        edits = {}
        feedback = []

        new_name = self.channel_name.value.strip()
        if new_name and new_name != self.channel.name:
            edits["name"] = new_name
            feedback.append(f"**Name:** {new_name}")

        limit_str = self.user_limit.value.strip()
        if limit_str:
            try:
                limit = int(limit_str)
                if limit < 0 or limit > 99:
                    raise ValueError
                edits["user_limit"] = limit
                feedback.append(f"**Limit:** {'Unlimited' if limit == 0 else str(limit)}")
            except ValueError:
                await interaction.response.send_message(
                    "❌ User limit must be a number between 0 and 99.", ephemeral=True, delete_after=EPHEMERAL_TTL
                )
                return

        if edits:
            try:
                await self.channel.edit(**edits, reason=f"Configured by {interaction.user}")
            except discord.Forbidden:
                await interaction.response.send_message(
                    "❌ I don't have permission to edit that channel.", ephemeral=True, delete_after=EPHEMERAL_TTL
                )
                return

        summary = "\n".join(feedback) if feedback else "No changes made."
        await interaction.response.send_message(f"✅ Room updated!\n{summary}", ephemeral=True, delete_after=EPHEMERAL_TTL)


# ── Button view: sent with room creation notification ─────────────────────────

class ConfigureButton(discord.ui.View):
    def __init__(self, channel: discord.VoiceChannel, creator_id: int):
        super().__init__(timeout=EMPTY_CHANNEL_TIMEOUT)
        self.channel = channel
        self.creator_id = creator_id

    @discord.ui.button(label="⚙️ Configure Room", style=discord.ButtonStyle.primary)
    async def configure(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not is_creator_or_admin(interaction.user, self.channel.id):
            await interaction.response.send_message(
                "❌ Only the room creator or an admin can configure this channel.",
                ephemeral=True,
            delete_after=EPHEMERAL_TTL,
            )
            return
        guild = interaction.guild
        if guild and not guild.get_channel(self.channel.id):
            await interaction.response.send_message(
                "❌ That room no longer exists.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return
        await interaction.response.send_modal(ConfigureChannelModal(self.channel))

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


# ── Cog ───────────────────────────────────────────────────────────────────────

class AutoVC(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ── Startup: clean ghost channels from config ─────────────────────────────

    @commands.Cog.listener()
    async def on_ready(self):
        """Remove any tracked channels that no longer exist in Discord."""
        for guild in self.bot.guilds:
            data = get_guild_data(guild.id)
            active = data.get("active_channels", [])
            valid = [ch for ch in active if guild.get_channel(ch["channel_id"]) is not None]
            if len(valid) != len(active):
                removed = len(active) - len(valid)
                data["active_channels"] = valid
                save_guild_data(guild.id, data)
                print(f"  ↳ Cleaned {removed} ghost channel(s) from config for guild {guild.id}")

    # ── /set-lobby ────────────────────────────────────────────────────────────

    @app_commands.command(name="set-lobby", description="Set the 'join to create' voice channel")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.describe(channel="The voice channel users join to create a new VC")
    async def set_lobby(self, interaction: discord.Interaction, channel: discord.VoiceChannel):
        data = get_guild_data(interaction.guild.id)
        data["lobby_channel_id"] = channel.id
        save_guild_data(interaction.guild.id, data)

        # Register lobby as excluded from dynamic status updates
        dvc_section = config.get_section("dynamic_vc")
        guild_key = str(interaction.guild.id)
        if guild_key not in dvc_section:
            dvc_section[guild_key] = {}
        excluded = dvc_section[guild_key].get("excluded", [])
        if channel.id not in excluded:
            excluded.append(channel.id)
        dvc_section[guild_key]["excluded"] = excluded
        config.update_section("dynamic_vc", dvc_section)

        await interaction.response.send_message(
            f"✅ Lobby set to **{channel.name}**.\n"
            f"Users who join will get their own room named after them.",
            ephemeral=True,
        delete_after=EPHEMERAL_TTL,
        )

    # ── Voice state listener ──────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        data = get_guild_data(member.guild.id)
        lobby_id = data.get("lobby_channel_id")
        if not lobby_id:
            return

        # User joined the lobby → create their room
        if after.channel and after.channel.id == lobby_id:
            await self._create_room(member, after.channel)

        # User left a channel → fire cleanup as background task so we don't block
        if before.channel and before.channel.id != lobby_id:
            asyncio.create_task(self._cleanup_room(member.guild, before.channel))

    async def _create_room(self, member: discord.Member, lobby: discord.VoiceChannel):
        # Read fresh config right before writing
        data = get_guild_data(member.guild.id)
        active = data.get("active_channels", [])
        number = next_room_number(active)
        name = f"{member.display_name}'s Room"

        new_channel = await member.guild.create_voice_channel(
            name=name,
            category=lobby.category,
            reason=f"Auto-VC created for {member.display_name}",
        )

        active.append({
            "channel_id": new_channel.id,
            "number": number,
            "creator_id": member.id,
        })
        data["active_channels"] = active
        save_guild_data(member.guild.id, data)

        await member.move_to(new_channel)

        # Ensure the bot can send messages and receive slash commands in the VC text chat
        await new_channel.set_permissions(
            member.guild.me,
            send_messages=True,
            use_application_commands=True,
            read_messages=True,
        )

        view = ConfigureButton(new_channel, member.id)
        await new_channel.send(
            f"👋 {member.mention} Your room **{name}** was created! "
            f"Click below to configure it, or use `/vc` commands here.",
            view=view,
        )

    async def _cleanup_room(self, guild: discord.Guild, channel: discord.VoiceChannel):
        # Read fresh config
        data = get_guild_data(guild.id)
        tracked_ids = {ch["channel_id"] for ch in data.get("active_channels", [])}

        if channel.id not in tracked_ids:
            return  # Not a managed channel

        if len(channel.members) > 0:
            return  # Still has people in it

        print(f"  ↳ {channel.name} is empty, waiting {EMPTY_CHANNEL_TIMEOUT}s...")
        await asyncio.sleep(EMPTY_CHANNEL_TIMEOUT)

        # Re-fetch after sleep — someone may have rejoined or deleted it manually
        channel = guild.get_channel(channel.id)
        if channel is None:
            pass  # Already gone, just clean config below
        elif len(channel.members) > 0:
            print(f"  ↳ Someone rejoined, cancelling delete")
            return
        else:
            try:
                await channel.delete(reason="Auto-VC empty, cleaning up")
                print(f"  ↳ Deleted empty channel")
            except discord.NotFound:
                pass

        # Clean from config (re-read after sleep to avoid overwriting new channels)
        data = get_guild_data(guild.id)
        channel_id = channel.id if channel else 0
        data["active_channels"] = [
            ch for ch in data["active_channels"] if ch["channel_id"] != channel_id
        ]
        save_guild_data(guild.id, data)

    # ── Error handler ─────────────────────────────────────────────────────────

    @set_lobby.error
    async def set_lobby_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message(
                "❌ You need the **Manage Channels** permission.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(AutoVC(bot))
