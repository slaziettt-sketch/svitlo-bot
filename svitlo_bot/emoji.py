"""Telegram Premium custom emoji — curated animated set for Светлобот.

Owner of the bot needs Telegram Premium. Set USE_PREMIUM_EMOJI=0 to fall back
to plain Unicode.
"""

from __future__ import annotations

import os

# Prefer RestrictedEmoji / NewsEmoji / live packs — richest look in-chat.
_IDS: dict[str, tuple[str, str]] = {
    # power / status
    "bolt": ("5456140674028019486", "⚡️"),
    "storm": ("5282731554135615450", "🌩"),
    "live": ("4927197721900614739", "🔴"),
    "green": ("5416081784641168838", "🟢"),
    "warn": ("5420323339723881652", "⚠️"),
    "warn_soft": ("5447644880824181073", "⚠️"),
    "siren": ("5395695537687123235", "🚨"),
    "boom": ("5469785308386041323", "💥"),
    "zzz": ("5451959871257713464", "💤"),
    "fire": ("5420315771991497307", "🔥"),
    # feedback — white check (check_bw), not green ✅
    "check": ("5825794181183836432", "✔️"),
    "cross": ("5465665476971471368", "❌"),
    "sparkles": ("5472164874886846699", "✨"),
    "star": ("5458799228719472718", "🌟"),
    "idea": ("5472146462362048818", "💡"),
    "like": ("5469770542288478598", "👍"),
    # time / calendar
    "calendar": ("5967382867632722656", "📅"),
    "calendar2": ("5431897022456145283", "📆"),
    "clock": ("5413704112220949842", "⏰"),
    "hourglass": ("5451732530048802485", "⏳"),
    "sunrise": ("5469947168523558652", "☀️"),
    "moon": ("5377377257356537351", "🌙"),
    "new_moon": ("5188497854242495901", "🌑"),
    "full_moon": ("5188608638628929611", "🌕"),
    # ui
    "gear": ("5341715473882955310", "⚙️"),
    "battery": ("5391118489824015979", "🔋"),
    "bell": ("5242628160297641831", "🔔"),
    "announce": ("5771511103141975115", "📢"),
    "home": ("5465226866321268133", "🏠"),
    "write": ("5470060791883374114", "✍️"),
    "swap": ("5416117059207572332", "➡️"),
    # aliases
    "bolt_alt": ("5431449001532594346", "⚡️"),
    "red": ("4927197721900614739", "🔴"),
    "plug": ("5456140674028019486", "⚡️"),
    "calendar_alt": ("5431897022456145283", "📆"),
}


def premium_enabled() -> bool:
    return os.getenv("USE_PREMIUM_EMOJI", "1").strip().lower() not in {"0", "false", "no", "off"}


def eid(name: str) -> str | None:
    """Custom emoji id for keyboard icons, or None when premium is off."""
    if not premium_enabled():
        return None
    value, _ = _IDS.get(name, ("", ""))
    return value or None


def fallback(name: str) -> str:
    return _IDS.get(name, ("", "•"))[1]


def e(name: str) -> str:
    custom_id, plain = _IDS.get(name, ("", "•"))
    if not custom_id or not premium_enabled():
        return plain
    return f'<tg-emoji emoji-id="{custom_id}">{plain}</tg-emoji>'
