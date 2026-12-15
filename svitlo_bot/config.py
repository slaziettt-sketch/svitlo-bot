from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def resolve_webapp_url() -> str | None:
    """Public HTTPS origin for the Mini App, or None if not configured."""
    candidates: list[str] = []
    for key in (
        "WEBAPP_URL",
        "RAILWAY_PUBLIC_DOMAIN",
        "RAILWAY_STATIC_URL",
        "RENDER_EXTERNAL_URL",
    ):
        raw = (os.getenv(key) or "").strip().rstrip("/")
        if not raw:
            continue
        candidates.append(raw if raw.startswith("http") else f"https://{raw}")
    for url in candidates:
        if url.startswith("https://") and len(url) > len("https://"):
            return url
    return None


@dataclass(frozen=True)
class Config:
    token: str | None
    default_address: str
    db_path: str
    poll_interval: int
    region_id: int
    dso_id: int
    webapp_url: str | None = None
    webapp_dev: bool = False
    port: int = 8765
    allowed_user_ids: frozenset[int] = field(default_factory=frozenset)

    @classmethod
    def from_env(cls) -> "Config":
        _load_dotenv()
        allowed = os.getenv("ALLOWED_USER_IDS", "")
        port_raw = os.getenv("PORT") or os.getenv("WEBAPP_PORT") or "8765"
        return cls(
            token=os.getenv("TELEGRAM_BOT_TOKEN") or None,
            default_address=os.getenv("DEFAULT_ADDRESS", "вул. Старосільська, 1У"),
            db_path=os.getenv("DB_PATH", "data/bot.db"),
            poll_interval=max(60, int(os.getenv("POLL_INTERVAL", "300"))),
            region_id=int(os.getenv("YASNO_REGION_ID", "25")),
            dso_id=int(os.getenv("YASNO_DSO_ID", "902")),
            webapp_url=resolve_webapp_url(),
            webapp_dev=os.getenv("WEBAPP_DEV", "").strip().lower() in {"1", "true", "yes", "on"},
            port=int(port_raw),
            allowed_user_ids=frozenset(int(x) for x in allowed.replace(" ", "").split(",") if x),
        )
