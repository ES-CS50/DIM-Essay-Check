import os
import asyncpg

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

_pool = None


async def get_pool():
    global _pool
    if _pool is None:
        if not DATABASE_URL:
            raise RuntimeError("DATABASE_URL is not set")
        _pool = await asyncpg.create_pool(
            DATABASE_URL,
            min_size=1,
            max_size=5,
            command_timeout=30,
        )
    return _pool


async def init_db():
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                language TEXT DEFAULT 'ru',
                state TEXT DEFAULT 'choose_lang',
                current_topic TEXT,
                pending_kind TEXT,
                pending_text TEXT,
                consent_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await conn.execute("""
            ALTER TABLE users ADD COLUMN IF NOT EXISTS consent_at TIMESTAMP
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS submissions (
                id SERIAL PRIMARY KEY,
                user_id BIGINT,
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


async def save_user(user_id, username, first_name):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO users (user_id, username, first_name, state)
            VALUES ($1, $2, $3, 'choose_lang')
            ON CONFLICT (user_id) DO UPDATE SET
                username = EXCLUDED.username,
                first_name = EXCLUDED.first_name
        """, user_id, username, first_name)


async def set_consent(user_id):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO users (user_id, consent_at)
            VALUES ($1, NOW())
            ON CONFLICT (user_id) DO UPDATE SET consent_at = COALESCE(users.consent_at, NOW())
        """, user_id)


async def get_consent(user_id):
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT consent_at FROM users WHERE user_id = $1", user_id
        )
        return row["consent_at"] if row else None


async def set_language(user_id, lang):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO users (user_id, language)
            VALUES ($1, $2)
            ON CONFLICT (user_id) DO UPDATE SET language = EXCLUDED.language
        """, user_id, lang)


async def get_language(user_id):
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT language FROM users WHERE user_id = $1", user_id
        )
        return row["language"] if row and row["language"] else "ru"


async def get_state(user_id):
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, current_topic FROM users WHERE user_id = $1", user_id
        )
        if not row:
            return "choose_lang", None
        return (row["state"] or "choose_lang"), row["current_topic"]


async def set_state(user_id, state, topic):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO users (user_id, state, current_topic)
            VALUES ($1, $2, $3)
            ON CONFLICT (user_id) DO UPDATE SET
                state = EXCLUDED.state,
                current_topic = EXCLUDED.current_topic
        """, user_id, state, topic)


async def get_confirm_data(user_id):
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT state, current_topic, pending_text, pending_kind FROM users WHERE user_id = $1",
            user_id,
        )
        if not row:
            return "choose_lang", None, None, None
        return (
            row["state"] or "choose_lang",
            row["current_topic"],
            row["pending_text"],
            row["pending_kind"],
        )


async def set_pending(user_id, kind, text):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO users (user_id, state, pending_kind, pending_text)
            VALUES ($1, 'confirm_ocr', $2, $3)
            ON CONFLICT (user_id) DO UPDATE SET
                state = 'confirm_ocr',
                pending_kind = EXCLUDED.pending_kind,
                pending_text = EXCLUDED.pending_text
        """, user_id, kind, text)


async def clear_pending(user_id, state, topic):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO users (user_id, state, current_topic, pending_kind, pending_text)
            VALUES ($1, $2, $3, NULL, NULL)
            ON CONFLICT (user_id) DO UPDATE SET
                state = EXCLUDED.state,
                current_topic = EXCLUDED.current_topic,
                pending_kind = NULL,
                pending_text = NULL
        """, user_id, state, topic)


async def save_submission(user_id, topic, essay, scores, word_count, model_used=None):
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO submissions
            (user_id, topic, essay, score_total, score_a, score_b, score_c, score_d, word_count, model_used)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
        """, user_id, topic, essay,
            scores["total"], scores["a"], scores["b"], scores["c"], scores["d"],
            word_count, model_used)


async def get_user_metrics(user_id):
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT score_total FROM submissions WHERE user_id = $1 ORDER BY id ASC",
            user_id,
        )
        if not rows:
            return None
        first = float(rows[0]["score_total"])
        last = float(rows[-1]["score_total"])
        diff = round(last - first, 2)
        pct = round(diff / first * 100, 1) if first > 0 else 0.0
        return {"first": first, "last": last, "diff": diff, "percent": pct, "count": len(rows)}


async def get_admin_stats():
    pool = await get_pool()
    async with pool.acquire() as conn:
        users = await conn.fetchval("SELECT COUNT(*) FROM users")
        checks = await conn.fetchval("SELECT COUNT(*) FROM submissions")
        rows = await conn.fetch(
            "SELECT user_id, score_total FROM submissions ORDER BY user_id, id"
        )

    firsts, lasts, counts = {}, {}, {}
    for r in rows:
        uid = r["user_id"]
        sc = float(r["score_total"])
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
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT u.user_id, u.username, u.first_name,
                   (SELECT COUNT(*) FROM submissions s WHERE s.user_id = u.user_id) AS checks
            FROM users u ORDER BY u.created_at DESC LIMIT $1
        """, limit)
    return [
        {"user_id": r["user_id"], "username": r["username"],
         "first_name": r["first_name"], "checks": r["checks"]}
        for r in rows
    ]
