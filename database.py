import aiosqlite

DB_PATH = "essay_bot.db"


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                language TEXT DEFAULT 'ru',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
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
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            )
        """)
        await db.commit()


async def save_user(user_id: int, username: str | None, first_name: str | None):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO users (user_id, username, first_name)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name
        """, (user_id, username, first_name))
        await db.commit()


async def set_language(user_id: int, language: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET language = ? WHERE user_id = ?", (language, user_id))
        await db.commit()


async def get_language(user_id: int) -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT language FROM users WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
        return row[0] if row else "ru"


async def save_submission(user_id: int, topic: str, essay: str, scores: dict, word_count: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO submissions
            (user_id, topic, essay, score_total, score_a, score_b, score_c, score_d, word_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id, topic, essay,
            scores["total"], scores["a"], scores["b"], scores["c"], scores["d"],
            word_count
        ))
        await db.commit()


async def get_user_metrics(user_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT score_total FROM submissions WHERE user_id = ? ORDER BY id ASC",
            (user_id,)
        )
        rows = await cursor.fetchall()
        if not rows:
            return None
        first = rows[0][0]
        last = rows[-1][0]
        diff = round(last - first, 2)
        percent = round((diff / first * 100), 1) if first > 0 else 0.0
        return {
            "first": first, "last": last, "diff": diff,
            "percent": percent, "count": len(rows),
        }


async def get_admin_stats() -> dict:
    """Полная сводка по всем пользователям — для команды /stats."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT COUNT(*) FROM users")
        total_users = (await cursor.fetchone())[0]

        cursor = await db.execute("SELECT COUNT(*) FROM submissions")
        total_checks = (await cursor.fetchone())[0]

        cursor = await db.execute("""
            SELECT user_id, score_total FROM submissions ORDER BY user_id, id
        """)
        rows = await cursor.fetchall()

        firsts, lasts, counts = {}, {}, {}
        for user_id, score in rows:
            if user_id not in firsts:
                firsts[user_id] = score
            lasts[user_id] = score
            counts[user_id] = counts.get(user_id, 0) + 1

        improvements = []
        for uid in firsts:
            if counts[uid] >= 2:
                diff = lasts[uid] - firsts[uid]
                pct = (diff / firsts[uid] * 100) if firsts[uid] > 0 else 0
                improvements.append({
                    "first": firsts[uid], "last": lasts[uid],
                    "diff": round(diff, 2), "pct": round(pct, 1),
                    "checks": counts[uid],
                })

        avg_first = round(sum(i["first"] for i in improvements) / len(improvements), 2) if improvements else 0
        avg_last = round(sum(i["last"] for i in improvements) / len(improvements), 2) if improvements else 0
        avg_diff = round(sum(i["diff"] for i in improvements) / len(improvements), 2) if improvements else 0
        avg_pct = round(sum(i["pct"] for i in improvements) / len(improvements), 1) if improvements else 0

        return {
            "total_users": total_users,
            "total_checks": total_checks,
            "active_with_progress": len(improvements),
            "avg_first": avg_first,
            "avg_last": avg_last,
            "avg_diff": avg_diff,
            "avg_pct": avg_pct,
            "improved": sum(1 for i in improvements if i["diff"] > 0),
            "worsened": sum(1 for i in improvements if i["diff"] < 0),
            "stayed": sum(1 for i in improvements if i["diff"] == 0),
        }


async def get_recent_users(limit: int = 10) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT u.user_id, u.username, u.first_name,
                   (SELECT COUNT(*) FROM submissions s WHERE s.user_id = u.user_id) as checks
            FROM users u
            ORDER BY u.created_at DESC
            LIMIT ?
        """, (limit,))
        rows = await cursor.fetchall()
        return [
            {"user_id": r[0], "username": r[1], "first_name": r[2], "checks": r[3]}
            for r in rows
        ]
