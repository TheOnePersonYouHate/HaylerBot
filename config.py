"""Configuration loaded from environment / .env file."""
import os
import sys
from pathlib import Path

from dotenv import load_dotenv


def _base_dir() -> Path:
    """Folder to read .env / data files from and write state to. Next to the
    executable when bundled (PyInstaller standalone), else next to the source.
    Keeps the app working no matter what the launch directory is."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE_DIR = _base_dir()
load_dotenv(BASE_DIR / ".env")


def _under_base(p: str) -> str:
    """Resolve a (possibly relative) data-file path against BASE_DIR."""
    q = Path(p)
    return str(q if q.is_absolute() else BASE_DIR / q)


def _require(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise SystemExit(
            f"Missing required env var {name!r}. "
            "Copy .env.example to .env and fill it in."
        )
    return value


def _non_negative_float(name: str, default: str) -> float:
    raw = os.getenv(name, default)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise SystemExit(f"{name} must be a number of seconds.") from None
    if value < 0:
        raise SystemExit(f"{name} must be >= 0.")
    return value


def _int_env(name: str, default: str, *, minimum: int) -> int:
    raw = os.getenv(name, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise SystemExit(f"{name} must be an integer.") from None
    if value < minimum:
        raise SystemExit(f"{name} must be >= {minimum}.")
    return value


def _id_set(name: str) -> set:
    """Comma-separated Discord snowflakes. Empty is fine. Bad tokens fail startup."""
    out = set()
    raw = os.getenv(name, "")
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        if not part.lstrip("-").isdigit():
            raise SystemExit(f"{name} must be comma-separated Discord role IDs.")
        out.add(int(part))
    return out


# --- Discord ---
DISCORD_TOKEN = _require("DISCORD_TOKEN")

# Channels the crew operate in -- one or more IDs, comma-separated, across any
# servers the bot is in (e.g. RP_CHANNEL_ID=111,222).
RP_CHANNEL_IDS = {
    int(x) for x in os.getenv("RP_CHANNEL_ID", "").replace(" ", "").split(",") if x
}
if not RP_CHANNEL_IDS:
    raise SystemExit("Set RP_CHANNEL_ID in .env (one or more channel IDs, comma-separated).")

# Channels where the crew reply ONLY when a crew member is explicitly named
# (no conversation-continuity guessing). Good for shared / test channels.
STRICT_CHANNEL_IDS = {
    int(x) for x in os.getenv("STRICT_CHANNEL_ID", "").replace(" ", "").split(",") if x
}

# How long (seconds) an un-addressed follow-up still continues the conversation
# with the last-engaged NPC. Pause longer than this and the crew disengage, so
# you can talk out-of-context freely. ~60 keeps natural back-and-forth smooth (no
# re-naming every line); the relevance gate + OOC markers still filter stray chatter.
CONTINUITY_SECONDS = int(os.getenv("CONTINUITY_SECONDS", "60"))

# Idle seconds before an unsaved scene is auto-written to the ship's log.
# /recap still works any time. Shutdown also flushes a dirty log.
RECAP_IDLE_SECONDS = int(os.getenv("RECAP_IDLE_SECONDS", "600"))

# Optional. Slash commands now sync to every server the bot is in, so this is
# unused -- kept only for backward compatibility with older .env files.
GUILD_ID = int(os.getenv("GUILD_ID") or 0)

# --- Local LLM (LM Studio's OpenAI-compatible server) ---
# 127.0.0.1 (not "localhost") avoids slow IPv6 resolution on Windows.
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://127.0.0.1:1234/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "google/gemma-4-31b")
# LM Studio ignores the key, but the OpenAI client requires a non-empty value.
LLM_API_KEY = os.getenv("LLM_API_KEY", "lm-studio")

# --- Cloud fallback (xAI / Grok) ---
# If LM Studio is offline, the bot falls back to xAI so the crew stays online.
# Leave XAI_API_KEY blank to disable the fallback (local only).
XAI_API_KEY = os.getenv("XAI_API_KEY", "")
XAI_BASE_URL = os.getenv("XAI_BASE_URL", "https://api.x.ai/v1")
XAI_MODEL = os.getenv("XAI_MODEL", "grok-4.3")

# How many replies may generate on the local GPU at once before new ones
# overflow to xAI (when XAI_API_KEY is set). Match this to LM Studio's parallel
# slots (its default is 4). Set to 0 to disable overflow and always use local.
LOCAL_MAX_INFLIGHT = int(os.getenv("LOCAL_MAX_INFLIGHT", "4"))

# --- Characters ---
CHARACTERS_FILE = _under_base(os.getenv("CHARACTERS_FILE", "characters.yaml"))

# --- Persistence ---
STATE_FILE = _under_base(os.getenv("STATE_FILE", "ship_state.json"))
LOG_FILE = _under_base(os.getenv("LOG_FILE", "chronicle.json"))
PENDING_FILE = _under_base(os.getenv("PENDING_FILE", "pending.json"))
LOCATIONS_FILE = _under_base(os.getenv("LOCATIONS_FILE", "locations.json"))
PLOT_FILE = _under_base(os.getenv("PLOT_FILE", "plot.json"))
PLAYER_LOCATIONS_FILE = _under_base(os.getenv("PLAYER_LOCATIONS_FILE", "player_locations.json"))
PINS_FILE = _under_base(os.getenv("PINS_FILE", "pins.json"))
SCENE_FILE = _under_base(os.getenv("SCENE_FILE", "scene.json"))

# Minimum seconds between user-triggered LLM memory calls (/recap and /pin extract).
# Idle and shutdown recap are not gated; they are how the scene seed gets written.
MEMORY_LLM_COOLDOWN = int(os.getenv("MEMORY_LLM_COOLDOWN", "120"))

# Per-user and per-channel gaps between player-triggered LLM calls (replies,
# continuity checks, /recap, /pin extract). One message that hails several
# crew is one turn. 0 disables that axis. Idle and shutdown recap are exempt.
LLM_USER_COOLDOWN = _non_negative_float("LLM_USER_COOLDOWN", "8")
LLM_CHANNEL_COOLDOWN = _non_negative_float("LLM_CHANNEL_COOLDOWN", "2")

# Discord role snowflakes. When a member has one of these roles they pass the
# officer/admin command check even if the role is not named like a Navy rank.
# Rank-name matching (Warrant and above) stays on as a fallback either way.
# OFFICER_ROLE_IDS may also give the helm orders. ADMIN_ROLE_IDS may clear
# plot / pins / the ship's log, and does not by itself steer the ship.
OFFICER_ROLE_IDS = _id_set("OFFICER_ROLE_IDS")
ADMIN_ROLE_IDS = _id_set("ADMIN_ROLE_IDS")

# Model-proposed ship notes longer than this are dropped, not truncated into
# the status block. Ordered speed above this is dropped (a cruiser's sea speed
# sits well under it; raise the cap if a scene truly needs more).
SHIP_NOTES_MAX = _int_env("SHIP_NOTES_MAX", "240", minimum=40)
SHIP_MAX_SPEED = _int_env("SHIP_MAX_SPEED", "40", minimum=1)
