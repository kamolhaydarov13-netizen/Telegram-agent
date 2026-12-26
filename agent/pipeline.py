"""To'liq ish oqimi: yuklash -> AI tahlil -> Google Sheets -> botga xabar."""
import asyncio
import logging

from . import ai, collector, db, sheets
from .config import AUTO_AI, AUTO_EXPORT, SYNC_INTERVAL_MIN

log = logging.getLogger("agent.pipeline")


async def run(only: int | None = None, notify: bool = True) -> dict:
    res = await collector.sync_all(only)
    out = {"new": res["new"], "errors": list(res["errors"]), "ai": 0, "export": None}
    if AUTO_AI and ai.is_enabled():
        collector.STATUS["message"] = "AI tahlil qilmoqda..."
        try:
            out["ai"] = await ai.classify_pending()
        except Exception as ex:
            out["errors"].append(f"AI: {ex}")
    if AUTO_EXPORT and sheets.is_configured():
        collector.STATUS["message"] = "Google Sheets ga yozilmoqda..."
        try:
            out["export"] = await sheets.export()
        except sheets.SheetsError as ex:
            out["errors"].append(str(ex))
    collector.STATUS["message"] = f"Tayyor: {sum(out['new'].values())} ta yangi post"
    db.kv_set("last_run", out)
    if notify:
        from . import bot
        await bot.notify_run(out)
    return out


def summary_text(out: dict) -> str:
    lines = ["✅ <b>Yangilash tugadi</b>"]
    total = sum(out["new"].values())
    for name, n in out["new"].items():
        if n:
            lines.append(f"• {name}: +{n}")
    lines.append(f"Jami yangi postlar: <b>{total}</b>")
    if out.get("ai"):
        lines.append(f"🤖 AI tahlil: {out['ai']} ta post")
    if out.get("export"):
        lines.append(f"📊 <a href=\"{out['export']['url']}\">Google Sheets</a> yangilandi ({out['export']['posts']} ta post)")
    for e in out.get("errors", []):
        lines.append(f"⚠️ {e}")
    return "\n".join(lines)


async def scheduler() -> None:
    if SYNC_INTERVAL_MIN <= 0:
        return
    await asyncio.sleep(30)
    while True:
        try:
            if db.channels() and await collector.is_ready():
                out = await run(notify=False)
                if sum(out["new"].values()) or out["errors"]:
                    from . import bot
                    await bot.notify_run(out)
        except collector.CollectorError as ex:
            log.info("Rejali yangilash o'tkazildi: %s", ex)
        except Exception:
            log.exception("Rejali yangilash xatosi")
        await asyncio.sleep(SYNC_INTERVAL_MIN * 60)
