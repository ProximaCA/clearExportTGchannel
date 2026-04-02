from __future__ import annotations

import datetime as dt
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

from telethon.errors import FloodWaitError
from telethon.sync import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import (
    Message,
    MessageEntityBold,
    MessageEntityCode,
    MessageEntityItalic,
    MessageEntityPre,
    MessageEntityStrike,
    MessageEntityTextUrl,
    MessageEntityUnderline,
)


ProgressCb = Callable[[int], None]


@dataclass
class ExportPost:
    msg_id: int
    date: dt.datetime
    text_md: str
    permalink: str | None
    replies: list[tuple[dt.datetime, str]] = field(default_factory=list)


def _is_low_content(md_text: str) -> bool:
    """
    Filter out "garbage" posts:
    - only emojis / punctuation
    - only 1 word (even if emojis are present), e.g. "🙂‍↕️ fuck", "fuck", "🙂‍↕️"
    """
    s = (md_text or "").strip()
    if not s:
        return True

    # Remove common invisible chars (ZWSP, ZWNJ, etc.)
    s = re.sub(r"[\u200B-\u200F\uFEFF]", "", s)

    # Collapse markdown link syntax [text](url) -> text
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    # Remove simple markdown markers
    s = s.replace("**", "").replace("~~", "").replace("`", "").replace("_", "")
    # Strip HTML underline tags if present
    s = s.replace("<u>", "").replace("</u>", "")

    # Count URLs and words (latin/cyrillic/digits). Emojis won't match.
    urls = re.findall(r"https?://\\S+", s)
    words = re.findall(r"[0-9A-Za-zА-Яа-яЁё]+", s)

    # Exclude pure Telegram links
    if re.fullmatch(r"https?://t\\.me/\\S+", s):
        return True

    # Exclude music share cards (Tonify-style): 🎵 ... + 👤 ...
    if "🎵" in s and re.search(r"^\\s*👤\\s+", s, flags=re.MULTILINE):
        return True

    # Exclude very short posts like: "Dark triad", "fuck", "🙂‍↕️ fuck"
    if len(words) <= 2:
        return True

    # Exclude "link post" noise: one URL plus a tiny caption
    if len(urls) >= 1 and len(words) <= 8:
        return True

    return False


def _safe_channel_slug(channel: str) -> str:
    slug = channel.strip()
    slug = slug.removeprefix("@")
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", slug)
    return slug or "channel"


def _build_permalink(channel: str, msg_id: int) -> str | None:
    ch = channel.strip()
    if ch.startswith("@"):
        ch = ch[1:]
    if not ch:
        return None
    # For private channels without username, this won't work — keep None.
    if not re.fullmatch(r"[a-zA-Z0-9_]{4,}", ch):
        return None
    return f"https://t.me/{ch}/{msg_id}"


def _apply_entities_to_markdown(text: str, entities: list) -> str:
    if not text or not entities:
        return text

    inserts: list[tuple[int, int, str]] = []
    # tuple: (pos, priority, string); lower priority applies first at same pos
    # We'll apply from end to start, so sort by pos desc; for same pos: closers first.

    def add_wrap(start: int, end: int, open_s: str, close_s: str) -> None:
        inserts.append((start, 1, open_s))
        inserts.append((end, 0, close_s))

    for ent in entities:
        if getattr(ent, "offset", None) is None or getattr(ent, "length", None) is None:
            continue
        start = int(ent.offset)
        end = start + int(ent.length)
        if start < 0 or end > len(text) or start >= end:
            continue

        if isinstance(ent, MessageEntityBold):
            add_wrap(start, end, "**", "**")
        elif isinstance(ent, MessageEntityItalic):
            add_wrap(start, end, "_", "_")
        elif isinstance(ent, MessageEntityUnderline):
            add_wrap(start, end, "<u>", "</u>")
        elif isinstance(ent, MessageEntityStrike):
            add_wrap(start, end, "~~", "~~")
        elif isinstance(ent, MessageEntityCode):
            add_wrap(start, end, "`", "`")
        elif isinstance(ent, MessageEntityPre):
            # Keep as fenced block; ignore language for simplicity.
            inserts.append((start, 1, "```\n"))
            inserts.append((end, 0, "\n```\n"))
        elif isinstance(ent, MessageEntityTextUrl):
            url = getattr(ent, "url", None)
            if url:
                # [text](url)
                inserts.append((start, 1, "["))
                inserts.append((end, 0, f"]({url})"))

    if not inserts:
        return text

    inserts.sort(key=lambda x: (x[0], x[1]), reverse=True)
    out = text
    for pos, _prio, s in inserts:
        out = out[:pos] + s + out[pos:]
    return out


def _message_to_md(channel: str, msg: Message) -> str:
    raw = (msg.message or "").strip()
    if not raw:
        return ""
    # Telegram entities offsets are based on UTF-16 code units; applying them
    # naively may corrupt text around emojis. For a clean machine-readable export,
    # keep plain text.
    raw = re.sub(r"[\u200B-\u200F\uFEFF]", "", raw)
    return raw.strip()


def export_channel_to_markdown(
    *,
    tg_session: str,
    api_id: int,
    api_hash: str,
    channel: str,
    progress_cb: Optional[ProgressCb] = None,
) -> tuple[str, str]:
    """
    Returns (filename, markdown_content).
    """
    progress_cb = progress_cb or (lambda _n: None)

    session = StringSession(tg_session)
    with TelegramClient(session, api_id, api_hash) as client:
        entity = client.get_entity(channel)

        posts_by_id: dict[int, ExportPost] = {}
        ordered_post_ids: list[int] = []

        processed = 0
        # reverse=True yields from oldest → newest.
        it = client.iter_messages(entity, reverse=True)
        while True:
            try:
                msg = next(it)
            except StopIteration:
                break
            except FloodWaitError as e:
                time.sleep(int(getattr(e, "seconds", 1)) + 1)
                continue

            if not isinstance(msg, Message):
                continue

            processed += 1
            if processed % 200 == 0:
                progress_cb(processed)

            # Skip forwards/reposts
            if getattr(msg, "fwd_from", None) is not None:
                continue

            text_md = _message_to_md(channel, msg)
            if not text_md or _is_low_content(text_md):
                continue  # media-only or empty

            reply_to = None
            if getattr(msg, "reply_to", None) is not None:
                reply_to = getattr(msg.reply_to, "reply_to_msg_id", None)

            if reply_to and reply_to in posts_by_id:
                posts_by_id[reply_to].replies.append((msg.date, text_md))
                continue

            permalink = _build_permalink(channel, msg.id)
            post = ExportPost(
                msg_id=msg.id,
                date=msg.date,
                text_md=text_md,
                permalink=permalink,
            )
            posts_by_id[msg.id] = post
            ordered_post_ids.append(msg.id)

        progress_cb(processed)

    slug = _safe_channel_slug(channel)
    filename = f"export-{slug}.md"
    md = _render_markdown(slug=slug, channel=channel, posts=(posts_by_id[i] for i in ordered_post_ids))
    return filename, md


def _render_markdown(*, slug: str, channel: str, posts: Iterable[ExportPost]) -> str:
    lines: list[str] = []
    lines.append(f"# Export: {channel}")
    lines.append("")
    lines.append(f"_Generated at {dt.datetime.now().astimezone().isoformat(timespec='seconds')}_")
    lines.append("")

    n = 0
    for post in posts:
        n += 1
        lines.append(f"##{n}")
        lines.append("")
        lines.append(post.text_md)
        lines.append("")
        if post.replies:
            for r_date, r_text in sorted(post.replies, key=lambda x: x[0]):
                # append reply text to the end of the parent post
                lines.append(r_text)
                lines.append("")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"

