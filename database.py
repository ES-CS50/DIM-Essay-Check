import aiosqlite

DB_PATH = "essay_bot.db"


async def init_db():
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                language TEXT DEFAULT 'ru',
                state TEXT DEFAULT 'choose_lang',
                current_topic TEXT,
                pending_kind TEXT,
                pending_text TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur = await db.execute("PRAGMA table_info(users)")
        cols = {r[1] for r in await cur.fetchall()}
        for col, ddl in (
            ("state", "ALTER TABLE users ADD COLUMN state TEXT DEFAULT 'choose_lang'"),
            ("current_topic", "ALTER TABLE users ADD COLUMN current_topic TEXT"),
            ("pending_kind", "ALTER TABLE users ADD COLUMN pending_kind TEXT"),
            ("pending_text", "ALTER TABLE users ADD COLUMN pending_text TEXT"),
        ):
            if col not in cols:
                await db.execute(ddl)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                topic TEXT,
                essay TEXT,
                score_total REAL,
                score_a REAL,
                score_b REAL,
                score_c REAL,
                score_d REAL,
                word_count INTEGER,
                model_used TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cur = await db.execute("PRAGMA table_info(submissions)")
        scols = {r[1] for r in await cur.fetchall()}
        if "model_used" not in scols:
            await db.execute("ALTER TABLE submissions ADD COLUMN model_used TEXT")
        await db.commit()


async def save_user(user_id, username, first_name):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("""
            INSERT INTO users (user_id, username, first_name, state)
            VALUES (?, ?, ?, 'choose_lang')
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name
        """, (user_id, username, first_name))
        await db.commit()


async def set_language(user_id, lang):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("""
            INSERT INTO users (user_id, language)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET language = excluded.language
        """, (user_id, lang))
        await db.commit()


async def get_language(user_id):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cur = await db.execute("SELECT language FROM users WHERE user_id=?", (user_id,))
        r = await cur.fetchone()
        return r[0] if r and r[0] else "ru"


async def get_state(user_id):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cur = await db.execute("SELECT state, current_topic FROM users WHERE user_id=?", (user_id,))
        r = await cur.fetchone()
        if not r:
            return "choose_lang", None
        return (r[0] or "choose_lang"), r[1]


async def set_state(user_id, state, topic):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("""
            INSERT INTO users (user_id, state, current_topic)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                state = excluded.state,
                current_topic = excluded.current_topic
        """, (user_id, state, topic))
        await db.commit()


async def get_confirm_data(user_id):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cur = await db.execute(
            "SELECT state, current_topic, pending_text, pending_kind FROM users WHERE user_id=?",
            (user_id,)
        )
        r = await cur.fetchone()
        if not r:
            return "choose_lang", None, None, None
        return (r[0] or "choose_lang"), r[1], r[2], r[3]


async def set_pending(user_id, kind, text):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("""
            INSERT INTO users (user_id, state, pending_kind, pending_text)
            VALUES (?, 'confirm_ocr', ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                state = 'confirm_ocr',
                pending_kind = excluded.pending_kind,
                pending_text = excluded.pending_text
        """, (user_id, kind, text))
        await db.commit()


async def clear_pending(user_id, state, topic):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("""
            INSERT INTO users (user_id, state, current_topic, pending_kind, pending_text)
            VALUES (?, ?, ?, NULL, NULL)
            ON CONFLICT(user_id) DO UPDATE SET
                state = excluded.state,
                current_topic = excluded.current_topic,
                pending_kind = NULL,
                pending_text = NULL
        """, (user_id, state, topic))
        await db.commit()


async def save_submission(user_id, topic, essay, scores, word_count, model_used=None):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        await db.execute("""
            INSERT INTO submissions
            (user_id, topic, essay, score_total, score_a, score_b, score_c, score_d, word_count, model_used)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id, topic, essay,
            scores["total"], scores["a"], scores["b"], scores["c"], scores["d"],
            word_count, model_used
        ))
        await db.commit()


async def get_user_metrics(user_id):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cur = await db.execute(
            "SELECT score_total FROM submissions WHERE user_id=? ORDER BY id ASC",
            (user_id,)
        )
        rows = await cur.fetchall()
        if not rows:
            return None
        first = float(rows[0][0])
        last = float(rows[-1][0])
        diff = round(last - first, 2)
        pct = round(diff / first * 100, 1) if first > 0 else 0.0
        return {"first": first, "last": last, "diff": diff, "percent": pct, "count": len(rows)}


async def get_admin_stats():
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cur = await db.execute("SELECT COUNT(*) FROM users")
        users = (await cur.fetchone())[0]
        cur = await db.execute("SELECT COUNT(*) FROM submissions")
        checks = (await cur.fetchone())[0]
        cur = await db.execute("SELECT user_id, score_total FROM submissions ORDER BY user_id, id")
        rows = await cur.fetchall()

    firsts, lasts, counts = {}, {}, {}
    for uid, sc in rows:
        sc = float(sc)
        if uid not in firsts:
            firsts[uid] = sc
        lasts[uid] = sc
        counts[uid] = counts.get(uid, 0) + 1

    imps = []
    for uid in firsts:
        if counts[uid] >= 2:
            diff = lasts[uid] - firsts[uid]
            pct = diff / firsts[uid] * 100 if firsts[uid] > 0 else 0
            imps.append((firsts[uid], lasts[uid], round(diff, 2), round(pct, 1)))

    def avg(idx):
        return round(sum(x[idx] for x in imps) / len(imps), 2) if imps else 0

    return {
        "users": users,
        "checks": checks,
        "with_progress": len(imps),
        "avg_first": avg(0),
        "avg_last": avg(1),
        "avg_diff": avg(2),
        "avg_pct": avg(3),
        "improved": sum(1 for x in imps if x[2] > 0),
        "worsened": sum(1 for x in imps if x[2] < 0),
        "stayed": sum(1 for x in imps if x[2] == 0),
    }


async def get_recent_users(limit=10):
    async with aiosqlite.connect(DB_PATH, timeout=30) as db:
        cur = await db.execute("""
            SELECT u.user_id, u.username, u.first_name,
                   (SELECT COUNT(*) FROM submissions s WHERE s.user_id=u.user_id)
            FROM users u ORDER BY u.created_at DESC LIMIT ?
        """, (limit,))
        rows = await cur.fetchall()
    return [{"user_id": r[0], "username": r[1], "first_name": r[2], "checks": r[3]} for r in rows]
