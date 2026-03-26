# Discord Bot

A clean, modular Discord bot with three features built for easy expansion.

---

## Features

### 1. Reaction Roles (`/setup-roles`)
Create a role-selection message with emoji reactions. Users react to get a role, unreact to remove it.

**Usage:**
```
/setup-roles channel:#roles pairs:🎮 @Gamer 🎵 @Music 🎨 @Art
```
- Bot generates a formatted embed preview
- You can edit the title/description before posting
- Requires: **Manage Roles** permission

---

### 2. Auto Voice Channels (`/set-lobby`)
Designate a "join to create" lobby VC. Anyone who joins it gets their own numbered room that deletes itself when empty.

**Usage:**
```
/set-lobby channel:#➕ Create a Channel
```
- Creates Room 1, Room 2, etc. (fills gaps — no permanent number drift)
- Requires: **Manage Channels** permission

---

### 3. Dynamic VC Naming
Voice channels automatically rename themselves based on activity level.

| Score | Name |
|-------|------|
| 60+   | 🎉 Party Room |
| 30–59 | ☕ Coffee Shop |
| 1–29  | 📚 Library |
| 0     | 🔇 Silent Room |

**Activity signals tracked:**
- Time spent unmuted (accrued per second)
- Screenshare active (+20 bonus)
- Webcam on (+5 bonus)
- Score decays passively when quiet

**Commands** (all require Manage Channels):
```
/vc rename channel:#room preset:party          # Use a preset
/vc rename channel:#room custom:Our Fun Room   # Custom name
/vc freeze channel:#room                        # Stop auto-naming
/vc unfreeze channel:#room                      # Resume auto-naming
/vc status channel:#room                        # Debug view
/vc presets                                     # List presets
/vc preset-add key:gaming name:🎮 Gaming Sesh  # Add preset
/vc preset-remove key:gaming                    # Remove preset
```

---

## Setup

### 1. Create a Discord Application
1. Go to https://discord.com/developers/applications
2. Create a new application → add a Bot
3. Under **Bot**: enable **SERVER MEMBERS INTENT** and **MESSAGE CONTENT INTENT**
4. Copy your bot token

### 2. Invite the Bot
Use this URL (replace `YOUR_CLIENT_ID`):
```
https://discord.com/api/oauth2/authorize?client_id=YOUR_CLIENT_ID&permissions=293208473600&scope=bot%20applications.commands
```

**Required permissions included in that link:**
- Manage Roles
- Manage Channels
- Move Members
- Read Messages / Send Messages
- Add Reactions
- Read Message History

### 3. Install & Run
```bash
# Clone / download the bot files
cd discord-bot

# Install dependencies
pip install -r requirements.txt

# Configure your token
cp .env.example .env
# Edit .env and paste your BOT_TOKEN

# Run
python bot.py
```

---

## Adding New Features

1. Create a new file in `cogs/` (copy the structure of any existing cog)
2. Add your cog path to the `COGS` list in `bot.py`
3. Use `config.get_section("your_feature")` and `config.update_section(...)` for persistence

That's it — no changes needed to any other file.

---

## File Structure

```
discord-bot/
├── bot.py                  # Entry point — loads cogs, nothing else
├── config.json             # Auto-created on first run
├── .env                    # Your bot token (never commit this)
├── .env.example            # Template
├── requirements.txt
└── cogs/
    ├── reaction_roles.py   # Feature 1
    ├── auto_vc.py          # Feature 2
    └── dynamic_vc.py       # Feature 3
└── utils/
    └── config.py           # Shared JSON read/write helpers
```
