# JavaTez_Bot

Tezkor, asinxron, modulli Telegram bot — ruxsat etilgan va qonuniy video havolalarni tekshirib, zarur bo'lganda FFmpeg orqali MP4 (H.264/AAC) formatiga o'girib, Telegram orqali yetkazib beradi.

- **Loyiha turi:** Bepul Telegram Bot (monetizatsiyasiz)
- **Texnologiyalar:** Python 3.12+, Aiogram 3, AsyncIO, PostgreSQL, SQLAlchemy 2, Alembic, Redis, FFmpeg, HTTPX, Docker Compose, Pytest, Ruff, Pydantic Settings

---

## Arxitektura

```
Telegram User → Bot API → Aiogram Bot Server (app.main)
                                │
                    ┌───────────┴───────────┐
                    ▼                       ▼
              PostgreSQL (metadata)   Redis (priority queue, idempotency, locks, heartbeat)
                                            │
                                            ▼
                                  Background Worker (app.workers.worker)
                                            │
                          URL/SSRF Validator → Platform Adapter → FFmpeg Smart Processor
                                            │
                                            ▼
                                  Telegram MP4 Delivery → Temp File Cleanup
```

Alohida jarayon sifatida `app.workers.scheduler` muddati o'tgan vaqtinchalik fayllarni tozalaydi va ishdan chiqqan (stale) vazifalarni tiklaydi.

## Platforma qo'llab-quvvatlash holati

> **Muhim:** JavaTez_Bot DRM, login cheklovlari yoki platforma himoyalarini **chetlab o'tmaydi**. Ishlamaydigan adapterlar "qo'llab-quvvatlanadi" deb e'lon qilinmaydi.

| Platforma | Domen aniqlash | To'g'ridan-to'g'ri yuklash | Izoh |
|---|:---:|:---:|---|
| Direct Media (`.mp4`, `.mov`, `.mkv`, `.webm`, `.avi`) | ✅ | ✅ | SSRF/DNS tekshiruvi, streaming yuklab olish, magic-byte validatsiya |
| Generic HTTP/HTTPS `video/*` | ✅ | ✅ | Faqat haqiqiy video Content-Type va magic-byte mos kelsa |
| YouTube | ✅ | ❌ | Ixtiyoriy `YOUTUBE_API_KEY` orqali faqat rasmiy Data API v3 metadata |
| Instagram | ✅ | ❌ | Rasmiy API/ruxsat etilgan media havola talab etiladi |
| TikTok | ✅ | ❌ | Rasmiy API/ruxsat etilgan media havola talab etiladi |
| Facebook | ✅ | ❌ | Rasmiy API/ruxsat etilgan media havola talab etiladi |
| X / Twitter | ✅ | ❌ | Rasmiy API/ruxsat etilgan media havola talab etiladi |
| Vimeo | ✅ | ❌ | Rasmiy API/ruxsat etilgan media havola talab etiladi |
| Reddit | ✅ | ❌ | Rasmiy API/ruxsat etilgan media havola talab etiladi |
| Dailymotion | ✅ | ❌ | Rasmiy API/ruxsat etilgan media havola talab etiladi |
| Twitch | ✅ | ❌ | Rasmiy API/ruxsat etilgan media havola talab etiladi |

Yangi platforma qo'shish uchun `app/platforms/base.py` dagi `BasePlatformAdapter` interfeysidan meros olib, `app/platforms/registry.py` ga ro'yxatdan o'tkazish kifoya.

## Foydalanuvchi va admin buyruqlari

**Asosiy buyruqlar:**
- `/start` — Botni ishga tushirish
- `/help` — Foydalanish yo'riqnomasi
- `/about` — Loyiha haqida
- `/status` — Tizim, Redis, DB, FFmpeg va navbat holati
- `/cancel` — Faol jarayonni bekor qilish

**Admin buyruqlari** (`ADMIN_IDS` bilan himoyalangan):
- `/admin` — Admin menyusi
- `/stats` — Foydalanuvchi, vazifa, navbat, CPU/RAM/Disk statistikasi
- `/users` — Oxirgi 20 foydalanuvchi
- `/jobs` — Oxirgi 15 vazifa
- `/errors` — Oxirgi xatoliklar
- `/broadcast <matn>` — Barcha foydalanuvchilarga xabar yuborish
- `/maintenance on|off` — Texnik xizmat rejimini yoqish/o'chirish

## Xavfsizlik

- URL scheme allowlist (`http`, `https` only), credential blocking (`user:pass@host`)
- SSRF va DNS rebinding himoyasi (private/loopback/link-local/multicast/reserved/metadata IP'lar bloklangan, har bir HTTP redirect qayta tekshiriladi)
- Optional domain allowlist (`ALLOWED_DOMAINS`)
- Magic-byte file signature tekshiruvi (`ftyp`, `EBML`, `RIFF AVI `)
- `shell=False` bilan FFmpeg/FFprobe chaqiruvlari, timeout va cancel termination
- Fayl hajmi va davomiylik limitlari
- Redis-based rate limiting va per-user faol vazifa limiti
- Idempotency kalitlari va delivery lock (dublikat yuborishdan himoya)
- Loglarda token, parol va API kalitlarni avtomatik niqoblash (`SecretRedactionFilter`)
- Docker konteynerida `non-root` foydalanuvchi (`javatez`)

## O'rnatish va ishga tushirish

### 1. Muhit o'zgaruvchilarini sozlash

```bash
cp .env.example .env
```

`.env` faylida kamida quyidagilarni to'ldiring:
- `BOT_TOKEN` — `@BotFather` bergan token (**hech qachon GitHub'ga yuklamang!**)
- `ADMIN_IDS` — administrator Telegram ID'lari (vergul bilan ajratilgan)
- `POSTGRES_PASSWORD` — kuchli ma'lumotlar bazasi paroli

> **Eslatma (50 MB dan katta fayllar):** Standart Telegram Bot API 50 MB limitiga ega. Katta fayllar uchun `TELEGRAM_LOCAL_API=true`, `TELEGRAM_API_BASE_URL=http://telegram-bot-api:8081` va `MAX_FILE_SIZE` parametrlarini sozlash mumkin.

### 2. Docker Compose orqali ishga tushirish (Tavsiya etiladi)

```bash
docker compose up --build -d
```

Servislar: `postgres`, `redis`, `migrate` (Alembic), `bot`, `worker`, `scheduler`.

Worker sonini oshirish:
```bash
docker compose up -d --scale worker=3
```

Loglarni ko'rish:
```bash
docker compose logs -f bot worker scheduler
```

### 3. Tezkor lokal ishga tushirish (Docker/PostgreSQL/Redis'siz)

Lokal kompyuterda darhol sinab ko'rish uchun:

```powershell
.\start_bot.ps1
```

yoki:

```bash
python -m app.standalone
```

Bu rejim SQLite (`storage/javatez_local.db`), in-process Redis navbati va lokal FFmpeg bilan bot + worker + scheduler'ni bitta jarayonda ishga tushiradi. Production VPS uchun **Docker Compose** usulidan foydalaning.

### 4. Lokal ishlab chiqish va testlar

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
```

Migratsiyalarni qo'llash (PostgreSQL ishlab turganida):
```bash
alembic upgrade head
```

Servislarni alohida ishga tushirish:
```bash
python -m app.main
python -m app.workers.worker
python -m app.workers.scheduler
```

Test va kod sifatini tekshirish:
```bash
ruff check app tests
pytest -v
```
