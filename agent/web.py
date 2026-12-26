"""Web panel (FastAPI): kanallar, postlar, qidiruv, AI hisobotlar, Google Sheets eksport."""
import asyncio
import hashlib
import hmac
import logging
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import ai, collector, db, pipeline, sheets
from .config import BASE_DIR, BOT_TOKEN, MEDIA_DIR, SECRET_KEY, WEB_PASSWORD, WEB_USERNAME

log = logging.getLogger("agent.web")
STATIC = BASE_DIR / "static"
COOKIE = "tg_agent"

app = FastAPI(title="Telegram kanal agenti")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


# ---------- autentifikatsiya ----------
def _sign(user: str, exp: int) -> str:
    sig = hmac.new(SECRET_KEY.encode(), f"{user}|{exp}".encode(), hashlib.sha256).hexdigest()
    return f"{user}|{exp}|{sig}"


def _valid(token: str | None) -> bool:
    try:
        user, exp, sig = (token or "").split("|")
        return hmac.compare_digest(_sign(user, int(exp)), token) and int(exp) > time.time()
    except ValueError:
        return False


@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    if path in ("/login", "/api/login") or path.startswith("/static"):
        return await call_next(request)
    if not _valid(request.cookies.get(COOKIE)):
        if path.startswith("/api") or path.startswith("/media"):
            return JSONResponse({"detail": "Avtorizatsiya kerak"}, status_code=401)
        return RedirectResponse("/login")
    return await call_next(request)


class Login(BaseModel):
    username: str
    password: str


@app.post("/api/login")
async def login(body: Login):
    ok = hmac.compare_digest(body.username, WEB_USERNAME) and hmac.compare_digest(body.password, WEB_PASSWORD)
    if not ok:
        await asyncio.sleep(1)
        raise HTTPException(401, "Login yoki parol noto'g'ri")
    resp = JSONResponse({"ok": True})
    exp = int(time.time()) + 7 * 86400
    resp.set_cookie(COOKIE, _sign(body.username, exp), httponly=True, samesite="lax", max_age=7 * 86400)
    return resp


@app.post("/api/logout")
async def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


@app.get("/login", response_class=HTMLResponse)
async def login_page():
    return (STATIC / "login.html").read_text()


@app.get("/", response_class=HTMLResponse)
async def index():
    return (STATIC / "index.html").read_text()


# ---------- holat ----------
@app.get("/api/status")
async def status():
    from . import bot
    return {
        "telegram": await collector.is_ready(),
        "bot": bot.bot.is_connected() if BOT_TOKEN else False,
        "ai": ai.is_enabled(),
        "sheets": sheets.is_configured(),
        "sheet_url": f"https://docs.google.com/spreadsheets/d/{sheets.GOOGLE_SHEET_ID}" if sheets.GOOGLE_SHEET_ID else None,
        "service_email": sheets.service_email(),
        "progress": collector.STATUS,
        "stats": db.global_stats(),
        "last_export": db.kv_get("last_export"),
        "last_run": db.kv_get("last_run"),
    }


# ---------- kanallar ----------
class AddChannel(BaseModel):
    ref: str


@app.get("/api/channels")
async def list_channels():
    return db.channels()


@app.post("/api/channels")
async def add_channel(body: AddChannel):
    try:
        ch = await collector.add_channel(body.ref)
    except collector.CollectorError as ex:
        raise HTTPException(400, str(ex))
    _start_sync(ch["id"])
    return ch


@app.delete("/api/channels/{cid}")
async def del_channel(cid: int):
    db.delete_channel(cid)
    return {"ok": True}


@app.get("/api/channels/{cid}/stats")
async def ch_stats(cid: int):
    ch = db.channel(cid)
    if not ch:
        raise HTTPException(404, "Kanal topilmadi")
    return {"channel": ch, "stats": db.channel_stats(cid)}


@app.get("/api/mine")
async def mine():
    try:
        return await collector.my_channels()
    except collector.CollectorError as ex:
        raise HTTPException(400, str(ex))


# ---------- yuklash ----------
_tasks: set = set()


def _start_sync(cid: int | None):
    async def job():
        try:
            await pipeline.run(cid)
        except collector.CollectorError as ex:
            collector.STATUS["error"] = str(ex)
        except Exception as ex:
            log.exception("Sync xatosi")
            collector.STATUS["error"] = str(ex)
    t = asyncio.create_task(job())
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


class SyncReq(BaseModel):
    channel_id: int | None = None


@app.post("/api/sync")
async def sync(body: SyncReq):
    if collector.STATUS["running"]:
        raise HTTPException(409, "Yuklash allaqachon ketmoqda")
    _start_sync(body.channel_id)
    return {"ok": True}


# ---------- postlar ----------
@app.get("/api/posts")
async def list_posts(channel_id: int | None = None, q: str = "", order: str = "date", limit: int = 50, offset: int = 0):
    limit = max(1, min(limit, 200))
    items = db.posts(channel_id, q.strip(), limit, offset, order)
    for p in items:
        p["link"] = db.post_link(p)
    return {"total": db.count_posts(channel_id, q.strip()), "items": items}


@app.get("/media/{path:path}")
async def media(path: str):
    f = (MEDIA_DIR / path).resolve()
    if not f.is_relative_to(MEDIA_DIR.resolve()) or not f.is_file():
        raise HTTPException(404)
    return FileResponse(f)


# ---------- AI ----------
class ReportReq(BaseModel):
    channel_id: int | None = None


@app.post("/api/report")
async def report(body: ReportReq):
    try:
        text = await (ai.channel_report(body.channel_id) if body.channel_id else ai.overall_report())
    except ai.AIError as ex:
        raise HTTPException(400, str(ex))
    if sheets.is_configured():
        try:
            await sheets.export()
        except sheets.SheetsError as ex:
            log.warning("Sheets: %s", ex)
    return {"content": text}


@app.get("/api/reports")
async def reports():
    return db.reports()


@app.post("/api/classify")
async def classify():
    try:
        return {"done": await ai.classify_pending(1000)}
    except ai.AIError as ex:
        raise HTTPException(400, str(ex))


class AskReq(BaseModel):
    question: str
    channel_id: int | None = None


@app.post("/api/ask")
async def ask(body: AskReq):
    try:
        return {"answer": await ai.ask(body.question, body.channel_id)}
    except ai.AIError as ex:
        raise HTTPException(400, str(ex))


# ---------- Google Sheets ----------
@app.post("/api/export")
async def export():
    try:
        return await sheets.export()
    except sheets.SheetsError as ex:
        raise HTTPException(400, str(ex))


# ---------- Telegram akkauntga kirish (web orqali) ----------
_login: dict = {}


class SendCode(BaseModel):
    phone: str


class SignIn(BaseModel):
    code: str = ""
    password: str = ""


@app.post("/api/tg/send-code")
async def tg_send_code(body: SendCode):
    from telethon import errors
    c = collector.client
    if not c.is_connected():
        await c.connect()
    phone = body.phone.strip().replace(" ", "")
    try:
        r = await c.send_code_request(phone)
    except errors.PhoneNumberInvalidError:
        raise HTTPException(400, "Telefon raqam noto'g'ri. Masalan: +998901234567")
    except errors.FloodWaitError as ex:
        raise HTTPException(429, f"Juda ko'p urinish. {ex.seconds} soniyadan keyin qayta urining.")
    _login.update(phone=phone, hash=r.phone_code_hash)
    return {"ok": True}


@app.post("/api/tg/sign-in")
async def tg_sign_in(body: SignIn):
    from telethon import errors
    c = collector.client
    try:
        if body.password:
            await c.sign_in(password=body.password)
        else:
            if not _login:
                raise HTTPException(400, "Avval kod so'rang.")
            await c.sign_in(_login["phone"], body.code.strip(), phone_code_hash=_login["hash"])
    except errors.SessionPasswordNeededError:
        return {"ok": False, "need_password": True}
    except errors.PhoneCodeInvalidError:
        raise HTTPException(400, "Kod noto'g'ri.")
    except errors.PhoneCodeExpiredError:
        raise HTTPException(400, "Kod eskirgan, qaytadan so'rang.")
    except errors.PasswordHashInvalidError:
        raise HTTPException(400, "2FA parol noto'g'ri.")
    _login.clear()
    me = await c.get_me()
    return {"ok": True, "name": f"{me.first_name or ''} (@{me.username or '-'})"}
