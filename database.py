from __future__ import annotations

import asyncio
import asyncpg

pool: asyncpg.Pool | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
 id BIGSERIAL PRIMARY KEY,
 guild_id BIGINT NOT NULL,
 user_id BIGINT NOT NULL,
 username TEXT NOT NULL,
 channel_id BIGINT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_messages_period ON messages(guild_id, created_at, user_id);

CREATE TABLE IF NOT EXISTS voice_sessions (
 id BIGSERIAL PRIMARY KEY,
 guild_id BIGINT NOT NULL,
 user_id BIGINT NOT NULL,
 channel_id BIGINT NOT NULL,
 started_at TIMESTAMPTZ NOT NULL,
 ended_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_voice_period ON voice_sessions(guild_id, started_at, user_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_voice_open ON voice_sessions(guild_id, user_id) WHERE ended_at IS NULL;

CREATE TABLE IF NOT EXISTS shifts (
 id BIGSERIAL PRIMARY KEY,
 guild_id BIGINT NOT NULL,
 user_id BIGINT NOT NULL,
 started_at TIMESTAMPTZ NOT NULL,
 ended_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_shifts_period ON shifts(guild_id, started_at, user_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_shifts_open ON shifts(guild_id, user_id) WHERE ended_at IS NULL;

CREATE TABLE IF NOT EXISTS warnings (
 id BIGSERIAL PRIMARY KEY,
 guild_id BIGINT NOT NULL,
 user_id BIGINT NOT NULL,
 moderator_id BIGINT NOT NULL,
 reason TEXT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
 is_active BOOLEAN NOT NULL DEFAULT TRUE,
 removed_at TIMESTAMPTZ,
 removed_by BIGINT
);
CREATE INDEX IF NOT EXISTS idx_warnings_staff ON warnings(guild_id, user_id, is_active, created_at DESC);

CREATE TABLE IF NOT EXISTS staff_logs (
 id BIGSERIAL PRIMARY KEY,
 guild_id BIGINT NOT NULL,
 actor_id BIGINT NOT NULL,
 target_id BIGINT,
 action TEXT NOT NULL,
 details TEXT,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_staff_logs_period ON staff_logs(guild_id, created_at DESC);

CREATE TABLE IF NOT EXISTS activity_events (
 id BIGSERIAL PRIMARY KEY,
 guild_id BIGINT NOT NULL,
 user_id BIGINT NOT NULL,
 event_type TEXT NOT NULL,
 channel_id BIGINT,
 details TEXT,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_activity_last ON activity_events(guild_id, user_id, created_at DESC);
"""


async def connect(dsn: str) -> None:
    global pool
    last_error = None
    for attempt in range(1, 21):
        try:
            pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=10, command_timeout=30)
            async with pool.acquire() as connection:
                await connection.execute(SCHEMA)
            print("PostgreSQL подключён, таблицы проверены.")
            return
        except Exception as exc:
            last_error = exc
            if pool is not None:
                await pool.close()
                pool = None
            if attempt == 20:
                break
            print(f"Ожидание PostgreSQL: попытка {attempt}/20")
            await asyncio.sleep(min(attempt * 2, 8))
    raise RuntimeError("PostgreSQL недоступен. Проверьте DATABASE_URL и Docker.") from last_error


async def close() -> None:
    global pool
    if pool is not None:
        await pool.close()
        pool = None


async def execute(query: str, *args):
    if pool is None:
        raise RuntimeError("База данных не подключена.")
    async with pool.acquire() as connection:
        return await connection.execute(query, *args)


async def fetch(query: str, *args):
    if pool is None:
        raise RuntimeError("База данных не подключена.")
    async with pool.acquire() as connection:
        return await connection.fetch(query, *args)


async def fetchrow(query: str, *args):
    if pool is None:
        raise RuntimeError("База данных не подключена.")
    async with pool.acquire() as connection:
        return await connection.fetchrow(query, *args)
