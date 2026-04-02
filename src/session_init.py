from __future__ import annotations

import os

from dotenv import load_dotenv
from telethon.sync import TelegramClient
from telethon.sessions import StringSession


def main() -> None:
    load_dotenv(override=False)
    api_id = os.getenv("TG_API_ID")
    api_hash = os.getenv("TG_API_HASH")

    if not api_id or not api_hash:
        raise SystemExit("Set TG_API_ID and TG_API_HASH in .env (or environment) first.")

    print("This will create a Telethon StringSession (one-time).")
    session = StringSession()

    with TelegramClient(session, int(api_id), api_hash) as client:
        client.start()  # prompts for phone/code/2FA when needed
        me = client.get_me()
        print(f"Authorized as: {me.username or me.first_name or me.id}")
        print()
        print("TG_SESSION (copy into .env):")
        print(client.session.save())


if __name__ == "__main__":
    main()

