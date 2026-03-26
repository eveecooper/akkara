# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the Bot

```bash
# Install dependencies (use a venv)
pip install -r requirements.txt

# Run
python bot.py
```

Environment: copy `.env.example` to `.env` and set `BOT_TOKEN`.

## Architecture

**Entry point:** `bot.py` — loads cogs, syncs slash commands to a single guild (`id=1479569520468299891`), and starts the bot. Nothing else lives here.

**Cogs** (`cogs/`) — each file is a self-contained feature loaded via `bot.load_extension()`:
- `reaction_roles.py` — `/setup-roles`: emoji→role mapping via reaction embeds
- `auto_vc.py` — `/set-lobby`: join-to-create voice channels, auto-deleted when empty
- `dynamic_vc.py` — `/vc` group: auto-renames VC statuses based on activity scores
- `daily_goals.py` — `/goal` group, `/my-stats`, `/community-stats`, `/goals-config` group: per-user daily goal tracking with scheduler

**Utils** (`utils/`):
- `config.py` — all persistence via a single `config.json` file; cogs call `get_section(name)` / `update_section(name, data)` — always reads fresh from disk before writing to avoid overwrites
- `goals_store.py` — goals-specific CRUD over `goals.json`
- `goals_chart.py` — matplotlib chart generation for `/my-stats`

## Adding a New Cog

1. Create `cogs/your_feature.py` with an `async def setup(bot)` that calls `await bot.add_cog(...)`
2. Add `"cogs.your_feature"` to the `COGS` list in `bot.py`
3. Use `config.get_section("your_feature")` / `config.update_section(...)` for persistence — no other files need changing

## Key Details

- **Slash commands only** — no prefix commands are used despite `command_prefix="!"` in setup
- **Guild-scoped sync** — `bot.tree.sync(guild=...)` in `on_ready` syncs to one guild only; new commands won't appear globally
- **Hardcoded channel IDs** — `DAILY_GOALS_CHANNEL_ID` in `daily_goals.py` and `BOT_COMMANDS_CHANNEL_ID` in `auto_vc.py` are pinned to specific channels
- **Scheduler** — `daily_goals.py` runs a background `asyncio.Task` loop that sleeps until the configured post time; it's started in `cog_load` and cancelled in `cog_unload`
