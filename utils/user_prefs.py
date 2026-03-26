"""
utils/user_prefs.py — Unified per-user notification preferences
────────────────────────────────────────────────────────────────
One setting controls how every bot notification reaches the user:
  "dm"      — private DM (default); falls back to channel silently if DMs closed
  "mention" — post in the relevant channel with @mention
  "quiet"   — post in the relevant channel with no @mention

Set with /notify. Stored in config.json under "user_prefs".
"""

import discord
from utils import config

AKKARA_BOT_CHANNEL_ID = 1480672102989172959  # #akkara-bot — all bot comms go here

VALID = ("dm", "mention", "quiet")
DEFAULT = "mention"  # channel-based by default; users opt into DM via /notify

LABELS = {
    "dm":      "🔒 DM (private)",
    "mention": "🔔 Channel + @mention",
    "quiet":   "🔕 Channel, quiet",
}


def get_pref(user_id: int) -> str:
    return config.get_section("user_prefs").get(str(user_id), DEFAULT)


def set_pref(user_id: int, pref: str) -> None:
    section = config.get_section("user_prefs")
    section[str(user_id)] = pref
    config.update_section("user_prefs", section)


async def send_notification(
    bot,
    guild_id: int,
    user_id: int,
    content: str,
    channel_id: int,
    *,
    view: discord.ui.View | None = None,
) -> discord.Message | None:
    """
    Send a notification according to the user's preference.
    Returns the Message sent, or None if delivery failed.

    DM pref: tries DM first, silently falls back to quiet channel post if DMs are closed.
    """
    pref = get_pref(user_id)
    guild = bot.get_guild(guild_id)
    member = guild.get_member(user_id) if guild else None
    if not member:
        return None

    if pref == "dm":
        try:
            return await member.send(content, view=view)
        except discord.Forbidden:
            pref = "quiet"  # DMs closed — fall back to quiet channel post

    channel = guild.get_channel(channel_id) if guild else None
    if not channel:
        return None

    prefix = f"{member.mention} " if pref == "mention" else f"**{member.display_name}** "
    try:
        return await channel.send(f"{prefix}{content}", view=view)
    except (discord.Forbidden, discord.HTTPException):
        return None
