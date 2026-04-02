from __future__ import annotations

import asyncio
import tempfile
import threading
from pathlib import Path
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import Conflict
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from .config import load_settings
from .exporter import export_channel_to_markdown


START_KB = InlineKeyboardMarkup.from_button(
    InlineKeyboardButton(text="Выгрузить", callback_data="export")
)

def _export_with_event_loop(**kwargs: Any) -> tuple[str, str]:
    """
    Telethon uses asyncio internally; in a worker thread there is no default loop.
    Create and set an event loop for the duration of the export.
    """
    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return export_channel_to_markdown(**kwargs)
    finally:
        try:
            loop.close()
        finally:
            asyncio.set_event_loop(None)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "Нажмите «Выгрузить», и я пришлю один .md файл со всем текстом канала.",
        reply_markup=START_KB,
    )


async def export_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query:
        await query.answer()

    settings = load_settings()

    progress = {"n": 0}
    lock = threading.Lock()

    def progress_cb(n: int) -> None:
        with lock:
            progress["n"] = n

    progress_msg = await update.effective_message.reply_text(
        f"Экспорт запущен для {settings.channel}. Прочитано: 0 сообщений…"
    )

    task = asyncio.create_task(
        asyncio.to_thread(
            _export_with_event_loop,
            tg_session=settings.tg_session,
            api_id=settings.tg_api_id,
            api_hash=settings.tg_api_hash,
            channel=settings.channel,
            progress_cb=progress_cb,
        )
    )

    last_reported = -1
    while not task.done():
        await asyncio.sleep(2)
        with lock:
            n = progress["n"]
        if n != last_reported and n > 0:
            last_reported = n
            try:
                await progress_msg.edit_text(
                    f"Экспорт запущен для {settings.channel}. Прочитано: {n} сообщений…"
                )
            except Exception:
                # Message may be uneditable (e.g., too old). Ignore.
                pass

    try:
        filename, md = await task
    except Conflict:
        await progress_msg.edit_text(
            "Ошибка: запущено несколько экземпляров бота (getUpdates conflict). "
            "Остановите лишние процессы и попробуйте снова."
        )
    except Exception as e:
        await progress_msg.edit_text(f"Ошибка экспорта: {e}")
        return

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as f:
        f.write(md)
        tmp_path = Path(f.name)

    await progress_msg.edit_text("Экспорт готов, отправляю файл…")
    await update.effective_message.reply_document(document=tmp_path.open("rb"), filename=filename)

    try:
        tmp_path.unlink(missing_ok=True)
    except Exception:
        pass


async def export_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await export_cb(update, context)


def main() -> None:
    settings = load_settings()

    app = Application.builder().token(settings.bot_token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("export", export_cmd))
    app.add_handler(CallbackQueryHandler(export_cb, pattern="^export$"))

    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

