import asyncio
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes,
)

import database
from ai_service import GeminiClient, evaluate_essay, ocr_image, apply_cascade

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
DONATE_KAPITAL = os.getenv("DONATE_KAPITAL", "")
DONATE_ABB = os.getenv("DONATE_ABB", "")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}

ai_client = GeminiClient(GEMINI_API_KEY) if GEMINI_API_KEY else None

LANG_LABELS = {"az": "Azərbaycan dili", "ru": "Русский язык", "en": "English"}
LOCK_FILE = "bot.lock"

TEXTS = {
    "ru": {
        "choose_lang": "Выбери язык объяснений. Тема и эссе всегда на английском.",
        "lang_chosen": "Язык объяснений: {lang}.\nТеперь пришли ТЕМУ эссе (вопрос) — текстом или фото.",
        "topic_accepted": "Тема принята. Теперь пришли сам абзац (эссе) — текстом или фото.\nМинимум 100 слов, один абзац.",
        "too_short": "Слишком короткий текст: {n} слов. Минимум для оценки — 70, а для полного балла по заданию — 100. Пришли текст длиннее.",
        "no_ai": "AI-ключ не настроен. Сообщи администратору.",
        "checking": "Проверяю эссе…",
        "eval_failed": "Не удалось получить оценку. Попробуй ещё раз через минуту.",
        "send_text_or_photo": "Пришли текст или фото (можно как документ).",
        "no_ai_ocr": "AI-ключ не настроен, распознавание фото недоступно.",
        "reading_image": "Читаю изображение…",
        "ocr_failed": "Не удалось распознать текст. Пришли фото почётче или напечатай текст.",
        "no_text_on_photo": "На фото не найден текст. Пришли фото почётче или напечатай текст.",
        "btn_new": "Проверить новое эссе",
        "btn_change": "Сменить язык",
        "btn_donate": "Поддержать",
        "result_title": "📝 Результат проверки",
        "lang_label": "Язык объяснений: {lang}",
        "word_count": "Количество слов: {n}",
        "total_score": "Итоговый балл: {s} / 5",
        "A_label": "A. Выполнение задания: {s} / 1",
        "B_label": "B. Раскрытие темы и логика: {s} / 2",
        "C_label": "C. Грамматика: {s} / 1",
        "D_label": "D. Словарный запас: {s} / 1",
        "structure_title": "Структура:",
        "topic_sentence": "— Topic sentence: {v}",
        "two_supporting": "— Две поддерживающие идеи: {v}",
        "both_sides": "— Обе стороны: {v}",
        "concluding": "— Concluding sentence: {v}",
        "strengths": "Сильные стороны:",
        "problems": "Проблемы:",
        "advice": "Что сделать:",
        "improved_first": "Улучшенный вариант первого предложения:",
        "progress_title": "📈 Твой прогресс:",
        "first_score": "— Первый балл: {s} / 5",
        "last_score": "— Последний балл: {s} / 5",
        "diff": "— Разница: {s:+.2f}",
        "improvement": "— Улучшение: {s:+.1f}%",
        "checks_total": "— Проверок всего: {n}",
        "disclaimer": "⚠️ Это тренировочный ориентир, а не официальный балл DİM.",
        "new_topic": "Пришли ТЕМУ нового эссе — текстом или фото.",
        "choose_new_lang": "Выбери новый язык объяснений:",
        "donate_not_configured": "Реквизиты для поддержки пока не настроены.",
        "donate_thanks": "Спасибо за поддержку ❤️",
        "kapital_label": "Kapital Bank: {v}",
        "abb_label": "ABB Bank kartı: {v}",
        "stats_title": "📊 СТАТИСТИКА БОТА",
        "total_users": "👥 Всего пользователей: {n}",
        "total_checks": "📝 Всего проверок: {n}",
        "with_progress": "📈 С прогрессом (≥2 проверки): {n}",
        "improvement_section": "── Улучшение (только с прогрессом) ──",
        "avg_first": "Средний первый балл: {s} / 5",
        "avg_last": "Средний последний балл: {s} / 5",
        "avg_diff": "Средний прирост: {s:+.2f}",
        "avg_pct": "Среднее улучшение: {s:+.1f}%",
        "improved": "📈 Улучшили: {n}",
        "worsened": "📉 Ухудшили: {n}",
        "stayed": "➖ Без изменений: {n}",
        "recent_users": "── Последние 10 пользователей ──",
        "checks_word": "проверок",
    },
    "az": {
        "choose_lang": "İzah dilini seçin. Mövzu və esse həmişə ingilis dilində olur.",
        "lang_chosen": "İzah dili: {lang}.\nİndi essenin MÖVZUSUNU (sualı) göndər — mətn və ya foto.",
        "topic_accepted": "Mövzu qəbul edildi. İndi abzasın özünü (essenı) göndər — mətn və ya foto.\nMinimum 100 söz, bir abzas.",
        "too_short": "Mətn çox qısadır: {n} söz. Qiymətləndirmə üçün minimum 70, tam bal üçün 100 söz lazımdır. Daha uzun mətn göndər.",
        "no_ai": "AI açarı quraşdırılmayıb. Administratora xəbər ver.",
        "checking": "Esse yoxlanılır…",
        "eval_failed": "Qiymət almaq alınmadı. Bir dəqiqədən sonra yenidən cəhd et.",
        "send_text_or_photo": "Mətn və ya foto göndər (sənəd kimi də olar).",
        "no_ai_ocr": "AI açarı quraşdırılmayıb, foto tanıma əlçatan deyil.",
        "reading_image": "Şəkil oxunur…",
        "ocr_failed": "Mətni tanımaq alınmadı. Daha aydın foto göndər və ya mətni yaz.",
        "no_text_on_photo": "Şəkildə mətn tapılmadı. Daha aydın foto göndər və ya mətni yaz.",
        "btn_new": "Yeni esseni yoxla",
        "btn_change": "Dili dəyiş",
        "btn_donate": "Dəstək ol",
        "result_title": "📝 Yoxlama nəticəsi",
        "lang_label": "İzah dili: {lang}",
        "word_count": "Söz sayı: {n}",
        "total_score": "Yekun bal: {s} / 5",
        "A_label": "A. Tapşırığın icrası: {s} / 1",
        "B_label": "B. Mövzunun açılışı və məntiq: {s} / 2",
        "C_label": "C. Qrammatika: {s} / 1",
        "D_label": "D. Lüğət ehtiyatı: {s} / 1",
        "structure_title": "Struktur:",
        "topic_sentence": "— Topic sentence: {v}",
        "two_supporting": "— İki dəstəkləyici ideya: {v}",
        "both_sides": "— Hər iki tərəf: {v}",
        "concluding": "— Concluding sentence: {v}",
        "strengths": "Güclü tərəflər:",
        "problems": "Problemlər:",
        "advice": "Nə etməli:",
        "improved_first": "Birinci cümlənin yaxşılaşdırılmış variantı:",
        "progress_title": "📈 Sənin irəliləyişin:",
        "first_score": "— İlk bal: {s} / 5",
        "last_score": "— Son bal: {s} / 5",
        "diff": "— Fərq: {s:+.2f}",
        "improvement": "— Yaxşılaşma: {s:+.1f}%",
        "checks_total": "— Ümumi yoxlama: {n}",
        "disclaimer": "⚠️ Bu təlim yönümlü göstəricidir, rəsmi DİM balı deyil.",
        "new_topic": "Yeni essenin MÖVZUSUNU göndər — mətn və ya foto.",
        "choose_new_lang": "Yeni izah dilini seç:",
        "donate_not_configured": "Dəstək rekvizitləri hələ quraşdırılmayıb.",
        "donate_thanks": "Dəstəyə görə təşəkkür ❤️",
        "kapital_label": "Kapital Bank: {v}",
        "abb_label": "ABB Bank kartı: {v}",
        "stats_title": "📊 BOT STATİSTİKASI",
        "total_users": "👥 Ümumi istifadəçi: {n}",
        "total_checks": "📝 Ümumi yoxlama: {n}",
        "with_progress": "📈 İrəliləyişi olan (≥2 yoxlama): {n}",
        "improvement_section": "── Yaxşılaşma (yalnız irəliləyişi olanlar) ──",
        "avg_first": "Orta ilk bal: {s} / 5",
        "avg_last": "Orta son bal: {s} / 5",
        "avg_diff": "Orta artım: {s:+.2f}",
        "avg_pct": "Orta yaxşılaşma: {s:+.1f}%",
        "improved": "📈 Yaxşılaşdı: {n}",
        "worsened": "📉 Pisləşdi: {n}",
        "stayed": "➖ Dəyişmədi: {n}",
        "recent_users": "── Son 10 istifadəçi ──",
        "checks_word": "yoxlama",
    },
    "en": {
        "choose_lang": "Choose the explanation language. Topic and essay are always in English.",
        "lang_chosen": "Explanation language: {lang}.\nNow send the essay TOPIC (question) — as text or photo.",
        "topic_accepted": "Topic accepted. Now send the paragraph (essay) itself — as text or photo.\nMinimum 100 words, one paragraph.",
        "too_short": "Text is too short: {n} words. Minimum for scoring is 70, for full task marks — 100. Send a longer text.",
        "no_ai": "AI key is not configured. Notify the administrator.",
        "checking": "Checking the essay…",
        "eval_failed": "Could not get a score. Try again in a minute.",
        "send_text_or_photo": "Send text or a photo (a document is fine too).",
        "no_ai_ocr": "AI key is not configured, photo recognition is unavailable.",
        "reading_image": "Reading the image…",
        "ocr_failed": "Could not recognise the text. Send a clearer photo or type the text.",
        "no_text_on_photo": "No text found on the photo. Send a clearer photo or type the text.",
        "btn_new": "Check new essay",
        "btn_change": "Change language",
        "btn_donate": "Donate",
        "result_title": "📝 Check result",
        "lang_label": "Explanation language: {lang}",
        "word_count": "Word count: {n}",
        "total_score": "Total score: {s} / 5",
        "A_label": "A. Task fulfilment: {s} / 1",
        "B_label": "B. Content and logic: {s} / 2",
        "C_label": "C. Grammar: {s} / 1",
        "D_label": "D. Vocabulary: {s} / 1",
        "structure_title": "Structure:",
        "topic_sentence": "— Topic sentence: {v}",
        "two_supporting": "— Two supporting ideas: {v}",
        "both_sides": "— Both sides: {v}",
        "concluding": "— Concluding sentence: {v}",
        "strengths": "Strengths:",
        "problems": "Problems:",
        "advice": "What to do:",
        "improved_first": "Improved version of the first sentence:",
        "progress_title": "📈 Your progress:",
        "first_score": "— First score: {s} / 5",
        "last_score": "— Last score: {s} / 5",
        "diff": "— Difference: {s:+.2f}",
        "improvement": "— Improvement: {s:+.1f}%",
        "checks_total": "— Total checks: {n}",
        "disclaimer": "⚠️ This is a practice guide, not an official DİM score.",
        "new_topic": "Send the TOPIC of the new essay — as text or photo.",
        "choose_new_lang": "Choose a new explanation language:",
        "donate_not_configured": "Donation details are not configured yet.",
        "donate_thanks": "Thank you for your support ❤️",
        "kapital_label": "Kapital Bank: {v}",
        "abb_label": "ABB Bank card: {v}",
        "stats_title": "📊 BOT STATISTICS",
        "total_users": "👥 Total users: {n}",
        "total_checks": "📝 Total checks: {n}",
        "with_progress": "📈 With progress (≥2 checks): {n}",
        "improvement_section": "── Improvement (only users with progress) ──",
        "avg_first": "Average first score: {s} / 5",
        "avg_last": "Average last score: {s} / 5",
        "avg_diff": "Average gain: {s:+.2f}",
        "avg_pct": "Average improvement: {s:+.1f}%",
        "improved": "📈 Improved: {n}",
        "worsened": "📉 Worsened: {n}",
        "stayed": "➖ Unchanged: {n}",
        "recent_users": "── Last 10 users ──",
        "checks_word": "checks",
    },
}


def acquire_lock() -> bool:
    try:
        if os.path.exists(LOCK_FILE):
            with open(LOCK_FILE, "r") as f:
                pid = int(f.read().strip())
            try:
                os.kill(pid, 0)
                logger.error("Another instance is running (PID %s). Exiting.", pid)
                return False
            except OSError:
                pass
        with open(LOCK_FILE, "w") as f:
            f.write(str(os.getpid()))
        return True
    except Exception:
        logger.exception("Lock check failed")
        return True


async def user_lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    lang = context.user_data.get("language")
    if not lang:
        lang = await database.get_language(update.effective_user.id)
    return lang if lang in TEXTS else "ru"


def language_keyboard():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Azərbaycan dili", callback_data="lang_az"),
        InlineKeyboardButton("Русский язык", callback_data="lang_ru"),
        InlineKeyboardButton("English", callback_data="lang_en"),
    ]])


def result_keyboard(lang: str):
    T = TEXTS[lang]
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(T["btn_new"], callback_data="new_essay"),
            InlineKeyboardButton(T["btn_change"], callback_data="change_lang"),
        ],
        [InlineKeyboardButton(T["btn_donate"], callback_data="donate")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await database.save_user(user.id, user.username, user.first_name)
    context.user_data.clear()
    await update.message.reply_text(
        "Choose language / Выбери язык / Dil seçin",
        reply_markup=language_keyboard(),
    )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return
    lang = await user_lang(update, context)
    T = TEXTS[lang]
    stats = await database.get_admin_stats()
    recent = await database.get_recent_users(10)

    lines = [
        T["stats_title"], "",
        T["total_users"].format(n=stats["total_users"]),
        T["total_checks"].format(n=stats["total_checks"]),
        T["with_progress"].format(n=stats["active_with_progress"]),
        "",
        T["improvement_section"],
        T["avg_first"].format(s=stats["avg_first"]),
        T["avg_last"].format(s=stats["avg_last"]),
        T["avg_diff"].format(s=stats["avg_diff"]),
        T["avg_pct"].format(s=stats["avg_pct"]),
        T["improved"].format(n=stats["improved"]),
        T["worsened"].format(n=stats["worsened"]),
        T["stayed"].format(n=stats["stayed"]),
        "",
        T["recent_users"],
    ]
    for u in recent:
        uname = f"@{u['username']}" if u["username"] else u["first_name"] or str(u["user_id"])
        lines.append(f"• {uname} — {u['checks']} {T['checks_word']}")

    await update.message.reply_text("\n".join(lines))


async def language_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    lang = query.data.replace("lang_", "")
    await database.set_language(query.from_user.id, lang)
    context.user_data["language"] = lang
    context.user_data["state"] = "waiting_topic"
    T = TEXTS[lang]
    await query.edit_message_text(T["lang_chosen"].format(lang=LANG_LABELS[lang]))


async def handle_topic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("state") != "waiting_topic":
        return
    lang = await user_lang(update, context)
    text = await extract_text(update, context, lang)
    if not text:
        return
    context.user_data["topic"] = text
    context.user_data["state"] = "waiting_essay"
    await update.message.reply_text(TEXTS[lang]["topic_accepted"])


async def handle_essay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("state") != "waiting_essay":
        return
    lang = await user_lang(update, context)
    T = TEXTS[lang]
    essay = await extract_text(update, context, lang)
    if not essay:
        return

    topic = context.user_data.get("topic", "")
    word_count = len(essay.split())

    if word_count < 70:
        await update.message.reply_text(T["too_short"].format(n=word_count))
        return

    if not ai_client:
        await update.message.reply_text(T["no_ai"])
        return

    await update.message.reply_text(T["checking"])

    try:
        raw = await asyncio.to_thread(
            evaluate_essay, ai_client, topic, essay, LANG_LABELS.get(lang, "ru")
        )
    except Exception:
        logger.exception("Essay evaluation failed")
        await update.message.reply_text(T["eval_failed"])
        return

    scores = apply_cascade(raw, word_count)
    await database.save_submission(update.effective_user.id, topic, essay, scores, word_count)

    metrics = await database.get_user_metrics(update.effective_user.id)
    report = format_report(raw, scores, word_count, lang, metrics)
    await update.message.reply_text(report, reply_markup=result_keyboard(lang))


async def extract_text(update: Update, context: ContextTypes.DEFAULT_TYPE, lang: str) -> str | None:
    T = TEXTS[lang]
    msg = update.message
    if msg.text and msg.text.strip():
        return msg.text.strip()

    image_bytes = None
    mime_type = None
    if msg.photo:
        photo = msg.photo[-1]
        file = await context.bot.get_file(photo.file_id)
        image_bytes = bytes(await file.download_as_bytearray())
        mime_type = "image/jpeg"
    elif msg.document and msg.document.mime_type and msg.document.mime_type.startswith("image/"):
        file = await context.bot.get_file(msg.document.file_id)
        image_bytes = bytes(await file.download_as_bytearray())
        mime_type = msg.document.mime_type

    if not image_bytes:
        await msg.reply_text(T["send_text_or_photo"])
        return None
    if not ai_client:
        await msg.reply_text(T["no_ai_ocr"])
        return None

    await msg.reply_text(T["reading_image"])
    try:
        text = await asyncio.to_thread(ocr_image, ai_client, image_bytes, mime_type)
    except Exception:
        logger.exception("OCR failed")
        await msg.reply_text(T["ocr_failed"])
        return None

    if not text:
        await msg.reply_text(T["no_text_on_photo"])
        return None
    return text


def format_report(raw: dict, scores: dict, word_count: int, lang: str, metrics: dict | None) -> str:
    T = TEXTS[lang]
    s = raw.get("structure", {})
    lines = [
        T["result_title"],
        T["lang_label"].format(lang=LANG_LABELS.get(lang, "ru")),
        T["word_count"].format(n=word_count),
        T["total_score"].format(s=scores["total"]),
        "",
        T["A_label"].format(s=scores["a"]),
        T["B_label"].format(s=scores["b"]),
        T["C_label"].format(s=scores["c"]),
        T["D_label"].format(s=scores["d"]),
        "",
        T["structure_title"],
        T["topic_sentence"].format(v="✅" if s.get("topic_sentence") else "❌"),
        T["two_supporting"].format(v="✅" if s.get("two_supporting_ideas") else "❌"),
        T["both_sides"].format(v="✅" if s.get("both_sides") else "❌"),
        T["concluding"].format(v="✅" if s.get("concluding_sentence") else "❌"),
        "",
        T["strengths"], str(raw.get("strengths", "—")),
        "", T["problems"], str(raw.get("problems", "—")),
        "", T["advice"], str(raw.get("advice", "—")),
        "", T["improved_first"], str(raw.get("improved_first_sentence", "—")),
    ]
    if metrics:
        lines += [
            "", T["progress_title"],
            T["first_score"].format(s=metrics["first"]),
            T["last_score"].format(s=metrics["last"]),
            T["diff"].format(s=metrics["diff"]),
            T["improvement"].format(s=metrics["percent"]),
            T["checks_total"].format(n=metrics["count"]),
        ]
    lines += ["", T["disclaimer"]]
    return "\n".join(lines)


async def new_essay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    lang = await user_lang(update, context)
    context.user_data["state"] = "waiting_topic"
    context.user_data.pop("topic", None)
    await query.edit_message_text(TEXTS[lang]["new_topic"])


async def change_language(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    lang = await user_lang(update, context)
    context.user_data["state"] = None
    await query.edit_message_text(TEXTS[lang]["choose_new_lang"], reply_markup=language_keyboard())


async def donate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    lang = await user_lang(update, context)
    T = TEXTS[lang]
    parts = []
    if DONATE_KAPITAL:
        parts.append(T["kapital_label"].format(v=DONATE_KAPITAL))
    if DONATE_ABB:
        parts.append(T["abb_label"].format(v=DONATE_ABB))
    if not parts:
        await query.edit_message_text(T["donate_not_configured"])
        return
    await query.edit_message_text(T["donate_thanks"] + "\n\n" + "\n".join(parts))


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def run_health_server():
    port = int(os.environ.get("PORT", "10000"))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    logger.info("Health server started on port %s", port)


def main():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN is not set")
    if not GEMINI_API_KEY:
        logger.warning("GEMINI_API_KEY is not set — AI features will not work")
    if not acquire_lock():
        return

    # ВАЖНО для Python 3.13:
    # создаём и устанавливаем новый событийный цикл, потому что asyncio.run()
    # закрывает цикл, а run_polling() в Python 3.13 не создаёт его сам.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    loop.run_until_complete(database.init_db())
    run_health_server()

    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CallbackQueryHandler(language_choice, pattern="^lang_"))
    app.add_handler(CallbackQueryHandler(new_essay, pattern="^new_essay$"))
    app.add_handler(CallbackQueryHandler(change_language, pattern="^change_lang$"))
    app.add_handler(CallbackQueryHandler(donate, pattern="^donate$"))
    app.add_handler(MessageHandler(filters.TEXT | filters.PHOTO | filters.Document.IMAGE, handle_topic))
    app.add_handler(MessageHandler(filters.TEXT | filters.PHOTO | filters.Document.IMAGE, handle_essay))

    logger.info("Bot started")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
