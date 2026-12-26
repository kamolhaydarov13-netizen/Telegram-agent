"""Telegram kanallardan kontent yig'uvchi (Telethon, foydalanuvchi akkaunti orqali).

Bot API kanal tarixini o'qiy olmaydi, shuning uchun oddiy Telegram akkaunt ishlatiladi.
Ochiq kanallar @username / havola orqali, yopiq kanallar esa taklif havolasi (t.me/+...)
orqali yoki akkaunt allaqachon a'zo bo'lgan kanallar ro'yxatidan qo'shiladi.
"""
import asyncio
import logging
import re
from datetime import timezone
from pathlib import Path

from telethon import TelegramClient, errors, functions, types, utils

from . import db
from .config import (
    DOWNLOAD_MEDIA, MAX_MEDIA_MB, MEDIA_DIR, SESSION_PATH, TG_API_HASH, TG_API_ID,
)

log = logging.getLogger("agent.collector")

client = TelegramClient(str(SESSION_PATH), TG_API_ID or 1, TG_API_HASH or "x")
client.flood_sleep_threshold = 300  # FloodWait 5 daqiqagacha bo'lsa, avtomatik kutadi

STATUS: dict = {"running": False, "channel": None, "done": 0, "new": 0, "message": "", "error": None}
_sync_lock = asyncio.Lock()

INVITE_RE = re.compile(r"(?:t\.me|telegram\.me)/(?:\+|joinchat/)([\w-]+)", re.I)
PRIVATE_LINK_RE = re.compile(r"t\.me/c/(\d+)", re.I)
PUBLIC_RE = re.compile(r"(?:t\.me|telegram\.me)/(?:s/)?([a-zA-Z][\w]{3,})", re.I)
HASHTAG_RE = re.compile(r"#[\w]+", re.U)


class CollectorError(Exception):
    pass


async def ensure_connected() -> bool:
    if not TG_API_ID or not TG_API_HASH:
        return False
    if not client.is_connected():
        await client.connect()
    return await client.is_user_authorized()


async def is_ready() -> bool:
    try:
        return await ensure_connected()
    except Exception:
        return False


# ---------- kanalni aniqlash ----------
async def _entity_from_ref(ref: str):
    ref = ref.strip()
    if m := INVITE_RE.search(ref):
        h = m.group(1)
        try:
            inv = await client(functions.messages.CheckChatInviteRequest(h))
        except errors.InviteHashExpiredError:
            raise CollectorError("Taklif havolasi eskirgan yoki bekor qilingan.")
        except errors.InviteHashInvalidError:
            raise CollectorError("Taklif havolasi noto'g'ri.")
        if isinstance(inv, (types.ChatInviteAlready, types.ChatInvitePeek)):
            return inv.chat, ref
        try:
            upd = await client(functions.messages.ImportChatInviteRequest(h))
        except errors.InviteRequestSentError:
            raise CollectorError("Kanalga qo'shilish so'rovi yuborildi. Admin tasdiqlagach, qayta urinib ko'ring.")
        except errors.UserAlreadyParticipantError:
            inv = await client(functions.messages.CheckChatInviteRequest(h))
            return inv.chat, ref
        return upd.chats[0], ref
    if m := PRIVATE_LINK_RE.search(ref):
        return await client.get_entity(types.PeerChannel(int(m.group(1)))), None
    if ref.lstrip("-").isdigit():
        n = int(ref)
        s = str(n)
        if s.startswith("-100"):
            n = int(s[4:])
        try:
            return await client.get_entity(types.PeerChannel(abs(n))), None
        except ValueError:
            raise CollectorError("Bu ID dagi kanal topilmadi. Akkaunt kanalga a'zo bo'lishi kerak.")
    if m := PUBLIC_RE.search(ref):
        ref = m.group(1)
    try:
        return await client.get_entity(ref.lstrip("@")), None
    except (ValueError, errors.UsernameInvalidError, errors.UsernameNotOccupiedError):
        raise CollectorError(f"«{ref}» kanali topilmadi.")


async def add_channel(ref: str) -> dict:
    """Kanalni bazaga qo'shadi va ma'lumotini qaytaradi."""
    if not await ensure_connected():
        raise CollectorError("Telegram akkaunt ulanmagan. Avval `python login.py` ni ishga tushiring.")
    entity, invite = await _entity_from_ref(ref)
    if not isinstance(entity, types.Channel):
        raise CollectorError("Bu kanal yoki guruh emas (shaxsiy chat yoki bot).")
    about, participants = None, getattr(entity, "participants_count", None)
    try:
        full = await client(functions.channels.GetFullChannelRequest(entity))
        about = full.full_chat.about
        participants = full.full_chat.participants_count
    except errors.ChannelPrivateError:
        raise CollectorError("Kanal yopiq va akkaunt unga a'zo emas. Taklif havolasini (t.me/+...) yuboring.")
    except errors.RPCError as ex:
        log.warning("Kanal ma'lumoti olinmadi: %s", ex)
    ch = {
        "id": entity.id,
        "username": entity.username,
        "title": entity.title,
        "about": about,
        "is_private": 0 if entity.username else 1,
        "invite_link": invite,
        "participants": participants,
    }
    db.upsert_channel(ch)
    return db.channel(entity.id)


async def my_channels() -> list[dict]:
    """Akkaunt a'zo bo'lgan barcha kanal va guruhlar (yopiqlari ham)."""
    if not await ensure_connected():
        raise CollectorError("Telegram akkaunt ulanmagan.")
    tracked = {c["id"] for c in db.channels()}
    out = []
    async for d in client.iter_dialogs():
        e = d.entity
        if isinstance(e, types.Channel):
            out.append({
                "id": e.id, "title": e.title, "username": e.username,
                "is_private": not e.username, "is_group": bool(e.megagroup),
                "tracked": e.id in tracked,
            })
    return out


# ---------- xabarni parse qilish ----------
def _media_type(msg) -> str | None:
    if msg.media is None:
        return None
    if msg.photo:
        return "photo"
    if msg.gif:
        return "gif"
    if msg.video or msg.video_note:
        return "video"
    if msg.voice:
        return "voice"
    if msg.audio:
        return "audio"
    if msg.sticker:
        return "sticker"
    if msg.poll:
        return "poll"
    if msg.geo or msg.venue:
        return "location"
    if msg.contact:
        return "contact"
    if isinstance(msg.media, types.MessageMediaWebPage):
        return "webpage"
    if msg.document:
        return "document"
    return type(msg.media).__name__.replace("MessageMedia", "").lower()


def _text(msg) -> str:
    text = msg.message or ""
    if msg.poll:
        p = msg.poll.poll
        q = getattr(p.question, "text", p.question)
        opts = ", ".join(getattr(a.text, "text", a.text) for a in p.answers)
        text = (text + "\n" if text else "") + f"[So'rovnoma] {q}: {opts}"
    return text


def _links(msg) -> list[str]:
    out = []
    for ent, inner in msg.get_entities_text() if msg.entities else []:
        if isinstance(ent, types.MessageEntityTextUrl):
            out.append(ent.url)
        elif isinstance(ent, types.MessageEntityUrl):
            out.append(inner)
    return list(dict.fromkeys(out))


def _reactions(msg) -> tuple[int, str]:
    if not msg.reactions or not msg.reactions.results:
        return 0, ""
    total, parts = 0, []
    for r in msg.reactions.results:
        total += r.count
        emo = getattr(r.reaction, "emoticon", None) or "⭐"
        parts.append(f"{emo}{r.count}")
    return total, " ".join(parts)


def _fwd(msg) -> str | None:
    f = msg.fwd_from
    if not f:
        return None
    if f.from_name:
        return f.from_name
    if f.from_id:
        return str(utils.get_peer_id(f.from_id))
    return "forward"


async def _download(msg, cid: int) -> tuple[str | None, int | None]:
    size = msg.file.size if msg.file else None
    mtype = _media_type(msg)
    if not DOWNLOAD_MEDIA or mtype in (None, "webpage", "poll", "location", "contact"):
        return None, size
    if size and size > MAX_MEDIA_MB * 1024 * 1024:
        return None, size
    folder = MEDIA_DIR / str(cid)
    folder.mkdir(parents=True, exist_ok=True)
    ext = (msg.file.ext if msg.file else "") or ""
    target = folder / f"{msg.id}{ext}"
    if target.exists():
        return str(target.relative_to(MEDIA_DIR)), size
    try:
        path = await client.download_media(msg, file=str(target))
    except errors.FloodWaitError as ex:
        log.warning("Media FloodWait %ss, o'tkazib yuborildi", ex.seconds)
        return None, size
    except Exception as ex:  # fayl buzilgan, ruxsat yo'q va h.k.
        log.warning("Media %s/%s yuklanmadi: %s", cid, msg.id, ex)
        return None, size
    return (str(Path(path).relative_to(MEDIA_DIR)) if path else None), size


async def _parse(msg, cid: int, download: bool = True) -> dict:
    reactions, detail = _reactions(msg)
    media_file, media_size = (await _download(msg, cid)) if download else (None, msg.file.size if msg.file else None)
    text = _text(msg)
    return {
        "channel_id": cid,
        "msg_id": msg.id,
        "date": msg.date.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if msg.date else None,
        "text": text,
        "views": msg.views,
        "forwards": msg.forwards,
        "replies": msg.replies.replies if msg.replies else None,
        "reactions": reactions,
        "reactions_detail": detail,
        "media_type": _media_type(msg),
        "media_file": media_file,
        "media_size": media_size,
        "grouped_id": msg.grouped_id,
        "fwd_from": _fwd(msg),
        "links": "\n".join(_links(msg)),
        "hashtags": " ".join(dict.fromkeys(HASHTAG_RE.findall(text))),
    }


# ---------- yig'ish ----------
async def sync_channel(cid: int, refresh_recent: int = 100) -> int:
    """Kanalning barcha yangi postlarini yuklab oladi. Yangi postlar sonini qaytaradi."""
    ch = db.channel(cid)
    if not ch:
        raise CollectorError("Kanal bazada yo'q.")
    try:
        entity = await client.get_entity(types.PeerChannel(cid))
    except (ValueError, errors.ChannelPrivateError):
        if ch.get("invite_link"):
            await add_channel(ch["invite_link"])
            entity = await client.get_entity(types.PeerChannel(cid))
        else:
            raise CollectorError(f"«{ch['title']}» ga kirish yo'q (akkaunt a'zo emas).")

    STATUS.update(channel=ch["title"], done=0, message=f"{ch['title']}: yuklanmoqda...")
    batch, new, last_id = [], 0, ch["last_msg_id"] or 0
    async for msg in client.iter_messages(entity, min_id=last_id, reverse=True, wait_time=1):
        if not isinstance(msg, types.Message):
            continue  # xizmat xabarlari (kanal yaratildi, rasm o'zgardi...)
        batch.append(await _parse(msg, cid))
        last_id = max(last_id, msg.id)
        STATUS["done"] += 1
        if len(batch) >= 100:
            new += db.save_posts(batch)
            db.finish_sync(cid, last_id)  # uzilib qolsa, shu joydan davom etadi
            batch = []
            STATUS["message"] = f"{ch['title']}: {STATUS['done']} ta post"
    new += db.save_posts(batch)

    # Oxirgi postlarning ko'rishlar/reaksiyalar sonini yangilash
    if refresh_recent and ch["last_msg_id"]:
        upd = []
        async for msg in client.iter_messages(entity, limit=refresh_recent, max_id=ch["last_msg_id"] + 1):
            if isinstance(msg, types.Message):
                upd.append(await _parse(msg, cid, download=False))
        db.save_posts(upd)
    db.finish_sync(cid, last_id)
    STATUS["new"] += new
    return new


async def sync_all(only: int | None = None) -> dict:
    """Barcha faol kanallarni (yoki bittasini) yangilaydi. {kanal_nomi: yangi_postlar} qaytaradi."""
    if _sync_lock.locked():
        raise CollectorError("Yuklash allaqachon ketmoqda, kuting.")
    async with _sync_lock:
        if not await ensure_connected():
            raise CollectorError("Telegram akkaunt ulanmagan. `python login.py` ni ishga tushiring.")
        STATUS.update(running=True, new=0, error=None, done=0)
        result, errs = {}, []
        try:
            targets = [db.channel(only)] if only else db.channels()
            for ch in filter(None, targets):
                try:
                    result[ch["title"]] = await sync_channel(ch["id"])
                except CollectorError as ex:
                    errs.append(str(ex))
                except errors.RPCError as ex:
                    errs.append(f"{ch['title']}: {ex}")
                    log.exception("Sync xatosi")
            STATUS["message"] = f"Tayyor: {sum(result.values())} ta yangi post"
            if errs:
                STATUS["error"] = "; ".join(errs)
        finally:
            STATUS.update(running=False, channel=None)
        return {"new": result, "errors": errs}
