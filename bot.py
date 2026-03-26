"""
bot.py — Entry point
Loads all cogs and starts the bot. Nothing else lives here.
"""

import discord
from discord.ext import commands
import os
from dotenv import load_dotenv

load_dotenv()

# ── Intents ──────────────────────────────────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.reactions = True
intents.voice_states = True

# ── Bot setup ─────────────────────────────────────────────────────────────────
bot = commands.Bot(command_prefix="!", intents=intents)

COGS = [
    "cogs.reaction_roles",
    "cogs.auto_vc",
    "cogs.dynamic_vc",
    "cogs.checklist",
    "cogs.daily_goals",
    "cogs.moderation",
    "cogs.help_cmd",
]

GUILD = discord.Object(id=1479569520468299891)

@bot.event
async def on_ready():
    bot.tree.copy_global_to(guild=GUILD)
    await bot.tree.sync(guild=GUILD)
    print(f"✅ Logged in as {bot.user} ({bot.user.id})")
    print(f"✅ Slash commands synced")

async def main():
    async with bot:
        for cog in COGS:
            await bot.load_extension(cog)
            print(f"  ↳ Loaded {cog}")
        await bot.start(os.getenv("BOT_TOKEN"))

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
