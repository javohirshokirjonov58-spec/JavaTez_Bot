"""Uzbek-language user-facing messages and status rendering."""

from __future__ import annotations

START_MESSAGE = (
    "JavaTez_Bot botiga xush kelibsiz!\n\n"
    "Internetdagi qo'llab-quvvatlanadigan va yuklab olishga ruxsat etilgan "
    "video havolalarni yuboring.\n\n"
    "Bot ularni qayta ishlab, sizga MP4 formatida yuboradi.\n"
    "Bepul foydalanish."
)

HELP_MESSAGE = (
    "<b>Foydalanish yo'riqnomasi</b>\n\n"
    "1. Qo'llab-quvvatlanadigan video havolani yuboring.\n"
    "2. Bot havolani tekshiradi va manbasini aniqlaydi.\n"
    "3. Video tekshirilib, kerak bo'lsa MP4 (H.264/AAC) formatiga o'giriladi.\n"
    "4. Tayyor video sizga yuboriladi.\n\n"
    "<b>Hozirda to'liq qo'llab-quvvatlanadigan manba:</b>\n"
    "• Bevosita video havolalar (<code>.mp4</code>, <code>.mov</code>, <code>.mkv</code>, "
    "<code>.webm</code>, <code>.avi</code> — ommaviy HTTP/HTTPS)\n\n"
    "<b>Aniqlanadigan platformalar:</b>\n"
    "YouTube, Instagram, TikTok, Facebook, X / Twitter, Vimeo, Reddit, Dailymotion, Twitch.\n"
    "<i>Eslatma:</i> Ushbu platformalar uchun himoya (DRM/login) chetlab o'tilmaydi; "
    "faqat rasmiy API yoki ruxsat etilgan to'g'ridan-to'g'ri media havolalar qayta ishlanadi.\n\n"
    "<b>Buyruqlar:</b>\n"
    "/start — Botni ishga tushirish\n"
    "/help — Yordam\n"
    "/about — Loyiha haqida\n"
    "/status — Bot va navbat holati\n"
    "/cancel — Faol jarayonni bekor qilish"
)

ABOUT_MESSAGE = (
    "<b>JavaTez_Bot</b>\n\n"
    "Tezkor, asinxron va bepul video qayta ishlash Telegram boti.\n"
    "Texnologiyalar: Python 3.12+, Aiogram 3, Redis, PostgreSQL, FFmpeg.\n\n"
    "Bot faqat qonuniy va ruxsat etilgan media manbalari bilan ishlaydi."
)

MAINTENANCE_MESSAGE = (
    "Hozirda botda texnik xizmat ko'rsatish ishlari olib borilmoqda. "
    "Iltimos, birozdan so'ng qayta urinib ko'ring."
)

NO_URL_MESSAGE = (
    "Video havola topilmadi. Iltimos, <code>https://...</code> ko'rinishidagi "
    "ruxsat etilgan video havolani yuboring."
)

CANCELLED_MESSAGE = "Jarayon bekor qilindi."
NO_ACTIVE_JOB_MESSAGE = "Sizda hozircha bekor qilish mumkin bo'lgan faol jarayon yo'q."
ADMIN_DENIED_MESSAGE = "Bu buyruq faqat administratorlar uchun."


ERROR_MESSAGES: dict[str, str] = {
    "INVALID_URL": "Havola noto'g'ri yoki xavfsiz emas. Iltimos, to'g'ri HTTP/HTTPS havola yuboring.",
    "BLOCKED_URL": "Xavfsizlik sababli bu manzilga murojaat qilish taqiqlangan.",
    "DOMAIN_NOT_ALLOWED": "Bu domen hozircha ruxsat etilgan ro'yxatda emas.",
    "PLATFORM_UNSUPPORTED": (
        "Bu platforma aniqlandi, ammo hozircha to'g'ridan-to'g'ri yuklab olish "
        "qo'llab-quvvatlanmaydi (DRM/login himoyasi chetlab o'tilmaydi). "
        "Iltimos, ruxsat etilgan bevosita video havola (.mp4, .mov, .mkv, .webm, .avi) yuboring."
    ),
    "FILE_TOO_LARGE": (
        "Video hajmi belgilangan maksimal limitdan oshib ketdi. Iltimos, kichikroq fayl yuboring."
    ),
    "DURATION_EXCEEDED": "Video davomiyligi belgilangan maksimal limitdan oshib ketdi.",
    "INVALID_MEDIA": "Manzil haqiqiy yoki qo'llab-quvvatlanadigan video faylga ishora qilmayapti.",
    "DOWNLOAD_FAILED": "Videoni manbadan yuklab olib bo'lmadi. Havolani tekshirib qayta urinib ko'ring.",
    "CONVERSION_FAILED": "Videoni MP4 formatiga qayta ishlashda xatolik yuz berdi.",
    "TIMEOUT": "Jarayon uchun ajratilgan vaqt tugadi. Iltimos, keyinroq qayta urinib ko'ring.",
    "RATE_LIMITED": "So'rovlar soni limitdan oshdi. Iltimos, biroz kutib qayta urinib ko'ring.",
    "USER_JOB_LIMIT": (
        "Sizda allaqachon maksimal ruxsat etilgan faol vazifalar mavjud. "
        "Ular tugashini kuting yoki /cancel buyrug'idan foydalaning."
    ),
    "QUEUE_FULL": "Server hozir band. Iltimos, birozdan so'ng qayta urinib ko'ring.",
    "DELIVERY_FAILED": "Tayyor videoni Telegramga yuborishda xatolik yuz berdi.",
    "FFMPEG_MISSING": "Serverda FFmpeg media moduli topilmadi. Administratorga murojaat qiling.",
    "INTERNAL_ERROR": "Ichki xatolik yuz berdi. Iltimos, keyinroq qayta urinib ko'ring.",
    "CANCELLED": CANCELLED_MESSAGE,
}


STATUS_LABELS: dict[str, str] = {
    "RECEIVED": "Qabul qilindi",
    "VALIDATING": "Havola tekshirilmoqda",
    "QUEUED": "Navbatda kutilmoqda",
    "PROCESSING": "Video yuklab olinmoqda va tahlil qilinmoqda",
    "CONVERTING": "MP4 formatiga qayta ishlanmoqda",
    "UPLOADING": "Telegramga yuborilmoqda",
    "COMPLETED": "Yakunlandi",
    "FAILED": "Xatolik",
    "CANCELLED": "Bekor qilindi",
}


def format_bytes(size: int | None) -> str:
    """Human-readable byte formatter."""
    if size is None or size < 0:
        return "noma'lum"
    units = ("B", "KB", "MB", "GB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} GB"


def format_duration(seconds: float | None) -> str:
    """Format duration in seconds as MM:SS or HH:MM:SS."""
    if seconds is None or seconds < 0:
        return "noma'lum"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_job_progress(
    job_id: str,
    platform: str,
    status: str,
    progress_percent: int | None = None,
    detail: str | None = None,
) -> str:
    """Render honest, worker-reported job progress in Uzbek."""
    step_order = (
        ("VALIDATING", "Havola tekshirilmoqda"),
        ("PROCESSING", "Video yuklanmoqda va tahlil qilinmoqda"),
        ("CONVERTING", "MP4 tayyorlanmoqda"),
        ("UPLOADING", "Telegramga yuborilmoqda"),
    )
    order_index = {
        "RECEIVED": -1,
        "VALIDATING": 0,
        "QUEUED": 0,
        "PROCESSING": 1,
        "CONVERTING": 2,
        "UPLOADING": 3,
        "COMPLETED": 4,
        "FAILED": -2,
        "CANCELLED": -2,
    }.get(status, -1)

    lines = [
        f"<b>Vazifa:</b> <code>{job_id[:8]}</code>",
        f"<b>Manba:</b> {platform}",
        f"<b>Holat:</b> {STATUS_LABELS.get(status, status)}",
    ]

    if progress_percent is not None and 0 <= progress_percent <= 100:
        filled = progress_percent // 10
        bar = "█" * filled + "░" * (10 - filled)
        lines.append(f"<b>Jarayon:</b> [{bar}] {progress_percent}%")

    lines.append("")
    for idx, (code, label) in enumerate(step_order):
        if status == "COMPLETED" or idx < order_index:
            state = "Bajarildi"
            icon = "✅"
        elif idx == order_index or (status == "QUEUED" and code == "VALIDATING"):
            state = "Jarayonda" if status != "QUEUED" else "Navbatda"
            icon = "⏳"
        else:
            state = "Kutilmoqda"
            icon = "▫️"
        lines.append(f"{icon} {label} — <i>{state}</i>")

    if detail:
        lines.append(f"\n<i>{detail}</i>")
    return "\n".join(lines)


def get_error_message(error_code: str | None) -> str:
    """Return user-friendly Uzbek error message for a given error code."""
    if not error_code:
        return ERROR_MESSAGES["INTERNAL_ERROR"]
    return ERROR_MESSAGES.get(error_code, ERROR_MESSAGES["INTERNAL_ERROR"])
