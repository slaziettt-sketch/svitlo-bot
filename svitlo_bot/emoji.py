"""Telegram Premium custom emoji helpers.

Requires the bot owner to have Telegram Premium (or a Fragment username).
Falls back to ordinary Unicode emoji when USE_PREMIUM_EMOJI=0.
"""

from __future__ import annotations

import os

# custom_emoji_id -> fallback unicode (must match the sticker's emoji field when possible)
_IDS: dict[str, tuple[str, str]] = {
    # status
    "bolt": ("5431449001532594346", "⚡️"),
    "bolt_alt": ("5219943216781995020", "⚡"),
    "live": ("4927197721900614739", "🔴"),
    "red": ("5411225014148014586", "🔴"),
    "green": ("5416081784641168838", "🟢"),
    "warn": ("5420323339723881652", "⚠️"),
    "warn_soft": ("5447644880824181073", "⚠️"),
    "siren": ("5395695537687123235", "🚨"),
    "check": ("5427009714745517609", "✅"),
    "sparkles": ("5472164874886846699", "✨"),
    "fire": ("5420315771991497307", "🔥"),
    "idea": ("5472146462362048818", "💡"),
    "bell": ("5458603043203327669", "🔔"),
    # schedule / day
    "calendar": ("5967382867632722656", "📅"),
    "calendar_alt": ("5413879192267805083", "🗓"),
    "clock": ("5413704112220949842", "⏰"),
    "hourglass": ("5451732530048802485", "⏳"),
    "sunrise": ("5469947168523558652", "☀️"),
    "moon": ("5377377257356537351", "🌙"),
    "new_moon": ("5188497854242495901", "🌑"),
    "full_moon": ("5188608638628929611", "🌕"),
    # misc UI
    "gear": ("5341715473882955310", "⚙️"),
    "battery": ("5391118489824015979", "🔋"),
    "announce": ("5771511103141975115", "📢"),
    "plug": ("5845677551892042113", "⚡️"),  # closest energetic mark for power
    "like": ("5469770542288478598", "👍"),
    "swap": ("4970142833605345805", "🔀"),
}


def premium_enabled() -> bool:
    return os.getenv("USE_PREMIUM_EMOJI", "1").strip().lower() not in {"0", "false", "no", "off"}


def e(name: str) -> str:
    """Return a premium <tg-emoji> tag or the unicode fallback."""
    eid, fallback = _IDS.get(name, ("", "•"))
    if not eid or not premium_enabled():
        return fallback
    return f'<tg-emoji emoji-id="{eid}">{fallback}</tg-emoji>'
