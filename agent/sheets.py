"""Google Sheets ga hisobot yozish (service account orqali)."""
import asyncio
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import db
from .config import (
    GOOGLE_APPS_SCRIPT_SECRET, GOOGLE_APPS_SCRIPT_URL, GOOGLE_CREDENTIALS_FILE, GOOGLE_SHEET_ID, TIMEZONE,
)

log = logging.getLogger("agent.sheets")

MAX_POST_ROWS = 200_000   # Sheets limiti 10 mln katak
CELL_LIMIT = 45_000       # bitta katak 50 000 belgigacha
CHUNK = 5_000
TZ = ZoneInfo(TIMEZONE)


class SheetsError(Exception):
    pass


def is_configured() -> bool:
    return bool(GOOGLE_APPS_SCRIPT_URL) or (bool(GOOGLE_SHEET_ID) and GOOGLE_CREDENTIALS_FILE.exists())


class _ScriptBook:
    """Apps Script web app orqali yozish (Google akkaunt nomidan, service account kerak emas)."""
    ROWS_PER_CALL = 2000

    def __init__(self):
        import httpx
        self.http = httpx.Client(timeout=httpx.Timeout(300.0, connect=20.0), follow_redirects=True)

    def call(self, payload: dict) -> None:
        import httpx
        payload["secret"] = GOOGLE_APPS_SCRIPT_SECRET
        try:
            r = self.http.post(GOOGLE_APPS_SCRIPT_URL, json=payload)
        except httpx.HTTPError as ex:
            raise SheetsError(f"Apps Script javob bermadi: {type(ex).__name__}")
        try:
            d = r.json()
        except ValueError:
            raise SheetsError("Apps Script noto'g'ri javob qaytardi. Deploy da «Who has access: Anyone» tanlanganini tekshiring.")
        if not d.get("ok"):
            raise SheetsError(f"Apps Script xatosi: {d.get('error')}")

    @staticmethod
    def _safe(v):
        # Sheets "=", "+", "-", "@" bilan boshlangan matnni formula deb o'qimasin
        v = _cell(v)
        return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v

    def write(self, title: str, header: list[str], data: list[list]) -> None:
        self.call({"action": "clear", "title": title, "header": header})
        rows = [[self._safe(v) for v in r] for r in data]
        for i in range(0, len(rows), self.ROWS_PER_CALL):
            self.call({"action": "append", "title": title, "rows": rows[i:i + self.ROWS_PER_CALL]})


def service_email() -> str | None:
    import json
    try:
        return json.loads(GOOGLE_CREDENTIALS_FILE.read_text())["client_email"]
    except Exception:
        return None


def _local(dt: str | None) -> str:
    if not dt:
        return ""
    return datetime.strptime(dt, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).astimezone(TZ).strftime("%Y-%m-%d %H:%M")


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, str) and len(v) > CELL_LIMIT:
        return v[:CELL_LIMIT] + "…"
    return v


def _open():
    import gspread
    if not GOOGLE_SHEET_ID:
        raise SheetsError("GOOGLE_SHEET_URL sozlanmagan.")
    if not GOOGLE_CREDENTIALS_FILE.exists():
        raise SheetsError(f"Service account fayli topilmadi: {GOOGLE_CREDENTIALS_FILE.name}")
    gc = gspread.service_account(filename=str(GOOGLE_CREDENTIALS_FILE))
    try:
        return gc.open_by_key(GOOGLE_SHEET_ID)
    except gspread.exceptions.APIError as ex:
        if "403" in str(ex) or "PERMISSION" in str(ex).upper():
            raise SheetsError(f"Jadvalga ruxsat yo'q. Jadvalni {service_email()} ga «Muharrir» sifatida ulashing.")
        raise SheetsError(f"Google Sheets xatosi: {ex}")
    except gspread.exceptions.SpreadsheetNotFound:
        raise SheetsError(f"Jadval topilmadi yoki ulashilmagan. Uni {service_email()} ga ulashing.")


def _write(sh, title: str, header: list[str], data: list[list]) -> None:
    if isinstance(sh, _ScriptBook):
        return sh.write(title, header, data)
    import gspread
    try:
        ws = sh.worksheet(title)
    except gspread.exceptions.WorksheetNotFound:
        ws = sh.add_worksheet(title=title, rows=max(len(data) + 1, 10), cols=len(header))
    ws.clear()
    ws.resize(rows=max(len(data) + 1, 2), cols=len(header))
    values = [header] + [[_cell(v) for v in r] for r in data]
    for i in range(0, len(values), CHUNK):
        ws.update(values[i:i + CHUNK], f"A{i + 1}", value_input_option="RAW")
    ws.format("1:1", {"textFormat": {"bold": True}, "backgroundColor": {"red": 0.85, "green": 0.92, "blue": 1}})
    ws.freeze(rows=1)


def _export_sync() -> dict:
    """Har safar jadvalni to'liq qayta yozadi (dublikat bo'lmasligi uchun)."""
    sh = _ScriptBook() if GOOGLE_APPS_SCRIPT_URL else _open()
    chans = db.channels()
    now = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")

    # 1) Kanallar bo'yicha umumiy hisobot
    ch_rows, month_rows = [], []
    for ch in db.channels():
        s = db.channel_stats(ch["id"])
        ch_rows.append([
            ch["title"], f"@{ch['username']}" if ch["username"] else "", "Yopiq" if ch["is_private"] else "Ochiq",
            ch["participants"], s["posts"], _local(s["first_date"]), _local(s["last_date"]), s["total_views"],
            s["avg_views"], s["total_reactions"], s["total_forwards"], s["with_media"] or 0, s["photos"] or 0,
            s["videos"] or 0, s["documents"] or 0, ", ".join(f"{c['name']} ({c['n']})" for c in s["categories"][:5]),
            _local(ch["synced_at"]),
        ])
        month_rows += [[ch["title"], m["month"], m["n"], m["views"]] for m in s["by_month"]]
    _write(sh, "Kanallar", [
        "Kanal", "Username", "Turi", "Obunachilar", "Postlar", "Birinchi post", "Oxirgi post", "Jami ko'rishlar",
        "O'rtacha ko'rish", "Reaksiyalar", "Ulashishlar", "Media", "Rasmlar", "Videolar", "Hujjatlar",
        "Asosiy mavzular (AI)", "Yangilangan",
    ], ch_rows)
    _write(sh, "Oylik statistika", ["Kanal", "Oy", "Postlar", "Ko'rishlar"], month_rows)

    # 2) Barcha postlar
    posts = db.posts(None, limit=MAX_POST_ROWS)
    _write(sh, "Postlar", [
        "Kanal", "Post ID", "Sana", "Matn", "Ko'rishlar", "Ulashishlar", "Izohlar", "Reaksiyalar",
        "Reaksiyalar (batafsil)", "Media turi", "Media fayl", "Hashtaglar", "Havolalar", "Forward manbasi",
        "AI mavzu", "AI qisqa mazmun", "Kayfiyat", "Post havolasi",
    ], [[
        p["channel_title"], p["msg_id"], _local(p["date"]), p["text"], p["views"], p["forwards"], p["replies"],
        p["reactions"], p["reactions_detail"], p["media_type"], p["media_file"], p["hashtags"], p["links"],
        p["fwd_from"], p["ai_category"], p["ai_summary"], p["ai_sentiment"], db.post_link(p),
    ] for p in posts])

    # 3) AI hisobotlar
    reps = db.reports(100)
    _write(sh, "AI hisobotlar", ["Sana", "Kanal", "Hisobot"],
           [[_local(r["created_at"]), r["channel_title"] or "Umumiy", r["content"]] for r in reps])

    db.execute("UPDATE posts SET exported=1")
    db.kv_set("last_export", now)
    return {"channels": len(chans), "posts": len(posts), "url": f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}"}


_lock = asyncio.Lock()


async def export() -> dict:
    async with _lock:
        try:
            return await asyncio.to_thread(_export_sync)
        except SheetsError:
            raise
        except Exception as ex:
            log.exception("Sheets eksport xatosi")
            raise SheetsError(f"Google Sheets xatosi: {ex}")
