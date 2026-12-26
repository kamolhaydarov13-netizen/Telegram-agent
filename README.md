# 📡 Telegram kanal agenti

Ochiq va yopiq Telegram kanallardagi **barcha kontentni** yuklab oladi, **Gemini AI** bilan tahlil qiladi, **Google Sheets** ga hisobot qilib yozadi va natijalarni **Telegram bot** hamda **web panel** orqali ko'rsatadi.

## Imkoniyatlar
- 📥 Kanal tarixini to'liq yuklash: matn, rasm, video, hujjat, ovozli xabar, so'rovnomalar, havolalar, hashtaglar, forward manbasi
- 📊 Ko'rishlar, ulashishlar, izohlar, reaksiyalar (emoji bo'yicha) — oxirgi 100 post har yangilanishda qayta hisoblanadi
- 🔒 Yopiq kanallar: taklif havolasi (`t.me/+...`) orqali yoki akkaunt a'zo bo'lgan kanallar ro'yxatidan
- 🔁 Avtomatik yangilash (standart: har 60 daqiqada), faqat yangi postlar yuklanadi, uzilsa davom etadi
- 🤖 AI: har bir postga mavzu, qisqa mazmun va kayfiyat; kanal bo'yicha va umumiy tahliliy hisobot; postlar asosida savol-javob
- 📗 Google Sheets: `Kanallar`, `Postlar`, `Oylik statistika`, `AI hisobotlar` varaqlari
- 💬 Bot: kanal qo'shish, yangilash, oxirgi postlarni media bilan ko'rish, qidiruv, hisobot, eksport
- 🌐 Web panel: statistika, kanallar, postlar (media ko'rinishi, qidiruv, saralash), AI hisobotlar

## ⚙️ Sozlash (bir marta)

### 1. Telegram API (majburiy)
Bot API kanal tarixini o'qiy olmaydi, shuning uchun kanallar oddiy Telegram akkaunt orqali o'qiladi.
1. https://my.telegram.org → telefon bilan kiring → **API development tools**
2. `api_id` va `api_hash` ni `.env` dagi `TG_API_ID`, `TG_API_HASH` ga yozing, `TG_PHONE` ga raqamni.
> Alohida (asosiy bo'lmagan) akkaunt ishlatish tavsiya etiladi. Yopiq kanallarni faqat shu akkaunt a'zo bo'lsa yoki taklif havolasi bo'lsa o'qish mumkin.

### 2. Google Sheets (majburiy — hisobot uchun)

**A usul — Apps Script (oson, tavsiya etiladi):**
1. Jadvalni oching → **Kengaytmalar (Extensions) → Apps Script**
2. Ochilgan oynadagi kodni o'chirib, `google_apps_script.example.gs` faylidagi kodni qo'ying va `SECRET` ga `.env` dagi `GOOGLE_APPS_SCRIPT_SECRET` qiymatini yozing → 💾 Saqlash
3. **Deploy → New deployment** → ⚙️ turi: **Web app** → *Execute as*: **Me**, *Who has access*: **Anyone** → **Deploy** → ruxsat bering
4. Berilgan **Web app URL** (`https://script.google.com/macros/s/.../exec`) ni `.env` dagi `GOOGLE_APPS_SCRIPT_URL` ga yozing
   (`GOOGLE_APPS_SCRIPT_SECRET` skriptdagi `SECRET` bilan bir xil bo'lishi shart)

**B usul — service account:**
1. https://console.cloud.google.com → yangi loyiha → **APIs & Services → Library** → **Google Sheets API** ni yoqing
2. **IAM & Admin → Service accounts → Create** → yarating → **Keys → Add key → JSON**
3. Yuklangan faylni shu papkaga `credentials.json` nomi bilan qo'ying
4. Google Sheets jadvalini oching → **Ulashish (Share)** → JSON ichidagi `client_email` manzilini **Muharrir (Editor)** qilib qo'shing

### 3. Bot adminlari
`TELEGRAM_ADMIN_IDS` ga o'z Telegram ID ingizni yozing (@userinfobot). Bo'sh bo'lsa, botga birinchi `/start` bosgan odam admin bo'ladi.

## 🚀 Ishga tushirish
```bash
bash run.sh
```
Birinchi marta Telegram kod (va 2FA paroli bo'lsa) so'raydi. So'ng:
- Web panel: http://localhost:8080 (login/parol `.env` da: `WEB_USERNAME`, `WEB_PASSWORD`)
- Bot: Telegramda botga `/start`

Kanal qo'shish: botga yoki panelga `@kanal`, `https://t.me/kanal` yoki `https://t.me/+taklif` yuboring.

## Tuzilishi
```
main.py            — hammasini bitta jarayonda ishga tushiradi
login.py           — Telegram akkauntga kirish
agent/collector.py — kanallardan yuklash (Telethon)
agent/ai.py        — Gemini: tasniflash, hisobot, savol-javob
agent/sheets.py    — Google Sheets eksport
agent/bot.py       — Telegram bot
agent/web.py       — web panel API
agent/pipeline.py  — yuklash → AI → Sheets → xabar, rejalashtiruvchi
agent/db.py        — SQLite (data/agent.db)
static/            — web interfeys
```
Media fayllar `data/media/<kanal_id>/` ga saqlanadi (`MAX_MEDIA_MB` dan katta fayllar yuklanmaydi).

## Muhim
- Doimiy ishlaydigan jarayon kerak (kompyuter, VPS yoki server). Vercel kabi serverless platformalarda ishlamaydi.
- Katta kanallarni yuklashda Telegram cheklov (FloodWait) qo'yishi mumkin — agent avtomatik kutadi va davom etadi.
- `.env`, `credentials.json` va `data/` git'ga yuklanmaydi.
- Faqat o'zingizga ruxsat berilgan kanallar ma'lumotlaridan foydalaning; shaxsiy ma'lumotlarni tarqatishda qonunchilikka rioya qiling.
