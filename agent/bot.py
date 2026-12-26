"""Telegram bot: kanal qo'shish, yangilash, postlarni ko'rish, AI hisobot va savol-javob."""
import asyncio
import html
import logging
import re

from telethon import Button, TelegramClient, events

from . import ai, collector, db, pipeline, sheets
from .config import ADMIN_IDS, BOT_SESSION_PATH, BOT_TOKEN, MEDIA_DIR, TG_API_HASH, TG_API_ID

log = logging.getLogger("agent.bot")

bot = TelegramClient(str(BOT_SESSION_PATH), TG_API_ID or 1, TG_API_HASH or "x")
LINK_RE = re.compile(r"^(@[\w]{4,}|https?://t\.me/\S+|t\.me/\S+|-100\d+)$", re.I)

MENU = [
    [Button.text("📋 Kanallar", resize=True), Button.text("➕ Kanal qo'shish")],
    [Button.text("🔄 Hammasini yangilash"), Button.text("📊 Google Sheets")],
    [Button.text("🧾 Umumiy hisobot"), Button.text("📂 Akkauntdagi kanallar")],
    [Button.text("📈 Statistika"), Button.text("❓ Yordam")],
]

HELP = """🤖 <b>Telegram kanal agenti</b>

Kanallardagi barcha kontentni (matn, rasm, video, hujjat, ko'rishlar, reaksiyalar) yuklab oladi, AI bilan tahlil qiladi va Google Sheets ga hisobot qilib yozadi.

<b>Kanal qo'shish:</b> shunchaki havolani yuboring
• ochiq kanal: <code>@kanal</code> yoki <code>https://t.me/kanal</code>
• yopiq kanal: taklif havolasi <code>https://t.me/+AbCdEf...</code>
• yoki «📂 Akkauntdagi kanallar» dan tanlang

<b>Buyruqlar:</b>
/channels — kanallar ro'yxati
/sync [kanal] — yangi postlarni yuklash
/latest kanal [son] — oxirgi postlar
/search so'z — postlardan qidirish
/report [kanal] — AI tahliliy hisobot
/export — Google Sheets ga yozish
/stats — statistika

Boshqa har qanday savolni yozsangiz, AI yig'ilgan postlar asosida javob beradi."""


def admins() -> set[int]:
    return ADMIN_IDS | set(db.kv_get("admins", []))


def _allowed(uid: int) -> bool:
    return uid in admins()


async def _guard(event) -> bool:
    uid = event.sender_id
    if _allowed(uid):
        return True
    if not admins():  # birinchi foydalanuvchi admin bo'ladi
        db.kv_set("admins", [uid])
        await event.respond("👑 Siz bot administratori etib belgilandingiz.")
        return True
    await event.respond(f"⛔ Ruxsat yo'q. Sizning ID: <code>{uid}</code>\nAdmin uni TELEGRAM_ADMIN_IDS ga qo'shishi kerak.", parse_mode="html")
    return False


def esc(s) -> str:
    return html.escape(str(s or ""))


def chunks(text: str, n: int = 4000):
    while text:
        if len(text) <= n:
            yield text
            return
        cut = text.rfind("\n", 0, n)
        cut = cut if cut > n // 2 else n
        yield text[:cut]
        text = text[cut:].lstrip("\n")


def md_to_html(text: str) -> str:
    t = esc(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?m)^#{1,6}\s*(.+)$", r"<b>\1</b>", t)
    return re.sub(r"(?m)^\s*[\*\-]\s+", "• ", t)


async def send_long(chat, text: str, as_md: bool = True):
    body = md_to_html(text) if as_md else text
    for part in chunks(body):
        await bot.send_message(chat, part, parse_mode="html", link_preview=False)


async def notify_run(out: dict) -> None:
    if not bot.is_connected():
        return
    for uid in admins():
        try:
            await bot.send_message(uid, pipeline.summary_text(out), parse_mode="html", link_preview=False)
        except Exception as ex:
            log.warning("Adminga xabar yuborilmadi %s: %s", uid, ex)


def _ch_line(c: dict) -> str:
    kind = "🔒" if c["is_private"] else "🌐"
    name = f"@{c['username']}" if c["username"] else "yopiq"
    return f"{kind} <b>{esc(c['title'])}</b> ({name}) — {c['total_posts']} post, oxirgi: {esc(c['synced_at'] or 'yuklanmagan')}"


def _ch_buttons(cid: int):
    return [
        [Button.inline("🔄 Yangilash", f"sync:{cid}"), Button.inline("🧾 AI hisobot", f"rep:{cid}")],
        [Button.inline("📰 Oxirgi 5 post", f"last:{cid}"), Button.inline("🗑 O'chirish", f"del:{cid}")],
    ]


async def send_post(chat, p: dict):
    link = db.post_link(p)
    meta = f"👁 {p['views'] or 0}  🔁 {p['forwards'] or 0}  ❤️ {p['reactions'] or 0}"
    head = f"<b>{esc(p['channel_title'])}</b> · {esc(p['date'])} UTC\n"
    tail = f"\n\n{meta}"
    if p.get("ai_category"):
        tail += f"\n🏷 {esc(p['ai_category'])}"
    tail += f'\n<a href="{link}">Postni ochish</a>'
    text = p["text"] or ""
    f = MEDIA_DIR / p["media_file"] if p.get("media_file") else None
    if f and f.exists():
        cap = head + esc(text[:800]) + ("…" if len(text) > 800 else "") + tail
        try:
            await bot.send_file(chat, str(f), caption=cap, parse_mode="html")
            return
        except Exception as ex:
            log.warning("Media yuborilmadi: %s", ex)
    body = head + esc(text[:3500]) + (f"\n[{p['media_type']}]" if p["media_type"] else "") + tail
    await bot.send_message(chat, body, parse_mode="html", link_preview=False)


# ---------- amallar ----------
async def do_add(event, ref: str):
    msg = await event.respond("⏳ Kanal tekshirilmoqda...")
    try:
        ch = await collector.add_channel(ref)
    except collector.CollectorError as ex:
        await msg.edit(f"❌ {ex}")
        return
    await msg.edit(
        f"✅ Qo'shildi: <b>{esc(ch['title'])}</b>\nObunachilar: {ch['participants'] or '-'}\n\n"
        "Barcha postlar yuklanmoqda, tugagach xabar beraman.", parse_mode="html",
    )
    asyncio.create_task(do_sync(event.chat_id, ch["id"]))


async def do_sync(chat, cid: int | None = None):
    try:
        await pipeline.run(cid, notify=False)
        out = db.kv_get("last_run")
        await bot.send_message(chat, pipeline.summary_text(out), parse_mode="html", link_preview=False)
    except collector.CollectorError as ex:
        await bot.send_message(chat, f"⚠️ {ex}")
    except Exception as ex:
        log.exception("Sync xatosi")
        await bot.send_message(chat, f"❌ Xato: {esc(ex)}", parse_mode="html")


async def do_report(chat, cid: int | None):
    m = await bot.send_message(chat, "🧠 AI hisobot tayyorlamoqda...")
    try:
        text = await (ai.channel_report(cid) if cid else ai.overall_report())
    except ai.AIError as ex:
        await m.edit(f"❌ {ex}")
        return
    await m.delete()
    await send_long(chat, text)
    if sheets.is_configured():
        try:
            await sheets.export()
        except sheets.SheetsError as ex:
            log.warning("Hisobot Sheets ga yozilmadi: %s", ex)


def _resolve(arg: str) -> dict | None:
    return db.find_channel(arg) if arg else None


# ---------- handlerlar ----------
def register():
    @bot.on(events.NewMessage(pattern=r"^/start"))
    async def start(event):
        if not await _guard(event):
            return
        ready = await collector.is_ready()
        warn = "" if ready else "\n\n⚠️ Telegram akkaunt hali ulanmagan: web panelda (Panel → «Telegram akkauntga kirish») telefon raqam va kod bilan kiring."
        await event.respond(HELP + warn, buttons=MENU, parse_mode="html")

    @bot.on(events.NewMessage())
    async def router(event):
        if not event.is_private or not event.raw_text:
            return
        text = event.raw_text.strip()
        if text.startswith("/start"):
            return
        if not await _guard(event):
            return
        cmd, _, arg = text.partition(" ")
        cmd, arg = cmd.lower().split("@")[0], arg.strip()
        if not text.startswith("/"):
            arg = ""  # menyu tugmalari matni argument emas

        if cmd in ("/help", "❓"):
            return await event.respond(HELP, buttons=MENU, parse_mode="html")
        if text == "❓ Yordam":
            return await event.respond(HELP, buttons=MENU, parse_mode="html")
        if cmd == "/add" or text == "➕ Kanal qo'shish":
            if not arg:
                return await event.respond("Kanal havolasini yuboring: @kanal, https://t.me/kanal yoki yopiq kanal uchun https://t.me/+...")
            return await do_add(event, arg)
        if LINK_RE.match(text):
            return await do_add(event, text)
        if cmd == "/channels" or text == "📋 Kanallar":
            chans = db.channels()
            if not chans:
                return await event.respond("Hali kanal yo'q. Havola yuboring yoki «📂 Akkauntdagi kanallar» dan tanlang.")
            for c in chans:
                await event.respond(_ch_line(c), buttons=_ch_buttons(c["id"]), parse_mode="html")
            return
        if cmd == "/mine" or text == "📂 Akkauntdagi kanallar":
            try:
                mine = await collector.my_channels()
            except collector.CollectorError as ex:
                return await event.respond(f"❌ {ex}")
            todo = [c for c in mine if not c["tracked"]][:60]
            if not todo:
                return await event.respond("Akkauntdagi barcha kanallar allaqachon qo'shilgan.")
            btns = [[Button.inline(("🔒 " if c["is_private"] else "🌐 ") + c["title"][:40], f"add:{c['id']}")] for c in todo]
            for i in range(0, len(btns), 20):
                await event.respond("Qo'shish uchun kanalni tanlang:", buttons=btns[i:i + 20])
            return
        if cmd == "/sync" or text == "🔄 Hammasini yangilash":
            ch = _resolve(arg)
            if arg and not ch:
                return await event.respond("Kanal topilmadi.")
            if collector.STATUS["running"]:
                return await event.respond(f"⏳ Yuklash ketmoqda: {collector.STATUS['message']}")
            await event.respond("🔄 Yuklash boshlandi, tugagach xabar beraman.")
            asyncio.create_task(do_sync(event.chat_id, ch["id"] if ch else None))
            return
        if cmd == "/latest":
            parts = arg.rsplit(" ", 1)
            n = 5
            if len(parts) == 2 and parts[1].isdigit():
                arg, n = parts[0], min(int(parts[1]), 30)
            ch = _resolve(arg)
            if not ch:
                return await event.respond("Foydalanish: /latest @kanal 10")
            for p in reversed(db.posts(ch["id"], limit=n)):
                await send_post(event.chat_id, p)
            return
        if cmd == "/search":
            if not arg:
                return await event.respond("Foydalanish: /search so'z")
            found = db.posts(q=arg, limit=10)
            total = db.count_posts(q=arg)
            await event.respond(f"🔎 «{arg}» bo'yicha {total} ta post topildi" + (", oxirgi 10 tasi:" if total > 10 else ":"))
            for p in found:
                await send_post(event.chat_id, p)
            return
        if cmd == "/report" or text == "🧾 Umumiy hisobot":
            ch = _resolve(arg)
            if arg and not ch:
                return await event.respond("Kanal topilmadi.")
            return asyncio.create_task(do_report(event.chat_id, ch["id"] if ch else None))
        if cmd == "/export" or text == "📊 Google Sheets":
            if not sheets.is_configured():
                return await event.respond("⚠️ Google Sheets sozlanmagan (GOOGLE_SHEET_URL va credentials.json).")
            m = await event.respond("📊 Google Sheets ga yozilmoqda...")
            try:
                r = await sheets.export()
                return await m.edit(f'✅ Yozildi: {r["posts"]} ta post, {r["channels"]} ta kanal.\n<a href="{r["url"]}">Jadvalni ochish</a>', parse_mode="html")
            except sheets.SheetsError as ex:
                return await m.edit(f"❌ {ex}")
        if cmd == "/stats" or text == "📈 Statistika":
            s = db.global_stats()
            st = collector.STATUS
            return await event.respond(
                f"📈 <b>Statistika</b>\nKanallar: {s['channels']}\nPostlar: {s['posts']}\nYuklangan media: {s['media_files']}\n"
                f"AI tahlil qilingan: {s['ai_done']}\nAI hisobotlar: {s['reports']}\n"
                f"Oxirgi eksport: {db.kv_get('last_export', '-')}\n"
                + (f"\n⏳ Hozir: {esc(st['message'])}" if st["running"] else ""),
                parse_mode="html",
            )
        if text.startswith("/"):
            return await event.respond("Noma'lum buyruq. /help")

        # Erkin savol -> AI
        if not ai.is_enabled():
            return await event.respond("AI sozlanmagan (GEMINI_API_KEY).")
        async with bot.action(event.chat_id, "typing"):
            try:
                answer = await ai.ask(text)
            except ai.AIError as ex:
                return await event.respond(f"❌ {ex}")
        await send_long(event.chat_id, answer)

    @bot.on(events.CallbackQuery())
    async def callbacks(event):
        if not _allowed(event.sender_id):
            return await event.answer("Ruxsat yo'q", alert=True)
        action, _, val = event.data.decode().partition(":")
        cid = int(val)
        if action == "add":
            await event.answer("Qo'shilmoqda...")
            try:
                ch = await collector.add_channel(str(cid))
            except collector.CollectorError as ex:
                return await event.respond(f"❌ {ex}")
            await event.respond(f"✅ {esc(ch['title'])} qo'shildi, yuklanmoqda...", parse_mode="html")
            asyncio.create_task(do_sync(event.chat_id, cid))
        elif action == "sync":
            if collector.STATUS["running"]:
                return await event.answer("Yuklash allaqachon ketmoqda", alert=True)
            await event.answer("Yangilanmoqda...")
            asyncio.create_task(do_sync(event.chat_id, cid))
        elif action == "rep":
            await event.answer("Hisobot tayyorlanmoqda...")
            asyncio.create_task(do_report(event.chat_id, cid))
        elif action == "last":
            await event.answer()
            for p in reversed(db.posts(cid, limit=5)):
                await send_post(event.chat_id, p)
        elif action == "del":
            await event.edit(buttons=[[Button.inline("✅ Ha, o'chirish", f"delok:{cid}"), Button.inline("Bekor", f"no:{cid}")]])
        elif action == "delok":
            db.delete_channel(cid)
            await event.edit("🗑 Kanal va uning postlari o'chirildi.")
        elif action == "no":
            await event.edit(buttons=_ch_buttons(cid))


async def start() -> bool:
    if not BOT_TOKEN or not TG_API_ID:
        log.warning("Bot ishga tushmadi: TELEGRAM_BOT_TOKEN yoki TG_API_ID yo'q")
        return False
    register()
    await bot.start(bot_token=BOT_TOKEN)
    me = await bot.get_me()
    log.info("Bot ishga tushdi: @%s", me.username)
    return True
