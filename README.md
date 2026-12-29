# DİM Essay Bot

A Telegram bot that checks a single paragraph (minimum 100 words) according to the draft DİM 2027 English graduation exam criteria (practice guide, not official). Accepts text and photos, explains results in the user's language, tracks progress and metrics.

---

## What the bot does

- Accepts the topic and the essay as text or as a photo (including handwritten text).
- Scores by official DİM criteria: A (0–1), B (0–2), C (0–1), D (0–1), total out of 5.
- Cascade rules are enforced in code: A=0 → total 0; B=0 → C and D not assessed; <70 words → A=0.
- Explanations in the user's chosen language (Azərbaycan dili / Русский / English). Topic and essay are always in English.
- Stores submission history in SQLite. Shows progress: first score, last score, difference, % improvement.
- Admin command `/stats` (only for IDs in `ADMIN_IDS`) — summary of all users.
- Donate button with card details from environment variables (Kapital Bank and ABB).

---

## 1. Get your keys

### Telegram bot token

1. Open Telegram → find **@BotFather** (with a blue checkmark).
2. Press **Start**.
3. Send `/newbot`.
4. Choose a name (e.g. `DIM Essay Checker`).
5. Choose a username ending in `bot` (e.g. `dim_essay_check_bot`).
6. Copy the token like `123456789:ABCdef...` — this is your `TELEGRAM_TOKEN`.

### Gemini API key (free)

1. Go to https://aistudio.google.com/api-keys
2. Sign in with your Google account.
3. Click **Create API key**.
4. Copy the key — this is your `GEMINI_API_KEY`.

> Gemini free tier: ~15 requests per minute and ~1500 per day. More than enough for a classroom.

### Your Telegram ID (for `/stats`)

1. Message **@userinfobot** on Telegram.
2. It returns a number (e.g. `123456789`). This is your `ADMIN_IDS`.

If you want several admins, list IDs separated by commas:
`ADMIN_IDS=123456789,987654321`

---

## 2. Upload files to GitHub

Create a repository at https://github.com/new (type **Public**) and upload all files to the root:

- `essay_bot.py`
- `database.py`
- `ai_service.py`
- `requirements.txt`
- `.python-version`
- `.gitignore`
- `.env.example`
- `render.yaml`
- `README.md`

**Do NOT upload `.env`!** Keys and tokens live only in Render environment variables.

### How to upload via the GitHub website

1. On the repository page click **Add file → Create new file**.
2. Type the exact filename (e.g. `essay_bot.py`).
3. Paste the file content.
4. Click **Commit new file**.
5. Repeat for each file.

### Note for Windows users

Files starting with a dot (`.env`, `.gitignore`, `.python-version`) may lose the dot when downloaded. If on your computer they are named `env`, `gitignore`, `python-version` — rename them back by adding the dot at the start. On GitHub the filename **must** start with a dot.

---

## 3. Deploy on Render

1. Sign up at https://render.com (GitHub login is easiest).
2. Click **New + → Web Service**.
3. Connect your repository.
4. Fill in:
   - **Name:** `dim-essay-bot`
   - **Runtime:** Python 3
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python essay_bot.py`
   - **Instance Type:** Free
5. Scroll to **Environment Variables** and add one by one:

   | Key | Value |
   |---|---|
   | `TELEGRAM_TOKEN` | token from BotFather |
   | `GEMINI_API_KEY` | key from Google AI Studio |
   | `ADMIN_IDS` | your ID from @userinfobot |
   | `DONATE_KAPITAL` | Kapital Bank card number (can be empty) |
   | `DONATE_ABB` | ABB card number (can be empty) |

6. Click **Create Web Service**.
7. Render starts building and launching the bot. Watch the **Logs** tab — you should see `Bot started`.

> If `DONATE_KAPITAL` and `DONATE_ABB` are empty, the Donate button just says "not configured" — the bot does not break.

---

## 4. Keep Render awake (free)

Render Free sleeps after 15 minutes of inactivity. Use a free cron pinger.

1. Sign up at https://cron-job.org.
2. Click **Create cronjob**.
3. Fill in:
   - **Title:** `Keep Render Awake`
   - **URL:** your Render service URL (e.g. `https://dim-essay-bot.onrender.com`)
   - **Schedule:** Every 10 minutes
4. Click **Create**.

Now cron-job.org pings the bot every 10 minutes and it stays awake.

---

## 5. Verify that everything works

1. Open your bot in Telegram, press **Start**.
2. Choose the explanation language.
3. Send the topic (text or photo).
4. Send the essay (text or photo).
5. Receive the score and feedback.
6. Below the result press **«Поддержать»** — you will see card details (if set) or a "not configured" message.
7. Send `/stats` — you will see statistics (only if your ID is in `ADMIN_IDS`).

---

## 6. Where to see errors (logs)

Open Render → your service → **Logs** tab. All messages and error tracebacks appear there. If something is broken, open Logs first and copy the last 10–20 lines.

---

## 7. Important: only one instance may run

If two bot instances run at the same time (for example, locally on your computer AND on Render, or two Render services), Telegram returns:

## 8. Age 18+ and privacy

- The bot uses Google Gemini API. Per Google's terms, the service is intended for users 18+.
- On the free Gemini tier, submitted texts may be used by Google to improve its models.
- Users should not send personal data (address, phone, passport, real name).
- The bot asks for confirmation (18+ or parental consent) on the first `/start`.
- Scores are a practice guide based on the DİM 2027 draft criteria, not an official DİM score.
