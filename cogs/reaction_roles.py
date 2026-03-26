"""
cogs/reaction_roles.py — Feature 1: Reaction Role Messages
────────────────────────────────────────────────────────────
Commands (require Manage Roles):
  /setup-roles  — Opens a guided flow to pick roles + emojis,
                  previews the generated message, then posts it.

Events:
  on_raw_reaction_add    — Grants role when user reacts
  on_raw_reaction_remove — Revokes role when user removes reaction
"""

import discord
from discord import app_commands
from discord.ext import commands
from utils import config
from utils.constants import EPHEMERAL_TTL


# ── Helpers ───────────────────────────────────────────────────────────────────

def build_embed(pairs: list[tuple[str, discord.Role]]) -> discord.Embed:
    """Build the reaction role embed from (emoji, role) pairs."""
    embed = discord.Embed(
        title="🎭 Role Selection",
        description="React with an emoji below to receive the associated role.\nReact again to remove it.",
        color=discord.Color.blurple(),
    )
    for emoji, role in pairs:
        embed.add_field(name=emoji, value=role.mention, inline=True)
    return embed


def get_guild_data(guild_id: int) -> dict:
    section = config.get_section("reaction_roles")
    return section.get(str(guild_id), {})


def save_guild_data(guild_id: int, data: dict) -> None:
    section = config.get_section("reaction_roles")
    section[str(guild_id)] = data
    config.update_section("reaction_roles", section)


# ── Modal: edit the embed text before posting ─────────────────────────────────

class EditEmbedModal(discord.ui.Modal, title="Edit Reaction Role Message"):
    embed_title = discord.ui.TextInput(
        label="Title",
        default="🎭 Role Selection",
        max_length=256,
    )
    embed_description = discord.ui.TextInput(
        label="Description",
        style=discord.TextStyle.paragraph,
        default="React with an emoji below to receive the associated role.\nReact again to remove it.",
        max_length=1000,
    )

    def __init__(self, pairs, channel):
        super().__init__()
        self.pairs = pairs
        self.channel = channel

    async def on_submit(self, interaction: discord.Interaction):
        embed = build_embed(self.pairs)
        embed.title = self.embed_title.value
        embed.description = self.embed_description.value

        msg = await self.channel.send(embed=embed)

        # Add reactions to the message
        for emoji, _ in self.pairs:
            await msg.add_reaction(emoji)

        # Persist: message_id + emoji->role_id mapping
        role_map = {emoji: role.id for emoji, role in self.pairs}
        save_guild_data(interaction.guild.id, {
            "message_id": msg.id,
            "channel_id": self.channel.id,
            "roles": role_map,
        })

        await interaction.response.send_message(
            f"✅ Reaction role message posted in {self.channel.mention}!", ephemeral=True, delete_after=EPHEMERAL_TTL
        )


# ── Setup view: pick channel, then confirm/edit ───────────────────────────────

class ConfirmView(discord.ui.View):
    """Shown after user provides emoji-role pairs. Lets them post or edit first."""

    def __init__(self, pairs, channel):
        super().__init__(timeout=120)
        self.pairs = pairs
        self.channel = channel

    @discord.ui.button(label="Post As-Is", style=discord.ButtonStyle.success)
    async def post(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = build_embed(self.pairs)
        msg = await self.channel.send(embed=embed)
        for emoji, _ in self.pairs:
            await msg.add_reaction(emoji)

        role_map = {emoji: role.id for emoji, role in self.pairs}
        save_guild_data(interaction.guild.id, {
            "message_id": msg.id,
            "channel_id": self.channel.id,
            "roles": role_map,
        })

        await interaction.response.send_message(
            f"✅ Posted in {self.channel.mention}!", ephemeral=True, delete_after=EPHEMERAL_TTL
        )
        self.stop()

    @discord.ui.button(label="Edit Text First", style=discord.ButtonStyle.secondary)
    async def edit(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(EditEmbedModal(self.pairs, self.channel))
        self.stop()


# ── Cog ───────────────────────────────────────────────────────────────────────

class ReactionRoles(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ── /setup-roles ──────────────────────────────────────────────────────────

    @app_commands.command(name="setup-roles", description="Create a reaction role message")
    @app_commands.checks.has_permissions(manage_roles=True)
    @app_commands.describe(
        channel="Channel to post the message in",
        pairs="Emoji-role pairs, e.g.  🎮 @Gamer  🎵 @Music  🎨 @Art",
    )
    async def setup_roles(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        pairs: str,
    ):
        """
        Parse the pairs string into (emoji, role) tuples.
        Expected format: <emoji> @Role  <emoji> @Role  ...
        """
        tokens = pairs.split()
        parsed: list[tuple[str, discord.Role]] = []
        errors = []

        i = 0
        while i < len(tokens) - 1:
            emoji = tokens[i]
            role_mention = tokens[i + 1]

            # Extract role ID from mention <@&ID>
            if role_mention.startswith("<@&") and role_mention.endswith(">"):
                role_id = int(role_mention[3:-1])
                role = interaction.guild.get_role(role_id)
                if role:
                    parsed.append((emoji, role))
                else:
                    errors.append(f"Role not found: {role_mention}")
            else:
                errors.append(f"Expected a role mention after {emoji}, got: {role_mention}")
            i += 2

        if not parsed:
            await interaction.response.send_message(
                "❌ No valid emoji-role pairs found.\nFormat: `🎮 @Gamer 🎵 @Music`",
                ephemeral=True,
            delete_after=EPHEMERAL_TTL,
            )
            return

        # Show preview + confirm view
        embed = build_embed(parsed)
        view = ConfirmView(parsed, channel)
        msg = f"**Preview** (will post to {channel.mention}):"
        if errors:
            msg += f"\n⚠️ Skipped: {', '.join(errors)}"

        await interaction.response.send_message(msg, embed=embed, view=view, ephemeral=True, delete_after=EPHEMERAL_TTL)

    # ── Reaction listeners ────────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        await self._handle_reaction(payload, add=True)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent):
        await self._handle_reaction(payload, add=False)

    async def _handle_reaction(self, payload: discord.RawReactionActionEvent, add: bool):
        if payload.user_id == self.bot.user.id:
            return

        data = get_guild_data(payload.guild_id)
        if not data or payload.message_id != data.get("message_id"):
            return

        emoji = str(payload.emoji)
        role_id = data["roles"].get(emoji)
        if not role_id:
            return

        guild = self.bot.get_guild(payload.guild_id)
        role = guild.get_role(role_id)
        member = guild.get_member(payload.user_id)

        if not role or not member:
            return

        if add:
            await member.add_roles(role, reason="Reaction role")
        else:
            await member.remove_roles(role, reason="Reaction role removed")

    # ── Error handler ─────────────────────────────────────────────────────────

    @setup_roles.error
    async def setup_roles_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message(
                "❌ You need the **Manage Roles** permission.", ephemeral=True, delete_after=EPHEMERAL_TTL
            )


async def setup(bot: commands.Bot):
    await bot.add_cog(ReactionRoles(bot))
