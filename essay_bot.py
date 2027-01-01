import asyncio
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dotenv import load_dotenv
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ReplyKeyboardMarkup, KeyboardButton,
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes,
)

import database
from ai_service import GeminiRESTClient, evaluate_essay, ocr_image, apply_cascade

load_dotenv()
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
DON_K = os.getenv("DONATE_KAPITAL", "").strip()
DON_A = os.getenv("DONATE_ABB", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}

ai = GeminiRESTClient(GEMINI_KEY) if GEMINI_KEY else None
LANG_LABELS = {"az": "Azərbaycan dili", "ru": "Русский язык", "en": "English"}
LANG_IDX = {"ru": 0, "az": 1, "en": 2}

RATE_LIMIT_COUNT = 8
RATE_LIMIT_WINDOW = 60

user_locks = {}
user_times = {}


def get_lock(uid):
    return user_locks.setdefault(uid, asyncio.Lock())


def check_rate(uid):
    now = time.time()
    arr = user_times.setdefault(uid, [])
    arr[:] = [t for t in arr if now - t < RATE_LIMIT_WINDOW]
    if len(arr) >= RATE_LIMIT_COUNT:
        return False
    arr.append(now)
    return True


M = {
    "choose": ("Выбери язык объяснений. Тема и эссе всегда на английском.",
               "İzah dilini seçin. Mövzu və esse həmişə ingilis dilində.",
               "Choose explanation language. Topic and essay are always in English."),
    "lang_set": ("Язык: {lang}. Пришли ТЕМУ эссе (вопрос) — текстом или фото.",
                 "Dil: {lang}. Essenin MÖVZUSUNU göndər — mətn və ya foto.",
                 "Language: {lang}. Send the TOPIC — text or photo."),
    "topic_ok": ("Тема принята. Пришли сам абзац (эссе) — текстом или фото. Минимум 100 слов.",
                 "Mövzu qəbul edildi. İndi abzası (essenı) göndər — mətn və ya foto. Min 100 söz.",
                 "Topic accepted. Send paragraph — text or photo. Min 100 words."),
    "too_short": ("Слишком коротко: {n} слов. Нужно минимум 70 (для полного балла 100).",
                  "Çox qısa: {n} söz. Min 70 (tam bal üçün 100) lazımdır.",
                  "Too short: {n} words. Min 70 (100 for full marks)."),
    "checking": ("Проверяю эссе…", "Esse yoxlanılır…", "Checking essay…"),
    "reading": ("Читаю изображение…", "Şəkil oxunur…", "Reading image…"),
    "err_ocr": ("Не удалось распознать текст. Пришли фото чётче или напечатай.",
                "Mətn tanınmadı. Daha aydın foto göndər və ya yaz.",
                "OCR failed. Send clearer photo or type text."),
    "err_ai": ("Ошибка AI: {e}", "AI xətası: {e}", "AI error: {e}"),
    "err_eval": ("Не удалось оценить эссе. Попробуй ещё раз чуть позже.",
                 "Essenı qiymətləndirmək alınmadı. Bir az sonra yenidən cəhd et.",
                 "Could not evaluate the essay. Please try again later."),
    "btn_more": ("➕ Ещё страница", "➕ Daha bir səhifə", "➕ Add a page"),
    "send_more": ("Пришли следующую часть эссе — фото или текстом.",
                  "Essenin növbəti hissəsini göndər — foto və ya mətn.",
                  "Send the next part of the essay — photo or text."),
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
    "st_concl": ("Вывод: {v}", "Nəticə: {v}", "Conclusion: {v}"),
    "str": ("Сильные стороны:", "Güclü tərəflər:", "Strengths:"),
    "prob": ("Проблемы:", "Problemlər:", "Problems:"),
    "adv": ("Что сделать:", "Nə etməli:", "Advice:"),
    "imp": ("Улучшенное 1-е предложение (EN):", "Yaxşılaşdırılmış 1-ci cümlə (EN):", "Improved first sentence (EN):"),
    "prog": ("📈 Прогресс: {f} → {l} (Δ{d:+.2f}, {p:+.1f}%), проверок: {c}",
             "📈 İrəliləyiş: {f} → {l} (Δ{d:+.2f}, {p:+.1f}%), yoxlama: {c}",
             "📈 Progress: {f} → {l} (Δ{d:+.2f}, {p:+.1f}%), checks: {c}"),
    "disc": ("⚠️ Тренировочный ориентир на основе проекта DİM 2027, не официальный балл.",
             "⚠️ DİM 2027 layihəsi əsasında təlim göstəricisi, rəsmi bal deyil.",
             "⚠️ Practice guide based on the DİM 2027 draft, not an official score."),
    "new": ("Новое эссе", "Yeni esse", "New essay"),
    "chg": ("Сменить язык", "Dili dəyiş", "Change language"),
    "don": ("❤️ Поддержать", "❤️ Dəstək", "❤️ Donate"),
    "new_topic": ("Пришли ТЕМУ нового эссе — текстом или фото.",
                  "Yeni essenin MÖVZUSUNU göndər — mətn və ya foto.",
                  "Send TOPIC — text or photo."),
    "choose_new": ("Выбери язык:", "Dili seç:", "Choose language:"),
    "don_none": ("Реквизиты пока не настроены.", "Rekvizitlər hələ yoxdur.", "Donation details not configured."),
    "don_thx": ("Спасибо за поддержку ❤️", "Dəstəyə təşəkkür ❤️", "Thank you ❤️"),
    "kap": ("Kapital Bank: {v}", "Kapital Bank: {v}", "Kapital Bank: {v}"),
    "abb": ("ABB Bank: {v}", "ABB Bank: {v}", "ABB Bank: {v}"),
    "st_title": ("📊 Статистика", "📊 Statistika", "📊 Statistics"),
    "st_u": ("Пользователей: {n}", "İstifadəçi: {n}", "Users: {n}"),
    "st_checks": ("Проверок: {n}", "Yoxlama: {n}", "Checks: {n}"),
    "st_p": ("С прогрессом: {n}", "İrəliləyişlə: {n}", "With progress: {n}"),
    "st_avg": ("Средний: {f} → {l} (Δ{d:+.2f}, {p:+.1f}%)",
               "Orta: {f} → {l} (Δ{d:+.2f}, {p:+.1f}%)",
               "Average: {f} → {l} (Δ{d:+.2f}, {p:+.1f}%)"),
    "st_up": ("Улучшили: {n}, ухудшили: {m}, без изм.: {k}",
              "Yaxşılaşdı: {n}, pisləşdi: {m}, dəyişmədi: {k}",
              "Improved: {n}, worsened: {m}, unchanged: {k}"),
    "no_admin": ("Только для админа. Твой ID: {uid}. Добавь его в Render -> Environment -> ADMIN_IDS",
                 "Yalnız admin üçün. Sənin ID-n: {uid}. Render -> Environment -> ADMIN_IDS əlavə et",
                 "Admin only. Your ID: {uid}. Add it in Render -> Environment -> ADMIN_IDS"),
    "menu_bottom": ("Меню внизу 👇", "Menyu aşağıdadır 👇", "Menu below 👇"),
    "debug_run": ("🔧 Проверяю Gemini и переменные…", "🔧 Gemini və dəyişənlər yoxlanılır…", "🔧 Checking Gemini and env…"),
    "debug_env": ("ENV: TOKEN={tok}, KEY={key} (len {klen}), ADMINS={adm}",
                  "ENV: TOKEN={tok}, KEY={key} (len {klen}), ADMINS={adm}",
                  "ENV: TOKEN={tok}, KEY={key} (len {klen}), ADMINS={adm}"),
    "debug_models": ("Модели: {m}", "Modellər: {m}", "Models: {m}"),
    "debug_text_ok": ("✅ Текст Gemini OK ({t}s): {r}", "✅ Mətn Gemini OK ({t}s): {r}", "✅ Text Gemini OK ({t}s): {r}"),
    "debug_img_ok": ("✅ Фото/мультимодал Gemini OK ({t}s): {r}", "✅ Foto/multimodal Gemini OK ({t}s): {r}", "✅ Image/multimodal Gemini OK ({t}s): {r}"),
    "debug_fail": ("❌ Ошибка Gemini: {e}", "❌ Gemini xətası: {e}", "❌ Gemini error: {e}"),
    "confirm_ocr": ("Я распознал текст:\n\n{text}\n\nВсё верно? Если нет — пришли фото чётче или напечатай текст.",
                    "Mətni belə tanıdım:\n\n{text}\n\nDüzdür? Yoxdursa — daha aydın foto göndər və ya mətni yaz.",
                    "I recognised this text:\n\n{text}\n\nIs it correct? If not — send a clearer photo or type the text."),
    "btn_yes": ("✅ Верно", "✅ Düzdür", "✅ Correct"),
    "btn_no": ("❌ Неверно", "❌ Düz deyil", "❌ Wrong"),
    "ocr_cancelled": ("Хорошо, пришли фото чётче или напечатай текст.",
                      "Yaxşı, daha aydın foto göndər və ya mətni yaz.",
                      "Okay, send a clearer photo or type the text."),
    "too_fast": ("Слишком часто. Подожди немного и попробуй снова.",
                 "Çox tez-tez. Bir az gözlə və yenidən cəhd et.",
                 "Too fast. Wait a little and try again."),
    "consent_text": (
        "⚠️ Важно (18+ / приватность)\n\n"
        "• Бот использует Google Gemini API. По условиям Google сервис предназначен для пользователей 18+.\n"
        "• На бесплатном тарифе Google может использовать отправленные тексты для улучшения моделей.\n"
        "• Не отправляй личные данные (адрес, телефон, паспорт, реальное имя).\n"
        "• Оценка — тренировочная, не официальный балл DİM.\n\n"
        "Нажимая «Понятно», ты подтверждаешь, что тебе 18+ или у тебя есть согласие родителей/опекуна, "
        "и соглашаешься с этими условиями.",
        "⚠️ Vacib (18+ / məxfilik)\n\n"
        "• Bot Google Gemini API-dən istifadə edir. Google şərtlərinə görə servis 18+ istifadəçilər üçündür.\n"
        "• Pulsuz tarifdə Google göndərilən mətnləri modelləri yaxşılaşdırmaq üçün istifadə edə bilər.\n"
        "• Şəxsi məlumat göndərmə (ünvan, telefon, pasport, əsl ad).\n"
        "• Qiymət təlim xarakteri daşıyır, rəsmi DİM balı deyil.\n\n"
        "«Anladım» düyməsini basmaqla 18+ olduğunu və ya valideynin razılığı olduğunu təsdiqləyirsən.",
        "⚠️ Important (18+ / privacy)\n\n"
        "• The bot uses Google Gemini API. Per Google terms, the service is for users 18+.\n"
        "• On the free tier, Google may use submitted texts to improve models.\n"
        "• Do not send personal data (address, phone, passport, real name).\n"
        "• The score is a practice guide, not an official DİM score.\n\n"
        "By pressing 'Got it', you confirm you are 18+ or have parental/guardian consent.",
    ),
    "consent_btn": ("✅ Понятно", "✅ Anladım", "✅ Got it"),
}


def t(_lang, key, **kw):
    s = M[key][LANG_IDX.get(_lang, 0)]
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


def confirm_kb(lang, kind="topic"):
    rows = [[
        InlineKeyboardButton(t(lang, "btn_yes"), callback_data="ocr_yes"),
        InlineKeyboardButton(t(lang, "btn_no"), callback_data="ocr_no"),
    ]]
    if kind != "topic":
        rows.append([InlineKeyboardButton(t(lang, "btn_more"), callback_data="ocr_more")])
    return InlineKeyboardMarkup(rows)


def consent_kb(lang="ru"):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(t(lang, "consent_btn"), callback_data="consent_ok"),
    ]])


def bottom_kb():
    return ReplyKeyboardMarkup(
        [[KeyboardButton("❤️ Поддержать / Dəstək / Donate")]],
        resize_keyboard=True,
    )


async def send_long(message, text, reply_markup=None):
    if not text:
        text = " "
    chunks = [text[i:i + 4000] for i in range(0, len(text), 4000)]
    for idx, chunk in enumerate(chunks):
        mk = reply_markup if idx == len(chunks) - 1 else None
        await message.reply_text(chunk, reply_markup=mk)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    await database.save_user(u.id, u.username, u.first_name)
    await database.clear_pending(u.id, "choose_lang", None)
    consent = await database.get_consent(u.id)
    if not consent:
        await update.message.reply_text(
            t("ru", "consent_text"),
            reply_markup=consent_kb("ru"),
        )
        return
    await update.message.reply_text(
        t("ru", "choose") + "\nChoose / Выбери / Seç:",
        reply_markup=lang_kb(),
    )
    await update.message.reply_text(t("ru", "menu_bottom"), reply_markup=bottom_kb())


async def cb_consent_ok(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    await database.set_consent(uid)
    await q.edit_message_text(
        t("ru", "choose") + "\nChoose / Выбери / Seç:",
        reply_markup=lang_kb(),
    )
    await context.bot.send_message(
        chat_id=q.message.chat.id,
        text=t("ru", "menu_bottom"),
        reply_markup=bottom_kb(),
    )


async def debug_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    lang = await database.get_language(uid)
    if uid not in ADMIN_IDS:
        await update.message.reply_text(t(lang, "no_admin", uid=uid))
        return
    await update.message.reply_text(t(lang, "debug_run"))

    env_msg = t(
        lang, "debug_env",
        tok="yes" if TOKEN else "NO",
        key="yes" if GEMINI_KEY else "NO",
        klen=len(GEMINI_KEY),
        adm=",".join(str(x) for x in ADMIN_IDS),
    )
    await update.message.reply_text(env_msg)

    if not ai:
        await update.message.reply_text(t(lang, "no_ai"))
        return

    def run_checks():
        out = []
        try:
            models = ai.list_models()
            out.append(("models", models[:5]))
        except Exception as e:
            out.append(("models", [f"list_models failed: {e}"]))
        try:
            t0 = time.time()
            r = ai.debug_text()
            out.append(("text_ok", round(time.time() - t0, 2), r[:100]))
        except Exception as e:
            out.append(("text_fail", f"{type(e).__name__}: {e}"[:500]))
        try:
            t0 = time.time()
            r = ai.debug_image()
            out.append(("img_ok", round(time.time() - t0, 2), r[:100]))
        except Exception as e:
            out.append(("img_fail", f"{type(e).__name__}: {e}"[:500]))
        return out

    results = await asyncio.to_thread(run_checks)
    for item in results:
        kind = item[0]
        if kind == "models":
            await update.message.reply_text(t(lang, "debug_models", m=", ".join(str(x) for x in item[1])))
        elif kind == "text_ok":
            await update.message.reply_text(t(lang, "debug_text_ok", t=item[1], r=item[2]))
        elif kind == "img_ok":
            await update.message.reply_text(t(lang, "debug_img_ok", t=item[1], r=item[2]))
        else:
            await update.message.reply_text(t(lang, "debug_fail", e=str(item[1])))


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    lang = await database.get_language(uid)
    if uid not in ADMIN_IDS:
        await update.message.reply_text(t(lang, "no_admin", uid=uid))
        return
    s = await database.get_admin_stats()
    recent = await database.get_recent_users(10)
    lines = [
        t(lang, "st_title"),
        t(lang, "st_u", n=s["users"]),
        t(lang, "st_checks", n=s["checks"]),
        t(lang, "st_p", n=s["with_progress"]),
        t(lang, "st_avg", f=s["avg_first"], l=s["avg_last"], d=s["avg_diff"], p=s["avg_pct"]),
        t(lang, "st_up", n=s["improved"], m=s["worsened"], k=s["stayed"]),
    ]
    for u in recent:
        uname = f"@{u['username']}" if u["username"] else (u["first_name"] or str(u["user_id"]))
        lines.append(f"• {uname} — {u['checks']}")
    await send_long(update.message, "\n".join(lines), main_kb(lang))


async def cb_lang(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    lang = q.data.replace("lang_", "")
    uid = q.from_user.id
    await database.set_language(uid, lang)
    await database.clear_pending(uid, "waiting_topic", None)
    await q.edit_message_text(
        t(lang, "lang_set", lang=LANG_LABELS[lang]),
        reply_markup=main_kb(lang),
    )


async def cb_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    lang = await database.get_language(uid)
    await database.clear_pending(uid, "waiting_topic", None)
    await q.message.reply_text(t(lang, "new_topic"), reply_markup=main_kb(lang))


async def cb_change(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    lang = await database.get_language(uid)
    await database.clear_pending(uid, "choose_lang", None)
    await q.message.reply_text(t(lang, "choose_new"), reply_markup=lang_kb())


async def show_donate(message, lang):
    parts = []
    if DON_K:
        parts.append(t(lang, "kap", v=DON_K))
    if DON_A:
        parts.append(t(lang, "abb", v=DON_A))
    text = (t(lang, "don_thx") + "\n\n" + "\n".join(parts)) if parts else t(lang, "don_none")
    await message.reply_text(text, reply_markup=main_kb(lang))


async def cb_donate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    lang = await database.get_language(q.from_user.id)
    await show_donate(q.message, lang)


async def download_file(context: ContextTypes.DEFAULT_TYPE, file_id: str) -> bytes:
    f = await context.bot.get_file(file_id)
    return bytes(await f.download_as_bytearray())


async def get_content(update, context, lang):
    msg = update.message
    if msg.text and msg.text.strip():
        return msg.text.strip(), False

    data, mime = None, None
    try:
        if msg.photo:
            data = await download_file(context, msg.photo[-1].file_id)
            mime = "image/jpeg"
        elif msg.document and msg.document.mime_type and msg.document.mime_type.startswith("image/"):
            data = await download_file(context, msg.document.file_id)
            mime = msg.document.mime_type
    except Exception:
        logger.exception("Download failed")
        await update.message.reply_text(t(lang, "err_ocr"), reply_markup=main_kb(lang))
        return None, False
    if not data:
        await update.message.reply_text(t(lang, "send_media"), reply_markup=main_kb(lang))
        return None, False
    if not ai:
        await update.message.reply_text(t(lang, "no_ai"), reply_markup=main_kb(lang))
        return None, False
    await update.message.reply_text(t(lang, "reading"), reply_markup=main_kb(lang))
    try:
        text = await asyncio.to_thread(ocr_image, ai, data, mime)
    except Exception as e:
        logger.exception("OCR failed")
        err = f"{type(e).__name__}: {e}"[:400]
        await update.message.reply_text(t(lang, "err_ocr"), reply_markup=main_kb(lang))
        if update.effective_user.id in ADMIN_IDS:
            await update.message.reply_text(t(lang, "err_ai", e=err), reply_markup=main_kb(lang))
        return None, False
    if not text:
        await update.message.reply_text(t(lang, "err_ocr"), reply_markup=main_kb(lang))
        return None, False
    return text, True


async def evaluate_and_reply(message, uid, lang, topic, essay, wc, send_checking=True):
    if not ai:
        await message.reply_text(t(lang, "no_ai"), reply_markup=main_kb(lang))
        return False
    if send_checking:
        await message.reply_text(t(lang, "checking"), reply_markup=main_kb(lang))
    try:
        raw, model_used = await asyncio.to_thread(
            evaluate_essay, ai, topic or "", essay, LANG_LABELS.get(lang, "ru"), wc
        )
    except Exception as e:
        logger.exception("Eval failed")
        err = f"{type(e).__name__}: {e}"[:400]
        await message.reply_text(t(lang, "err_eval"), reply_markup=main_kb(lang))
        if uid in ADMIN_IDS:
            await message.reply_text(t(lang, "err_ai", e=err), reply_markup=main_kb(lang))
        return False

    scores = apply_cascade(raw, wc)
    await database.save_submission(uid, topic or "", essay, scores, wc, model_used)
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
        t(lang, "st_concl", v="✅" if st.get("concluding_sentence") else "❌"),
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
    await send_long(message, "\n".join(lines), main_kb(lang))
    await database.clear_pending(uid, "waiting_topic", None)
    return True


async def cb_ocr_yes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    async with get_lock(uid):
        lang = await database.get_language(uid)
        state, topic, pending_text, pending_kind = await database.get_confirm_data(uid)
        if state != "confirm_ocr" or not pending_text:
            return  # repeated or outdated button press
        if pending_kind == "topic":
            await database.clear_pending(uid, "waiting_essay", pending_text)
            await q.edit_message_text(t(lang, "topic_ok"), reply_markup=main_kb(lang))
            return
        wc = len(pending_text.split())
        if wc < 70:
            # keep the text so that another page can still be added
            await q.message.reply_text(t(lang, "too_short", n=wc), reply_markup=confirm_kb(lang, "essay"))
            return
        await q.edit_message_text(t(lang, "checking"), reply_markup=main_kb(lang))
        ok = await evaluate_and_reply(q.message, uid, lang, topic or "", pending_text, wc, send_checking=False)
        if not ok:
            # the recognised text is still stored: offer a retry
            await q.message.reply_text(
                t(lang, "confirm_ocr", text=pending_text)[:4000],
                reply_markup=confirm_kb(lang, "essay"),
            )


async def cb_ocr_more(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    async with get_lock(uid):
        lang = await database.get_language(uid)
        state, topic, pending_text, pending_kind = await database.get_confirm_data(uid)
        if state != "confirm_ocr" or not pending_text or pending_kind == "topic":
            return
        await database.set_pending(uid, "essay_more", pending_text)
        await q.message.reply_text(t(lang, "send_more"), reply_markup=main_kb(lang))


async def cb_ocr_no(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    async with get_lock(uid):
        lang = await database.get_language(uid)
        state, topic, pending_text, pending_kind = await database.get_confirm_data(uid)
        if state != "confirm_ocr":
            return
        if pending_kind != "topic":
            await database.clear_pending(uid, "waiting_essay", topic)
        else:
            await database.clear_pending(uid, "waiting_topic", None)
        await q.edit_message_text(t(lang, "ocr_cancelled"), reply_markup=main_kb(lang))


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return

    uid = update.effective_user.id
    async with get_lock(uid):
        lang = await database.get_language(uid)
        if not check_rate(uid):
            await update.message.reply_text(t(lang, "too_fast"), reply_markup=main_kb(lang))
            return

        consent = await database.get_consent(uid)
        if not consent:
            await update.message.reply_text(
                t(lang, "consent_text"),
                reply_markup=consent_kb(lang),
            )
            return

        txt = (update.message.text or "").strip()

        if txt == "❤️ Поддержать / Dəstək / Donate":
            await show_donate(update.message, lang)
            return

        state, topic = await database.get_state(uid)

        previous, adding, kind = "", False, None
        if state == "confirm_ocr":
            _, _, pending_text, pending_kind = await database.get_confirm_data(uid)
            kind = "topic" if pending_kind == "topic" else "essay"
            state = "waiting_topic" if kind == "topic" else "waiting_essay"
            group = update.message.media_group_id
            # "Add a page" was pressed, or this is the next photo of the same album
            adding = pending_kind == "essay_more" or bool(
                kind == "essay" and group and group == context.user_data.get("group"))
            if adding:
                previous = pending_text or ""

        if state == "choose_lang" or not state:
            await update.message.reply_text(t(lang, "choose"), reply_markup=lang_kb())
            return

        text, from_ocr = await get_content(update, context, lang)
        if not text:
            return

        if adding:
            text = f"{previous}\n{text}"
        elif kind and not from_ocr:
            # typed text replaces the unconfirmed photo
            await database.clear_pending(uid, state, topic)

        if from_ocr or adding:
            kind = "topic" if state == "waiting_topic" else "essay"
            context.user_data["group"] = update.message.media_group_id
            await database.set_pending(uid, kind, text)
            await send_long(
                update.message,
                t(lang, "confirm_ocr", text=text),
                confirm_kb(lang, kind),
            )
            return

        if state == "waiting_topic":
            await database.set_state(uid, "waiting_essay", text)
            await update.message.reply_text(t(lang, "topic_ok"), reply_markup=main_kb(lang))
            return

        wc = len(text.split())
        if wc < 70:
            await update.message.reply_text(t(lang, "too_short", n=wc), reply_markup=main_kb(lang))
            return
        if not ai:
            await update.message.reply_text(t(lang, "no_ai"), reply_markup=main_kb(lang))
            return
        await evaluate_and_reply(update.message, uid, lang, topic or "", text, wc, send_checking=True)


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"OK"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", "2")
        self.send_header("Connection", "close")
        self.end_headers()

    def log_message(self, *a):
        pass


def run_health():
    port = int(os.environ.get("PORT", "10000"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Health)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    logger.info("Health on port %s (GET / and /ping return OK)", port)


async def error_handler(update, context):
    logger.error("Unhandled exception", exc_info=context.error)
    try:
        if update and getattr(update, "effective_chat", None):
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text="Произошла ошибка. Попробуй позже.",
            )
    except Exception:
        logger.exception("Failed to send error message")


def main():
    if not TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN not set")
    if not GEMINI_KEY:
        logger.warning("GEMINI_API_KEY not set")
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(database.init_db())
    run_health()

    app = Application.builder().token(TOKEN).concurrent_updates(True).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("debug", debug_cmd))
    app.add_handler(CallbackQueryHandler(cb_consent_ok, pattern="^consent_ok$"))
    app.add_handler(CallbackQueryHandler(cb_lang, pattern="^lang_"))
    app.add_handler(CallbackQueryHandler(cb_new, pattern="^new_essay$"))
    app.add_handler(CallbackQueryHandler(cb_change, pattern="^change_lang$"))
    app.add_handler(CallbackQueryHandler(cb_donate, pattern="^donate$"))
    app.add_handler(CallbackQueryHandler(cb_ocr_yes, pattern="^ocr_yes$"))
    app.add_handler(CallbackQueryHandler(cb_ocr_more, pattern="^ocr_more$"))
    app.add_handler(CallbackQueryHandler(cb_ocr_no, pattern="^ocr_no$"))
    app.add_handler(MessageHandler(
        filters.UpdateType.MESSAGE & (
            (filters.TEXT & ~filters.COMMAND) | filters.PHOTO | filters.Document.IMAGE
        ),
        on_message,
    ))
    app.add_error_handler(error_handler)
    logger.info("Bot started")
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
