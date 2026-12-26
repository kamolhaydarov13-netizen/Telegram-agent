"""Gemini AI: postlarni tasniflash, kanal hisobotini yozish, savollarga javob berish."""
import asyncio
import json
import logging

import httpx

from . import db
from .config import GEMINI_API_KEY, GEMINI_MODEL

log = logging.getLogger("agent.ai")

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
FALLBACK_MODELS = ["gemini-flash-lite-latest", "gemini-flash-latest"]
_TIMEOUT = httpx.Timeout(60.0, connect=15.0)
BATCH = 25          # bitta so'rovda nechta post tasniflanadi
POST_CHARS = 1500   # tasniflashda bitta post matnidan olinadigan belgi


class AIError(Exception):
    pass


def is_enabled() -> bool:
    return bool(GEMINI_API_KEY)


async def generate(system: str, prompt: str, json_schema: dict | None = None, temperature: float = 0.3) -> str:
    if not GEMINI_API_KEY:
        raise AIError("GEMINI_API_KEY sozlanmagan.")
    body: dict = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 8192},
    }
    if json_schema:
        body["generationConfig"].update(responseMimeType="application/json", responseSchema=json_schema)
    r = None
    for model in [GEMINI_MODEL] + [m for m in FALLBACK_MODELS if m != GEMINI_MODEL]:
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=_TIMEOUT) as http:
                    r = await http.post(API_URL.format(model=model), headers={"x-goog-api-key": GEMINI_API_KEY}, json=body)
            except httpx.HTTPError as ex:
                log.warning("Gemini %s javob bermadi: %s", model, type(ex).__name__)
                r = None
                break  # timeout -> darhol keyingi modelga o'tamiz
            if r.status_code in (429, 500, 503, 504):
                await asyncio.sleep(3 * (attempt + 1))
                continue
            break
        if r is not None and r.status_code == 200:
            break
    if r is None:
        raise AIError("Gemini API javob bermadi.")
    data = r.json() if r.content else {}
    if r.status_code != 200:
        msg = data.get("error", {}).get("message", r.text[:200])
        if r.status_code in (400, 401, 403) and "key" in msg.lower():
            raise AIError("Gemini API kaliti noto'g'ri yoki ruxsat yo'q.")
        raise AIError(f"Gemini xatosi {r.status_code}: {msg}")
    cands = data.get("candidates") or []
    if not cands:
        raise AIError("Gemini javob qaytarmadi (kontent bloklangan bo'lishi mumkin).")
    parts = cands[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()


# ---------- postlarni tasniflash ----------
CLASSIFY_SYSTEM = """Siz Telegram kanal postlarini tahlil qiluvchi analitiksiz.
Har bir post uchun:
- category: 1-3 so'zli mavzu (o'zbek tilida), masalan: Yangiliklar, Reklama, Ta'lim, Texnologiya, Siyosat, Sport, Iqtisod, Vakansiya, E'lon, Ko'ngilochar, Boshqa
- summary: postning 1 jumlali qisqa mazmuni (o'zbek tilida, 200 belgidan oshmasin)
- sentiment: ijobiy | neytral | salbiy
Faqat berilgan postlar uchun, xuddi shu id bilan javob bering."""

CLASSIFY_SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "id": {"type": "STRING"},
            "category": {"type": "STRING"},
            "summary": {"type": "STRING"},
            "sentiment": {"type": "STRING", "enum": ["ijobiy", "neytral", "salbiy"]},
        },
        "required": ["id", "category", "summary", "sentiment"],
    },
}


async def classify_pending(limit: int = 500) -> int:
    """AI tahlil qilinmagan postlarni tasniflaydi. Nechta post tahlil qilinganini qaytaradi."""
    if not is_enabled():
        return 0
    pending = db.posts_without_ai(limit)
    done = 0
    for i in range(0, len(pending), BATCH):
        chunk = pending[i:i + BATCH]
        payload = [
            {"id": f"{p['channel_id']}:{p['msg_id']}", "text": (p["text"] or "")[:POST_CHARS], "media": p["media_type"]}
            for p in chunk
        ]
        try:
            out = json.loads(await generate(CLASSIFY_SYSTEM, json.dumps(payload, ensure_ascii=False), CLASSIFY_SCHEMA, 0.1))
        except (AIError, json.JSONDecodeError) as ex:
            log.warning("Tasniflash xatosi: %s", ex)
            break
        items = []
        for o in out:
            try:
                cid, mid = map(int, str(o["id"]).split(":"))
            except (ValueError, KeyError):
                continue
            items.append({
                "channel_id": cid, "msg_id": mid, "category": o.get("category", "")[:60],
                "summary": o.get("summary", "")[:400], "sentiment": o.get("sentiment", "neytral"),
            })
        db.set_ai(items)
        done += len(items)
    return done


# ---------- hisobot ----------
REPORT_SYSTEM = """Siz media-analitiksiz. Telegram kanal bo'yicha professional tahliliy hisobot yozasiz.
Hisobot o'zbek tilida, aniq raqamlar bilan, quyidagi bo'limlardan iborat bo'lsin:
1. Umumiy ma'lumot (kanal, auditoriya, davr, postlar soni)
2. Faollik va dinamika (oylar bo'yicha, o'rtacha ko'rishlar)
3. Asosiy mavzular va kontent turlari
4. Eng ommabop postlar va nima uchun ular muvaffaqiyatli
5. Auditoriya reaksiyasi (reaksiyalar, ulashishlar, kayfiyat)
6. Xulosa va tavsiyalar
Javob Telegramda ham o'qiladi: sarlavhalar uchun emoji va qalin matn (**...**) ishlating, jadval ishlatmang. 3500 belgidan oshmasin."""


def _brief(p: dict, n: int = 300) -> dict:
    return {
        "sana": p["date"], "matn": (p["text"] or "")[:n], "ko'rishlar": p["views"],
        "reaksiya": p["reactions"], "ulashish": p["forwards"], "media": p["media_type"],
        "mavzu": p["ai_category"],
    }


async def channel_report(cid: int) -> str:
    ch = db.channel(cid)
    if not ch:
        raise AIError("Kanal topilmadi.")
    stats = db.channel_stats(cid)
    if not stats["posts"]:
        raise AIError("Kanalda hali yuklangan post yo'q. Avval yangilang.")
    top = [_brief(p) for p in db.posts(cid, limit=10, order="views")]
    recent = [_brief(p, 200) for p in db.posts(cid, limit=30)]
    prompt = (
        f"KANAL: {ch['title']} (@{ch['username'] or 'yopiq kanal'})\n"
        f"Tavsif: {ch['about'] or '-'}\nObunachilar: {ch['participants']}\n\n"
        f"STATISTIKA:\n{json.dumps(stats, ensure_ascii=False)}\n\n"
        f"ENG KO'P KO'RILGAN 10 POST:\n{json.dumps(top, ensure_ascii=False)}\n\n"
        f"OXIRGI 30 POST:\n{json.dumps(recent, ensure_ascii=False)}"
    )
    text = await generate(REPORT_SYSTEM, prompt, temperature=0.4)
    db.save_report(cid, text)
    return text


async def overall_report() -> str:
    chans = db.channels()
    if not chans:
        raise AIError("Kanallar yo'q.")
    data = []
    for ch in chans:
        s = db.channel_stats(ch["id"])
        data.append({
            "kanal": ch["title"], "username": ch["username"], "obunachilar": ch["participants"],
            "postlar": s["posts"], "o'rtacha_ko'rish": s["avg_views"], "reaksiyalar": s["total_reactions"],
            "oxirgi_post": s["last_date"], "mavzular": s["categories"][:5],
        })
    system = REPORT_SYSTEM.replace("Telegram kanal bo'yicha", "bir nechta Telegram kanal bo'yicha qiyosiy")
    text = await generate(system, "KANALLAR:\n" + json.dumps(data, ensure_ascii=False), temperature=0.4)
    db.save_report(None, text)
    return text


# ---------- savol-javob ----------
ASK_SYSTEM = """Siz Telegram kanallardan yig'ilgan kontent bo'yicha yordamchisiz.
Faqat berilgan postlar va statistikaga tayanib javob bering. Ma'lumot yetarli bo'lmasa, shuni ayting.
Foydalanuvchi qaysi tilda yozsa, o'sha tilda javob bering. Qisqa va aniq yozing, kerak bo'lsa post sanasini keltiring."""


async def ask(question: str, cid: int | None = None) -> str:
    words = [w for w in question.replace("?", " ").split() if len(w) > 3][:6]
    found: dict = {}
    for w in words:
        for p in db.posts(cid, q=w, limit=8):
            found[(p["channel_id"], p["msg_id"])] = p
    recent = db.posts(cid, limit=20)
    ctx = {
        "kanallar": [{"nom": c["title"], "username": c["username"], "postlar": c["total_posts"]} for c in db.channels()],
        "mos_postlar": [dict(_brief(p, 500), kanal=p["channel_title"]) for p in list(found.values())[:30]],
        "oxirgi_postlar": [dict(_brief(p, 250), kanal=p["channel_title"]) for p in recent],
    }
    return await generate(ASK_SYSTEM, f"MA'LUMOTLAR:\n{json.dumps(ctx, ensure_ascii=False)}\n\nSAVOL: {question}")
