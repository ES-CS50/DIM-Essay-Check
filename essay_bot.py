import asyncio
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes,
)

import database
from ai_service import GeminiClient, evaluate_essay, ocr_image, apply_cascade

load_dotenv()
logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.getenv("TELEGRAM_TOKEN", "")
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
DON_K = os.getenv("DONATE_KAPITAL", "")
DON_A = os.getenv("DONATE_ABB", "")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}

ai = GeminiClient(GEMINI_KEY) if GEMINI_KEY else None
LANG_LABELS = {"az": "Azərbaycan dili", "ru": "Русский язык", "en": "English"}
LANG_IDX = {"ru": 0, "az": 1, "en": 2}

# Компактный словарь: (ru, az, en)
M = {
    "choose": ("Выбери язык объяснений. Тема и эссе всегда на английском.",
               "İzah dilini seçin. Mövzu və esse həmişə ingilis dilində.",
               "Choose explanation language. Topic and essay are always in English."),
    "lang_set": ("Язык: {lang}. Пришли ТЕМУ эссе (вопрос) — текстом или фото.",
                 "Dil: {lang}. Essenin MÖVZUSUNU göndər — mətn və ya foto.",
                 "Language: {lang}. Send the TOPIC — text or photo."),
    "topic_ok": ("Тема принята. Пришли сам абзац (эссе) — текстом или фото. Минимум 100 слов.",
                 "Mövzu qəbul edildi. İndi abzası (essenı) göndər — mətn və ya foto. Min 100 söz.",
                 "Topic accepted. Send the paragraph (essay) — text or photo. Min 100 words."),
    "too_short": ("Слишком коротко: {n} слов. Нужно минимум 70 (для полного балла 100).",
                  "Çox qısa: {n} söz. Min 70 (tam bal üçün 100) lazımdır.",
                  "Too short: {n} words. Min 70 (100 for full marks)."),
    "checking": ("Проверяю эссе…", "Esse yoxlanılır…", "Checking essay…"),
    "reading": ("Читаю изображение…", "Şəkil oxunur…", "Reading image…"),
    "err_ocr": ("Не удалось распознать текст. Пришли фото чётче или напечатай.",
                "Mətn tanınmadı. Daha aydın foto göndər və ya yaz.",
                "OCR failed. Send clearer photo or type text."),
    "err_ai": ("Ошибка AI. Попробуй ещё раз через минуту.",
               "AI xətası. Bir dəqiqədən sonra cəhd et.",
               "AI error. Try again in a minute."),
    "no_ai": ("AI-ключ не настроен.", "AI açarı yoxdur.", "AI key not configured."),
    "send_media": ("Пришли текст или фото.", "Mətn və ya foto göndər.", "Send text or photo."),
    "res_title": ("📝 Результат проверки", "📝 Yoxlama nəticəsi", "📝 Check result"),
    "words": ("Слов: {n}", "Sözlər: {n}", "Words: {n}"),
    "total": ("Итог: {s} / 5", "Yekun: {s} / 5", "Total: {s} / 5"),
    "A": ("A. Задание: {s}/1", "A. Tapşırıq: {s}/1", "A. Task: {s}/1"),
    "B": ("B. Логика: {s}/2", "B. Məntiq: {s}/2", "B. Content: {s}/2"),
    "C": ("C. Грамматика: {s}/1", "C. Qrammatika: {s}/1", "C. Grammar: {s}/1"),
    "D": ("D. Лексика: {s}/1", "D. Lüğət: {s}/1", "D. Vocabulary: {s}/1"),
    "struct": ("Структура:", "Struktur:", "Structure:"),
    "st_t": ("Topic sentence: {v}", "Topic sentence: {v}", "Topic sentence: {v}"),
    "st_2": ("2 идеи: {v}", "2 ideya: {v}", "2 ideas: {v}"),
    "st_b": ("Обе стороны: {v}", "Hər iki tərəf: {v}", "Both sides: {v}"),
    "st_c": ("Вывод: {v}", "Nəticə: {v}", "Conclusion: {v}"),
    "str": ("Сильные стороны:", "Güclü tərəflər:", "Strengths:"),
    "prob": ("Проблемы:", "Problemlər:", "Problems:"),
    "adv": ("Что сделать:", "Nə etməli:", "Advice:"),
    "imp": ("Улучшенное 1-е предложение:", "Yaxşılaşdırılmış 1-ci cümlə:", "Improved first sentence:"),
    "prog": ("📈 Прогресс: первый {f} → последний {l} (разница {d:+.2f}, {p:+.1f}%), проверок: {c}",
             "📈 İrəliləyiş: ilk {f} → son {l} (fərq {d:+.2f}, {p:+.1f}%), yoxlama: {c}",
             "📈 Progress: first {f} → last {l} (diff {d:+.2f}, {p:+.1f}%), checks: {c}"),
    "disc": ("⚠️ Тренировочный ориентир, не официальный балл DİM.",
             "⚠️ Təlim göstəricisidir, rəsmi DİM balı deyil.",
             "⚠️ Practice guide, not official DİM score."),
    "new": ("Новое эссе", "Yeni esse", "New essay"),
    "chg": ("Сменить язык", "Dili dəyiş", "Change language"),
    "don": ("❤️ Поддержать", "❤️ Dəstək", "❤️ Donate"),
    "new_topic": ("Пришли ТЕМУ нового эссе — текстом или фото.",
                  "Yeni essenin MÖVZUSUNU göndər — mətn və ya foto.",
                  "Send TOPIC of new essay — text or photo."),
    "choose_new": ("Выбери язык:", "Dili seç:", "Choose language:"),
    "don_none": ("Реквизиты пока не настроены.", "Rekvizitlər hələ yoxdur.", "Donation details not configured."),
    "don_thx": ("Спасибо за поддержку ❤️", "Dəstəyə təşəkkür ❤️", "Thank you ❤️"),
    "kap": ("Kapital Bank: {v}", "Kapital Bank: {v}", "Kapital Bank: {v}"),
    "abb": ("ABB Bank: {v}", "ABB Bank: {v}", "ABB Bank: {v}"),
    "st_title": ("📊 Статистика", "📊 Statistika", "📊 Statistics"),
    "st_u": ("Пользователей: {n}", "İstifadəçi: {n}", "Users: {n}"),
    "st_c": ("Проверок: {n}", "Yoxlama: {n}", "Checks: {n}"),
    "st_p": ("С прогрессом: {n}", "İrəliləyişlə: {n}", "With progress: {n}"),
    "st_avg": ("Средний: {f} → {l} (Δ {d:+.2f}, {p:+.1f}%)", "Orta: {f} → {l} (Δ {d:+.2f}, {p:+.1f}%)", "Average: {f} → {l} (Δ {d:+.2f}, {p:+.1f}%)"),
    "st_up": ("Улучшили: {n}, ухудшили: {m}, без изменений: {k}", "Yaxşılaşdı: {n}, pisləşdi: {m}, dəyişmədi: {k}", "Improved: {n}, worsened: {m}, unchanged: {k}"),
    "no_admin": ("Только для админа.", "Yalnız admin üçün.", "Admin only."),
}


def t(lang, key, **kw):
    s = M[key][LANG_IDX.get(lang, 0)]
    return s.format(**kw) if kw else s


def main_kb(lang):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(t(lang, "new"), callback_data="new_essay"),
        InlineKeyboardButton(t(lang, "chg"), callback_data="change_lang"),
        InlineKeyboardButton(t(lang, "don"), callback_data="donate"),
    ]])


def lang_kb():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Azərbaycan dili", callback_data="lang_az"),
        InlineKeyboardButton("Русский язык", callback_data="lang_ru"),
        InlineKeyboardButton("English", callback_data="lang_en"),
    ]])


def bottom_kb():
    return ReplyKeyboardMarkup([[
        KeyboardButton("❤️ Поддержать / Dəstək / Donate"),
    ]], resize_keyboard=True)


async def reply(update, text, lang=None, kb=None):
    await update.message.reply_text(
        text,
        reply_markup=kb or (main_kb(lang) if lang else None),
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    await database.save_user(u.id, u.username, u.first_name)
    await database.set_state(u.id, "choose_lang", None)
    await update.message.reply_text(
        t("ru", "choose") + "\nChoose / Выбери / Seç:",
        reply_markup=lang_kb(),
    )
    await update.message.reply_text("Меню внизу 👇", reply_markup=bottom_kb())


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return
    lang = await database.get_language(update.effective_user.id)
    s = await database.get_admin_stats()
    recent = await database.get_recent_users(10)
    lines = [
        t(lang, "st_title"),
        t(lang, "st_u", n=s["users"]),
        t(lang, "st_c", n=s["checks"]),
        t(lang, "st_p", n=s["with_progress"]),
        t(lang, "st_avg", f=s["avg_first"], l=s["avg_last"], d=s["avg_diff"], p=s["avg_pct"]),
        t(lang, "st_up", n=s["improved"], m=s["worsened"], k=s["stayed"]),
    ]
    for u in recent:
        uname = f"@{u['username']}" if u["username"] else (u["first_name"] or str(u["user_id"]))
        lines.append(f"• {uname} — {u['checks']}")
    await reply(update, "\n".join(lines), lang=lang)


async def cb_lang(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    lang = q.data.replace("lang_", "")
    uid = q.from_user.id
    await database.set_language(uid, lang)
    await database.set_state(uid, "waiting_topic", None)
    await q.edit_message_text(t(lang, "lang_set", lang=LANG_LABELS[lang]), reply_markup=main_kb(lang))


async def cb_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    lang = await database.get_language(uid)
    await database.set_state(uid, "waiting_topic", None)
    await q.edit_message_text(t(lang, "new_topic"), reply_markup=main_kb(lang))


async def cb_change(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    lang = await database.get_language(uid)
    await database.set_state(uid, "choose_lang", None)
    await q.edit_message_text(t(lang, "choose_new"), reply_markup=lang_kb())


async def show_donate(update, lang, edit=False):
    parts = []
    if DON_K:
        parts.append(t(lang, "kap", v=DON_K))
    if DON_A:
        parts.append(t(lang, "abb", v=DON_A))
    text = t(lang, "don_thx") + "\n\n" + "\n".join(parts) if parts else t(lang, "don_none")
    if edit:
        await update.callback_query.edit_message_text(text, reply_markup=main_kb(lang))
    else:
        await update.message.reply_text(text, reply_markup=main_kb(lang))


async def cb_donate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    lang = await database.get_language(q.from_user.id)
    await show_donate(update, lang, edit=True)


async def get_content_text(update, lang):
    msg = update.message
    if msg.text and msg.text.strip():
        return msg.text.strip()
    data, mime = None, None
    if msg.photo:
        f = await context_get_file(update, msg.photo[-1].file_id)
        data, mime = f, "image/jpeg"
    elif msg.document and msg.document.mime_type and msg.document.mime_type.startswith("image/"):
        f = await context_get_file(update, msg.document.file_id)
        data, mime = f, msg.document.mime_type
    if not data:
        await reply(update, t(lang, "send_media"), lang=lang)
        return None
    if not ai:
        await reply(update, t(lang, "no_ai"), lang=lang)
        return None
    await reply(update, t(lang, "reading"), lang=lang)
    try:
        text = await asyncio.to_thread(ocr_image, ai, data, mime)
    except Exception:
        logger.exception("OCR failed")
        await reply(update, t(lang, "err_ocr"), lang=lang)
        return None
    if not text:
        await reply(update, t(lang, "err_ocr"), lang=lang)
        return None
    return text


async def context_get_file(update, file_id):
    # helper with context saved in update.bot_data? we pass via closure not possible; use bot directly
    f = await update.get_bot().get_file(file_id)
    return bytes(await f.download_as_bytearray())


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    txt = (update.message.text or "").strip()
    low = txt.lower()

    if "поддержать" in low or "dəstək" in low or "donate" in low:
        lang = await database.get_language(uid)
        await show_donate(update, lang, edit=False)
        return
    if low == "/start":
        return
    if low == "/stats":
        return

    lang = await database.get_language(uid)
    state, topic = await database.get_state(uid)

    if state == "choose_lang" or not state:
        await reply(update, t(lang, "choose"), kb=lang_kb())
        return

    text = await get_content_text(update, lang)
    if not text:
        return

    if state == "waiting_topic":
        await database.set_state(uid, "waiting_essay", text)
        await reply(update, t(lang, "topic_ok"), lang=lang)
        return

    # state == waiting_essay
    wc = len(text.split())
    if wc < 70:
        await reply(update, t(lang, "too_short", n=wc), lang=lang)
        return
    if not ai:
        await reply(update, t(lang, "no_ai"), lang=lang)
        return
    await reply(update, t(lang, "checking"), lang=lang)
    try:
        raw = await asyncio.to_thread(evaluate_essay, ai, topic or "", text, LANG_LABELS.get(lang, "ru"))
    except Exception:
        logger.exception("Eval failed")
        await reply(update, t(lang, "err_ai"), lang=lang)
        return

    scores = apply_cascade(raw, wc)
    await database.save_submission(uid, topic or "", text, scores, wc)
    metrics = await database.get_user_metrics(uid)

    st = raw.get("structure", {})
    lines = [
        t(lang, "res_title"),
        t(lang, "words", n=wc),
        t(lang, "total", s=scores["total"]),
        "",
        t(lang, "A", s=scores["a"]),
        t(lang, "B", s=scores["b"]),
        t(lang, "C", s=scores["c"]),
        t(lang, "D", s=scores["d"]),
        "",
        t(lang, "struct"),
        t(lang, "st_t", v="✅" if st.get("topic_sentence") else "❌"),
        t(lang, "st_2", v="✅" if st.get("two_supporting_ideas") else "❌"),
        t(lang, "st_b", v="✅" if st.get("both_sides") else "❌"),
        t(lang, "st_c", v="✅" if st.get("concluding_sentence") else "❌"),
        "",
        t(lang, "str"), raw.get("strengths", "—"),
        "", t(lang, "prob"), raw.get("problems", "—"),
        "", t(lang, "adv"), raw.get("advice", "—"),
        "", t(lang, "imp"), raw.get("improved_first_sentence", "—"),
    ]
    if metrics:
        lines += ["", t(lang, "prog", f=metrics["first"], l=metrics["last"],
                         d=metrics["diff"], p=metrics["percent"], c=metrics["count"])]
    lines += ["", t(lang, "disc")]
    await reply(update, "\n".join(lines), lang=lang)
    await database.set_state(uid, "waiting_topic", None)


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")
    def log_message(self, *a):
        pass


def run_health():
    port = int(os.environ.get("PORT", "10000"))
    srv = HTTPServer(("0.0.0.0", port), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    logger.info("Health on port %s", port)


def main():
    if not TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN not set")
    if not GEMINI_KEY:
        logger.warning("GEMINI_API_KEY not set")
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(database.init_db())
    run_health()

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CallbackQueryHandler(cb_lang, pattern="^lang_"))
    app.add_handler(CallbackQueryHandler(cb_new, pattern="^new_essay$"))
    app.add_handler(CallbackQueryHandler(cb_change, pattern="^change_lang$"))
    app.add_handler(CallbackQueryHandler(cb_donate, pattern="^donate$"))
    app.add_handler(MessageHandler(
        (filters.TEXT & ~filters.COMMAND) | filters.PHOTO | filters.Document.IMAGE,
        on_message
    ))
    logger.info("Bot started")
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
