"""
utils/constants.py — Bot-wide configurable constants
─────────────────────────────────────────────────────
Tune these values without hunting through individual cog files.
"""

# How long (seconds) before ephemeral bot responses auto-delete.
# Ephemeral messages are only visible to the invoking user;
# this keeps channels tidy even if they forget to dismiss them.
EPHEMERAL_TTL = 300  # 5 minutes
