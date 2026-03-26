"""
cogs/moderation.py — Bot message and channel management
─────────────────────────────────────────────────────────
All commands require Manage Messages permission.

Commands:
  /send-msg <text> [channel]    — Send a message as the bot
  /delete-msg <count> [channel] — Delete the last X messages
  /delete-msg-all [channel]     — Delete ALL messages in a channel
  /delete-msg-id <id> [channel] — Delete a specific message by ID
"""

import discord
from discord import app_commands
from discord.ext import commands
from utils.constants import EPHEMERAL_TTL


class Moderation(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="send-msg", description="Send a message as the bot")
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.describe(
        text="The message to send",
        channel="Channel to send to (defaults to current channel)",
    )
    async def send_msg(
        self,
        interaction: discord.Interaction,
        text: str,
        channel: discord.TextChannel = None,
    ):
        target = channel or interaction.channel
        await target.send(text)
        where = f"in {target.mention}" if channel else "here"
        await interaction.response.send_message(f"✅ Message sent {where}.", ephemeral=True, delete_after=EPHEMERAL_TTL)

    @app_commands.command(name="delete-msg", description="Delete the last X messages in a channel")
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.describe(
        count="Number of messages to delete (max 100)",
        channel="Channel to delete from (defaults to current channel)",
    )
    async def delete_msg(
        self,
        interaction: discord.Interaction,
        count: int,
        channel: discord.TextChannel = None,
    ):
        if count < 1 or count > 100:
            await interaction.response.send_message(
                "❌ Count must be between 1 and 100.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return

        target = channel or interaction.channel
        await interaction.response.defer(ephemeral=True)
        deleted = await target.purge(limit=count)
        await interaction.followup.send(f"✅ Deleted {len(deleted)} message(s).", ephemeral=True)

    @app_commands.command(name="delete-msg-all", description="Delete ALL messages in a channel ⚠️")
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.describe(channel="Channel to clear (defaults to current channel)")
    async def delete_msg_all(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel = None,
    ):
        target = channel or interaction.channel
        await interaction.response.defer(ephemeral=True)

        total = 0
        while True:
            deleted = await target.purge(limit=100)
            total += len(deleted)
            if len(deleted) < 100:
                break

        await interaction.followup.send(
            f"✅ Deleted {total} message(s) from {target.mention}.", ephemeral=True
        )

    @app_commands.command(name="delete-msg-id", description="Delete a specific message by its ID")
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.describe(
        message_id="The ID of the message to delete",
        channel="Channel the message is in (defaults to current channel)",
    )
    async def delete_msg_id(
        self,
        interaction: discord.Interaction,
        message_id: str,
        channel: discord.TextChannel = None,
    ):
        target = channel or interaction.channel

        try:
            msg_id = int(message_id)
        except ValueError:
            await interaction.response.send_message(
                "❌ Invalid message ID — must be a number.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
            return

        try:
            msg = await target.fetch_message(msg_id)
            await msg.delete()
            await interaction.response.send_message("✅ Message deleted.", ephemeral=True, delete_after=EPHEMERAL_TTL)
        except discord.NotFound:
            await interaction.response.send_message(
                "❌ Message not found. Make sure you have the right channel selected.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ I don't have permission to delete that message.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message(
                "❌ You need the **Manage Messages** permission.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(Moderation(bot))
