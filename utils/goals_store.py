"""
utils/goals_store.py — Goals data storage
──────────────────────────────────────────
Separate from config.json — this file grows over time as users log goals.
All reads/writes go through these helpers.

Data structure in goals.json:
{
  "guild_id": {
    "user_id": [
      {
        "date": "2026-03-08",
        "goal_text": "Send 3 applications",
        "status": "done",          # pending | done | skipped | na
        "set_at": "2026-03-08T09:15:00",
        "completed_at": "2026-03-08T14:32:00",  # null if not done
        "nudge_method": "ephemeral"  # ephemeral | dm
      },
      ...
    ]
  }
}
"""

import json
import os
from datetime import date, datetime

GOALS_PATH = os.path.join(os.path.dirname(__file__), "..", "goals.json")


# ── Low-level read/write ──────────────────────────────────────────────────────

def _load() -> dict:
    if not os.path.exists(GOALS_PATH):
        return {}
    with open(GOALS_PATH, "r") as f:
        return json.load(f)


def _save(data: dict) -> None:
    with open(GOALS_PATH, "w") as f:
        json.dump(data, f, indent=2)


# ── User goal helpers ─────────────────────────────────────────────────────────

def get_user_goals(guild_id: int, user_id: int) -> list[dict]:
    """Return all goal entries for a user."""
    data = _load()
    return data.get(str(guild_id), {}).get(str(user_id), [])


def get_today_goal(guild_id: int, user_id: int) -> dict | None:
    """Return today's goal entry if it exists."""
    today = date.today().isoformat()
    for entry in get_user_goals(guild_id, user_id):
        if entry["date"] == today:
            return entry
    return None


def get_yesterday_goal(guild_id: int, user_id: int) -> dict | None:
    """Return yesterday's goal entry if it exists."""
    from datetime import timedelta
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    for entry in get_user_goals(guild_id, user_id):
        if entry["date"] == yesterday:
            return entry
    return None


def set_goal(guild_id: int, user_id: int, goal_text: str, nudge_method: str = "ephemeral") -> dict:
    """Create or update today's goal entry. Preserves checklist and time_minutes if already set."""
    data = _load()
    guild_key = str(guild_id)
    user_key = str(user_id)
    today = date.today().isoformat()

    data.setdefault(guild_key, {}).setdefault(user_key, [])
    entries = data[guild_key][user_key]

    existing = next((e for e in entries if e["date"] == today), None)
    entries = [e for e in entries if e["date"] != today]

    entry = {
        "date": today,
        "goal_text": goal_text,
        "status": "pending",
        "set_at": datetime.now().isoformat(timespec="seconds"),
        "completed_at": None,
        "nudge_method": nudge_method,
    }
    if existing:
        for field in ("checklist", "time_minutes"):
            if field in existing:
                entry[field] = existing[field]
    entries.append(entry)
    data[guild_key][user_key] = entries
    _save(data)
    return entry


def update_goal_status(guild_id: int, user_id: int, status: str) -> dict | None:
    """Update today's goal status. Returns updated entry or None if no goal set today."""
    data = _load()
    guild_key = str(guild_id)
    user_key = str(user_id)
    today = date.today().isoformat()

    entries = data.get(guild_key, {}).get(user_key, [])
    for entry in entries:
        if entry["date"] == today:
            entry["status"] = status
            if status == "done":
                entry["completed_at"] = datetime.now().isoformat(timespec="seconds")
            _save(data)
            return entry
    return None


def mark_na_for_yesterday(guild_id: int, user_id: int) -> None:
    """If yesterday had a pending goal (no response), mark it NA."""
    from datetime import timedelta
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    data = _load()
    guild_key = str(guild_id)
    user_key = str(user_id)

    for entry in data.get(guild_key, {}).get(user_key, []):
        if entry["date"] == yesterday and entry["status"] == "pending":
            entry["status"] = "na"
            _save(data)
            return


# ── Checklist helpers ─────────────────────────────────────────────────────────

def set_checklist(guild_id: int, user_id: int, items: list[dict]) -> bool:
    """Replace today's checklist. Returns False if no goal today."""
    data = _load()
    today = date.today().isoformat()
    for entry in data.get(str(guild_id), {}).get(str(user_id), []):
        if entry["date"] == today:
            entry["checklist"] = items
            _save(data)
            return True
    return False

def set_checklist_item_state(guild_id: int, user_id: int, index: int, done: bool) -> bool:
    """
    Updates the completion state of a specific checklist item for a user's goal.
    
    Args:
        guild_id (int): The Discord guild/server ID.
        user_id (int): The Discord user ID.
        index (int): The index of the checklist item to update (0-based).
        done (bool): The completion state to set (True for done, False for not done).
    
    Returns:
        bool: True if the checklist item state was successfully updated, False otherwise.
              Returns False if no goal entry exists, the entry has no checklist, or the index is out of bounds.
    
    Note:
        The return value depends on the return value of set_checklist(), which should return True on success.
    """
    
    entry = get_today_goal(guild_id, user_id)
    if not entry or "checklist" not in entry:
        return False
    checklist = entry["checklist"]
    if not (0 <= index < len(checklist)):
        return False
    checklist[index]["done"] = done
    return set_checklist(guild_id, user_id, checklist)

def toggle_checklist_item(guild_id: int, user_id: int, index: int) -> bool | None:
    """Toggle a checklist item. Returns new done state, or None if not found."""
    data = _load()
    today = date.today().isoformat()
    for entry in data.get(str(guild_id), {}).get(str(user_id), []):
        if entry["date"] == today:
            checklist = entry.get("checklist", [])
            if 0 <= index < len(checklist):
                checklist[index]["done"] = not checklist[index]["done"]
                entry["checklist"] = checklist
                _save(data)
                return checklist[index]["done"]
    return None


def log_time(guild_id: int, user_id: int, minutes: int, item_index: int | None = None) -> bool:
    """Record time (minutes) for today's goal or a specific checklist item. Returns False if not found."""
    data = _load()
    today = date.today().isoformat()
    for entry in data.get(str(guild_id), {}).get(str(user_id), []):
        if entry["date"] == today:
            if item_index is None:
                entry["time_minutes"] = minutes
            else:
                checklist = entry.get("checklist", [])
                if 0 <= item_index < len(checklist):
                    checklist[item_index]["time_minutes"] = minutes
                    entry["checklist"] = checklist
                else:
                    return False
            _save(data)
            return True
    return False


# ── Stats helpers ─────────────────────────────────────────────────────────────

def get_user_stats(guild_id: int, user_id: int) -> dict:
    """Compute personal stats for a user."""
    entries = get_user_goals(guild_id, user_id)
    resolved = [e for e in entries if e["status"] in ("done", "skipped", "na")]
    done = [e for e in entries if e["status"] == "done"]
    total_set = len([e for e in entries if e["status"] != "na" or e.get("goal_text")])

    completion_rate = (len(done) / len(resolved) * 100) if resolved else 0

    # Calculate current streak (consecutive done days)
    streak = 0
    for entry in sorted(entries, key=lambda x: x["date"], reverse=True):
        if entry["status"] == "done":
            streak += 1
        elif entry["status"] in ("skipped", "na"):
            break

    return {
        "total_set": total_set,
        "total_done": len(done),
        "completion_rate": round(completion_rate, 1),
        "current_streak": streak,
        "total_entries": len(entries),
    }


def get_community_stats(guild_id: int) -> dict:
    """Compute aggregate stats across all users in a guild."""
    from datetime import timedelta
    data = _load()
    guild_data = data.get(str(guild_id), {})

    # This week's entries
    today = date.today()
    week_start = (today - timedelta(days=today.weekday())).isoformat()

    week_goals = 0
    week_done = 0
    all_done = 0
    all_set = 0
    active_users = set()

    for user_id, entries in guild_data.items():
        for entry in entries:
            all_set += 1
            if entry["status"] == "done":
                all_done += 1
            if entry["date"] >= week_start:
                week_goals += 1
                active_users.add(user_id)
                if entry["status"] == "done":
                    week_done += 1

    return {
        "week_goals": week_goals,
        "week_done": week_done,
        "week_active_users": len(active_users),
        "all_time_set": all_set,
        "all_time_done": all_done,
    }
