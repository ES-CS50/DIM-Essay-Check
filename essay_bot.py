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


def language_keyboard():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Azərbaycan dili", callback_data="lang_az"),
        InlineKeyboardButton("Русский язык", callback_data="lang_ru"),
        InlineKeyboardButton("English", callback_data="lang_en"),
    ]])


def result_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Проверить новое эссе", callback_data="new_essay"),
            InlineKeyboardButton("Сменить язык", callback_data="change_lang"),
        ],
        [InlineKeyboardButton("Поддержать", callback_data="donate")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    await database.save_user(user.id, user.username, user.first_name)
    context.user_data.clear()
    await update.message.reply_text(
        "Выбери язык объяснений. Тема и эссе всегда на английском.\n"
        "Choose the explanation language. Topic and essay are always in English.",
        reply_markup=language_keyboard(),
    )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return
    stats = await database.get_admin_stats()
    recent = await database.get_recent_users(10)

    lines = [
        "📊 СТАТИСТИКА БОТА",
        "",
        f"👥 Всего пользователей: {stats['total_users']}",
        f"📝 Всего проверок: {stats['total_checks']}",
        f"📈 С прогрессом (≥2 проверки): {stats['active_with_progress']}",
        "",
        "── Улучшение (только с прогрессом) ──",
        f"Средний первый балл: {stats['avg_first']} / 5",
        f"Средний последний балл: {stats['avg_last']} / 5",
        f"Средний прирост: {stats['avg_diff']:+.2f}",
        f"Среднее улучшение: {stats['avg_pct']:+.1f}%",
        f"📈 Улучшили: {stats['improved']}",
        f"📉 Ухудшили: {stats['worsened']}",
        f"➖ Без изменений: {stats['stayed']}",
        "",
        "── Последние 10 пользователей ──",
    ]
    for u in recent:
        uname = f"@{u['username']}" if u["username"] else u["first_name"] or str(u["user_id"])
        lines.append(f"• {uname} — {u['checks']} проверок")

    await update.message.reply_text("\n".join(lines))


async def language_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    lang = query.data.replace("lang_", "")
    await database.set_language(query.from_user.id, lang)
    context.user_data["language"] = lang
    context.user_data["state"] = "waiting_topic"
    await query.edit_message_text(
        f"Язык объяснений: {LANG_LABELS[lang]}.\n"
        "Теперь пришли ТЕМУ эссе (вопрос) — текстом или фото."
    )


async def handle_topic(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("state") != "waiting_topic":
        return
    text = await extract_text(update, context)
    if not text:
        return
    context.user_data["topic"] = text
    context.user_data["state"] = "waiting_essay"
    await update.message.reply_text(
        "Тема принята. Теперь пришли сам абзац (эссе) — текстом или фото.\n"
        "Минимум 100 слов, один абзац."
    )


async def handle_essay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("state") != "waiting_essay":
        return
    essay = await extract_text(update, context)
    if not essay:
        return

    topic = context.user_data.get("topic", "")
    language = context.user_data.get("language") or await database.get_language(update.effective_user.id)
    word_count = len(essay.split())

    if word_count < 70:
        await update.message.reply_text(
            f"Слишком короткий текст: {word_count} слов. Минимум для оценки — 70, "
            f"а для полного балла по заданию — 100. Пришли текст длиннее."
        )
        return

    if not ai_client:
        await update.message.reply_text("AI-ключ не настроен. Сообщи администратору.")
        return

    await update.message.reply_text("Проверяю эссе…")

    try:
        raw = await asyncio.to_thread(
            evaluate_essay, ai_client, topic, essay, LANG_LABELS.get(language, "ru")
        )
    except Exception:
        logger.exception("Essay evaluation failed")
        await update.message.reply_text("Не удалось получить оценку. Попробуй ещё раз через минуту.")
        return

    scores = apply_cascade(raw, word_count)
    await database.save_submission(update.effective_user.id, topic, essay, scores, word_count)

    metrics = await database.get_user_metrics(update.effective_user.id)
    report = format_report(raw, scores, word_count, language, metrics)
    await update.message.reply_text(report, reply_markup=result_keyboard())


async def extract_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str | None:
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
        await msg.reply_text("Пришли текст или фото (можно как документ).")
        return None
    if not ai_client:
        await msg.reply_text("AI-ключ не настроен, распознавание фото недоступно.")
        return None

    await msg.reply_text("Читаю изображение…")
    try:
        text = await asyncio.to_thread(ocr_image, ai_client, image_bytes, mime_type)
    except Exception:
        logger.exception("OCR failed")
        await msg.reply_text("Не удалось распознать текст. Пришли фото почётче или напечатай текст.")
        return None

    if not text:
        await msg.reply_text("На фото не найден текст. Пришли фото почётче или напечатай текст.")
        return None
    return text


def format_report(raw: dict, scores: dict, word_count: int, language: str, metrics: dict | None) -> str:
    s = raw.get("structure", {})
    lines = [
        "📝 Результат проверки",
        f"Язык объяснений: {LANG_LABELS.get(language, 'ru')}",
        f"Количество слов: {word_count}",
        f"Итоговый балл: {scores['total']} / 5",
        "",
        f"A. Выполнение задания: {scores['a']} / 1",
        f"B. Раскрытие темы и логика: {scores['b']} / 2",
        f"C. Грамматика: {scores['c']} / 1",
        f"D. Словарный запас: {scores['d']} / 1",
        "",
        "Структура:",
        f"— Topic sentence: {'✅' if s.get('topic_sentence') else '❌'}",
        f"— Две поддерживающие идеи: {'✅' if s.get('two_supporting_ideas') else '❌'}",
        f"— Обе стороны: {'✅' if s.get('both_sides') else '❌'}",
        f"— Concluding sentence: {'✅' if s.get('concluding_sentence') else '❌'}",
        "",
        "Сильные стороны:", str(raw.get("strengths", "—")),
        "", "Проблемы:", str(raw.get("problems", "—")),
        "", "Что сделать:", str(raw.get("advice", "—")),
        "", "Улучшенный вариант первого предложения:",
        str(raw.get("improved_first_sentence", "—")),
    ]
    if metrics:
        lines += [
            "", "📈 Твой прогресс:",
            f"— Первый балл: {metrics['first']} / 5",
            f"— Последний балл: {metrics['last']} / 5",
            f"— Разница: {metrics['diff']:+.2f}",
            f"— Улучшение: {metrics['percent']:+.1f}%",
            f"— Проверок всего: {metrics['count']}",
        ]
    lines += ["", "⚠️ Это тренировочный ориентир, а не официальный балл DİM."]
    return "\n".join(lines)


async def new_essay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    context.user_data["state"] = "waiting_topic"
    context.user_data.pop("topic", None)
    await query.edit_message_text("Пришли ТЕМУ нового эссе — текстом или фото.")


async def change_language(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    context.user_data["state"] = None
    await query.edit_message_text("Выбери новый язык объяснений:", reply_markup=language_keyboard())


async def donate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = []
    if DONATE_KAPITAL:
        parts.append(f"Kapital Bank: {DONATE_KAPITAL}")
    if DONATE_ABB:
        parts.append(f"ABB Bank kartı: {DONATE_ABB}")
    if not parts:
        await query.edit_message_text("Реквизиты для поддержки пока не настроены.")
        return
    await query.edit_message_text("Спасибо за поддержку ❤️\n\n" + "\n".join(parts))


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

    asyncio.run(database.init_db())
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
