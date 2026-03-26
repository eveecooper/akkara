"""
cogs/help_cmd.py — General bot help
─────────────────────────────────────
Commands:
  /help — Overview of all bot features and commands
"""

import discord
from discord import app_commands
from discord.ext import commands
from utils import user_prefs
from utils.constants import EPHEMERAL_TTL


def build_help_embed() -> discord.Embed:
    """Build and return the full Akkara help embed. Importable for use in DMs etc."""
    embed = discord.Embed(
        title="🤖 Akkara — Help",
        description="Here's everything I can do. All goal commands are private (ephemeral) by default.",
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="🎯 Daily Goals",
        value=(
            "`/goal set` `/goal done` `/goal skip` `/goal show`\n"
            "`/my-stats` · `/community-stats`\n"
            "Set a daily goal, mark it done, and track your streak."
        ),
        inline=False,
    )
    embed.add_field(
        name="📋 Checklist & Timers",
        value=(
            "`/checklist show` `/checklist add` `/checklist set`\n"
            "`/timer start` · `/stopwatch start` · `/stopwatch stop`\n"
            "`/log-time` · `/timer cancel`\n"
            "Break goals into steps, track time per item, toggle items done.\n"
            "Use `/checklist help` for detailed instructions."
        ),
        inline=False,
    )
    embed.add_field(
        name="🎙️ Voice Channels",
        value=(
            "`/set-lobby` — designate a join-to-create lobby\n"
            "`/vc name` `/vc limit` `/vc freeze` `/vc unfreeze`\n"
            "`/vc status` `/vc set-status` `/vc presets`\n"
            "Auto-creates personal rooms; channels rename based on activity."
        ),
        inline=False,
    )
    embed.add_field(
        name="🎭 Reaction Roles",
        value=(
            "`/setup-roles channel:#roles pairs:🎮 @Gamer 🎵 @Music`\n"
            "Post a reaction embed — users react to get or remove a role."
        ),
        inline=False,
    )
    embed.add_field(
        name="🛠️ Moderation",
        value=(
            "`/send-msg` · `/delete-msg` · `/delete-msg-all` · `/delete-msg-id`\n"
            "Send messages as the bot or bulk-delete messages. Requires Manage Messages."
        ),
        inline=False,
    )
    embed.add_field(
        name="🔔 Notifications",
        value=(
            "`/notify` — set how the bot reaches you\n"
            "🔒 DM · 🔔 Channel + mention · 🔕 Channel, quiet\n"
            "Applies to: morning nudges, room creation alerts, timer check-ins."
        ),
        inline=False,
    )
    embed.set_footer(text="All commands are slash commands — type / to get started.")
    return embed


class HelpCmd(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="help", description="Show all bot features and commands")
    async def help(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            embed=build_help_embed(), ephemeral=True, delete_after=EPHEMERAL_TTL
        )

    @app_commands.command(name="notify", description="Set how the bot sends you notifications")
    @app_commands.describe(method="How you want to receive bot notifications")
    @app_commands.choices(method=[
        app_commands.Choice(name="🔒 DM — private messages (default)", value="dm"),
        app_commands.Choice(name="🔔 Channel + @mention", value="mention"),
        app_commands.Choice(name="🔕 Channel, quiet (no @mention)", value="quiet"),
    ])
    async def notify(self, interaction: discord.Interaction, method: str):
        user_prefs.set_pref(interaction.user.id, method)
        labels = {
            "dm":      "🔒 **DM** — I'll message you privately.",
            "mention": "🔔 **Channel + mention** — I'll post in the relevant channel and ping you.",
            "quiet":   "🔕 **Channel, quiet** — I'll post in the relevant channel without pinging you.",
        }
        await interaction.response.send_message(
            f"✅ Notification preference updated: {labels[method]}\n"
            f"This applies to morning nudges, room creation alerts, and timer check-ins.",
            ephemeral=True,
        delete_after=EPHEMERAL_TTL,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(HelpCmd(bot))
