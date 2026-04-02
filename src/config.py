from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    bot_token: str
    tg_api_id: int
    tg_api_hash: str
    tg_session: str
    channel: str


def _require(name: str) -> str:
    val = os.getenv(name)
    if not val:
        raise RuntimeError(f"Missing required env var: {name}")
    return val


def load_settings() -> Settings:
    load_dotenv(override=False)

    return Settings(
        bot_token=_require("BOT_TOKEN"),
        tg_api_id=int(_require("TG_API_ID")),
        tg_api_hash=_require("TG_API_HASH"),
        tg_session=_require("TG_SESSION"),
        channel=_require("CHANNEL"),
    )

