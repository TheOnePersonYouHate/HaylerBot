"""Per-user and per-channel cooldowns for player-triggered LLM calls.

One Discord message that addresses several crew members is a single turn.
Idle and shutdown recap do not come through here.
"""
import math
import time

import config


class LlmLimiter:
    """In-memory cooldown. `allow` returns seconds still left, or 0 when the call may proceed.

    A cooldown of 0 disables that axis. Denied calls do not refresh the window.
    """

    def __init__(self, clock=None):
        self._clock = clock or time.monotonic
        self._user = {}
        self._channel = {}

    def reset(self) -> None:
        self._user.clear()
        self._channel.clear()

    def allow(self, user_id: int, channel_id: int) -> float:
        user_cd = max(0.0, float(config.LLM_USER_COOLDOWN))
        chan_cd = max(0.0, float(config.LLM_CHANNEL_COOLDOWN))
        now = float(self._clock())
        wait = 0.0
        if user_cd > 0:
            prev = self._user.get(user_id)
            if prev is not None:
                wait = max(wait, user_cd - (now - prev))
        if chan_cd > 0:
            prev = self._channel.get(channel_id)
            if prev is not None:
                wait = max(wait, chan_cd - (now - prev))
        if wait > 0:
            return wait
        if user_cd > 0:
            self._user[user_id] = now
        if chan_cd > 0:
            self._channel[channel_id] = now
        return 0.0


def busy_line(wait: float) -> str:
    """Short in-character line. No exception text, no backend detail."""
    seconds = max(1, math.ceil(wait))
    return f"*(The watch is still working the last call. Give them about {seconds}s.)*"
