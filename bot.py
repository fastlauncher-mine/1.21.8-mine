from __future__ import annotations

import traceback
from datetime import datetime, timedelta, timezone

import asyncpg
import discord
from discord import app_commands
from discord.ext import commands

import config
import database

intents = discord.Intents.default()
intents.guild_messages = True
intents.voice_states = True


def is_staff(member: discord.Member) -> bool:
    return any(role.id in config.STAFF_ROLE_IDS for role in member.roles)


def card(title: str, description: str = "", color: discord.Color = discord.Color.blurple()):
    result = discord.Embed(title=title, description=description, color=color, timestamp=datetime.now(timezone.utc))
    result.set_footer(text="Staff Activity Bot")
    return result


def fmt_duration(seconds: int | float) -> str:
    total = max(0, int(seconds))
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days} д. {hours} ч. {minutes} мин."
    if hours:
        return f"{hours} ч. {minutes} мин."
    return f"{minutes} мин."


def fmt_date(value: datetime | None) -> str:
    return value.astimezone(config.TIMEZONE).strftime("%d.%m.%Y %H:%M") if value else "—"


async def add_activity(guild_id: int, user_id: int, kind: str, channel_id: int | None = None, details: str = ""):
    await database.execute(
        """
        INSERT INTO activity_events (guild_id, user_id, event_type, channel_id, details)
        VALUES ($1, $2, $3, $4, $5)
        """,
        guild_id, user_id, kind, channel_id, details[:500],
    )


async def add_log(guild_id: int, actor_id: int, action: str, details: str = "", target_id: int | None = None):
    await database.execute(
        """
        INSERT INTO staff_logs (guild_id, actor_id, target_id, action, details)
        VALUES ($1, $2, $3, $4, $5)
        """,
        guild_id, actor_id, target_id, action, details[:1500],
    )


async def sum_time(table: str, guild_id: int, user_id: int, since: datetime) -> int:
    if table not in {"voice_sessions", "shifts"}:
        raise ValueError("Unsupported table")
    row = await database.fetchrow(
        f"""
        SELECT COALESCE(SUM(EXTRACT(EPOCH FROM (
            LEAST(COALESCE(ended_at, NOW()), NOW()) - GREATEST(started_at, $3)
        ))), 0) AS seconds
        FROM {table}
        WHERE guild_id = $1 AND user_id = $2
          AND started_at < NOW() AND COALESCE(ended_at, NOW()) > $3
        """,
        guild_id, user_id, since,
    )
    return int(row["seconds"] or 0)


class StaffBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)
        self.voice_reconciled = False

    async def setup_hook(self):
        await database.connect(config.DATABASE_URL)
        guild = discord.Object(id=config.GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        synced = await self.tree.sync(guild=guild)
        print(f"Slash-команд синхронизировано: {len(synced)}")

    async def close(self):
        await database.close()
        await super().close()


bot = StaffBot()


@bot.event
async def on_ready():
    print(f"Бот запущен: {bot.user}")
    if bot.voice_reconciled:
        return
    guild = bot.get_guild(config.GUILD_ID)
    if guild is None:
        print("Бот не видит сервер. Проверьте GUILD_ID и приглашение бота.")
        return

    # Закрываем сессии, которые остались открытыми после предыдущего процесса.
    # Находящиеся сейчас в voice пользователи получают новые интервалы.
    await database.execute(
        "UPDATE voice_sessions SET ended_at = NOW() WHERE guild_id = $1 AND ended_at IS NULL",
        guild.id,
    )
    for channel in guild.voice_channels:
        for member in channel.members:
            if member.bot or not is_staff(member):
                continue
            await database.execute(
                """
                INSERT INTO voice_sessions (guild_id, user_id, channel_id, started_at)
                VALUES ($1, $2, $3, NOW())
                """,
                guild.id, member.id, channel.id,
            )
            await add_activity(guild.id, member.id, "voice_reconnected", channel.id)
    bot.voice_reconciled = True


@bot.event
async def on_message(message: discord.Message):
    if message.guild is None or message.guild.id != config.GUILD_ID:
        return
    if message.author.bot or not isinstance(message.author, discord.Member):
        return
    if not is_staff(message.author):
        return
    await database.execute(
        """
        INSERT INTO messages (guild_id, user_id, username, channel_id)
        VALUES ($1, $2, $3, $4)
        """,
        message.guild.id, message.author.id, message.author.display_name, message.channel.id,
    )
    await add_activity(message.guild.id, message.author.id, "message", message.channel.id)


@bot.event
async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    if member.bot or member.guild.id != config.GUILD_ID or before.channel == after.channel:
        return

    if before.channel is not None:
        closed = await database.fetchrow(
            """
            UPDATE voice_sessions SET ended_at = NOW()
            WHERE guild_id = $1 AND user_id = $2 AND ended_at IS NULL RETURNING id
            """,
            member.guild.id, member.id,
        )
        if closed:
            await add_activity(member.guild.id, member.id, "voice_leave", before.channel.id)

    if after.channel is not None and is_staff(member):
        await database.execute(
            """
            INSERT INTO voice_sessions (guild_id, user_id, channel_id, started_at)
            VALUES ($1, $2, $3, NOW())
            """,
            member.guild.id, member.id, after.channel.id,
        )
        await add_activity(member.guild.id, member.id, "voice_join", after.channel.id)


@bot.tree.command(name="staff", description="Статистика сотрудника")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(member="Сотрудник", days="Период в днях")
async def staff(interaction: discord.Interaction, member: discord.Member, days: app_commands.Range[int, 1, 365] = 7):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    msg = await database.fetchrow(
        """
        SELECT COUNT(*) AS total, MAX(created_at) AS last_message FROM messages
        WHERE guild_id = $1 AND user_id = $2 AND created_at >= $3
        """,
        interaction.guild_id, member.id, since,
    )
    voice = await sum_time("voice_sessions", interaction.guild_id, member.id, since)
    shifts_time = await sum_time("shifts", interaction.guild_id, member.id, since)
    warns = await database.fetchrow(
        "SELECT COUNT(*) AS total FROM warnings WHERE guild_id = $1 AND user_id = $2 AND is_active = TRUE",
        interaction.guild_id, member.id,
    )
    result = card(f"📊 Статистика {member.display_name}", f"Период: {days} дн.")
    result.set_thumbnail(url=member.display_avatar.url)
    result.add_field(name="💬 Сообщения", value=str(msg["total"]), inline=True)
    result.add_field(name="🎙️ В голосе", value=fmt_duration(voice), inline=True)
    result.add_field(name="🕒 В сменах", value=fmt_duration(shifts_time), inline=True)
    result.add_field(name="⚠️ Выговоры", value=str(warns["total"]), inline=True)
    result.add_field(name="Последнее сообщение", value=fmt_date(msg["last_message"]), inline=False)
    await interaction.response.send_message(embed=result, ephemeral=True)


@bot.tree.command(name="last", description="Последняя активность сотрудника")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
async def last(interaction: discord.Interaction, member: discord.Member):
    row = await database.fetchrow(
        """
        SELECT event_type, channel_id, details, created_at FROM activity_events
        WHERE guild_id = $1 AND user_id = $2 ORDER BY created_at DESC LIMIT 1
        """,
        interaction.guild_id, member.id,
    )
    labels = {
        "message": "Отправил(а) сообщение",
        "voice_join": "Зашёл(ла) в голосовой канал",
        "voice_leave": "Вышел(ла) из голосового канала",
        "voice_reconnected": "Находился(лась) в голосовом канале при запуске",
        "shift_start": "Начал(а) смену",
        "shift_end": "Завершил(а) смену",
    }
    if row is None:
        description = "Активность ещё не зафиксирована."
    else:
        description = (
            f"**Событие:** {labels.get(row['event_type'], row['event_type'])}\n"
            f"**Время:** {fmt_date(row['created_at'])}"
        )
        if row["channel_id"]:
            description += f"\n**Канал:** <#{row['channel_id']}>"
        if row["details"]:
            description += f"\n**Детали:** {row['details']}"
    await interaction.response.send_message(embed=card(f"🕓 Последняя активность: {member.display_name}", description), ephemeral=True)


@bot.tree.command(name="weekly", description="Еженедельный отчёт по стаффу")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
async def weekly(interaction: discord.Interaction):
    since = datetime.now(timezone.utc) - timedelta(days=7)
    guild_id = interaction.guild_id
    msg_rows = await database.fetch(
        """
        SELECT user_id, COUNT(*) AS total FROM messages
        WHERE guild_id = $1 AND created_at >= $2 GROUP BY user_id
        """,
        guild_id, since,
    )
    voice_rows = await database.fetch(
        """
        SELECT user_id, COALESCE(SUM(EXTRACT(EPOCH FROM (
            LEAST(COALESCE(ended_at, NOW()), NOW()) - GREATEST(started_at, $2)
        ))), 0) AS seconds
        FROM voice_sessions
        WHERE guild_id = $1 AND started_at < NOW() AND COALESCE(ended_at, NOW()) > $2
        GROUP BY user_id
        """,
        guild_id, since,
    )
    shift_rows = await database.fetch(
        """
        SELECT user_id, COALESCE(SUM(EXTRACT(EPOCH FROM (
            LEAST(COALESCE(ended_at, NOW()), NOW()) - GREATEST(started_at, $2)
        ))), 0) AS seconds
        FROM shifts
        WHERE guild_id = $1 AND started_at < NOW() AND COALESCE(ended_at, NOW()) > $2
        GROUP BY user_id
        """,
        guild_id, since,
    )
    stats: dict[int, dict[str, int]] = {}
    for row in msg_rows:
        stats[int(row["user_id"])] = {"messages": int(row["total"]), "voice": 0, "shifts": 0}
    for row in voice_rows:
        stats.setdefault(int(row["user_id"]), {"messages": 0, "voice": 0, "shifts": 0})
        stats[int(row["user_id"])]["voice"] = int(row["seconds"] or 0)
    for row in shift_rows:
        stats.setdefault(int(row["user_id"]), {"messages": 0, "voice": 0, "shifts": 0})
        stats[int(row["user_id"])]["shifts"] = int(row["seconds"] or 0)
    ordered = sorted(stats.items(), key=lambda item: (item[1]["messages"], item[1]["voice"]), reverse=True)[:15]
    lines = [
        f"**{n}.** <@{uid}> — 💬 {v['messages']} · 🎙️ {fmt_duration(v['voice'])} · 🕒 {fmt_duration(v['shifts'])}"
        for n, (uid, v) in enumerate(ordered, 1)
    ]
    await interaction.response.send_message(embed=card("📅 Еженедельный отчёт стаффа", "\n".join(lines) or "За неделю данных нет."), ephemeral=True)


@bot.tree.command(name="top", description="Топ стаффа по сообщениям")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(days="Период в днях")
async def top(interaction: discord.Interaction, days: app_commands.Range[int, 1, 365] = 7):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = await database.fetch(
        """
        SELECT user_id, COUNT(*) AS total FROM messages
        WHERE guild_id = $1 AND created_at >= $2
        GROUP BY user_id ORDER BY total DESC LIMIT 10
        """,
        interaction.guild_id, since,
    )
    lines = [f"**{n}.** <@{row['user_id']}> — {row['total']} сообщ." for n, row in enumerate(rows, 1)]
    await interaction.response.send_message(embed=card(f"🏆 Топ за {days} дн.", "\n".join(lines) or "Пока нет данных."), ephemeral=True)


@bot.tree.command(name="shift_start", description="Начать свою стафф-смену")
@app_commands.guild_only()
async def shift_start(interaction: discord.Interaction):
    member = interaction.user
    if not isinstance(member, discord.Member) or not is_staff(member):
        await interaction.response.send_message("Команда доступна только стаффу.", ephemeral=True)
        return
    active = await database.fetchrow(
        "SELECT id FROM shifts WHERE guild_id = $1 AND user_id = $2 AND ended_at IS NULL",
        interaction.guild_id, member.id,
    )
    if active:
        await interaction.response.send_message("У тебя уже есть активная смена.", ephemeral=True)
        return
    try:
        await database.execute(
            "INSERT INTO shifts (guild_id, user_id, started_at) VALUES ($1, $2, NOW())",
            interaction.guild_id, member.id,
        )
    except asyncpg.UniqueViolationError:
        await interaction.response.send_message("У тебя уже есть активная смена.", ephemeral=True)
        return
    await add_activity(interaction.guild_id, member.id, "shift_start")
    await add_log(interaction.guild_id, member.id, "SHIFT_START", "Сотрудник начал смену", member.id)
    await interaction.response.send_message(embed=card("🟢 Смена начата", "Твоя смена успешно началась.", discord.Color.green()), ephemeral=True)


@bot.tree.command(name="shift_end", description="Завершить свою стафф-смену")
@app_commands.guild_only()
async def shift_end(interaction: discord.Interaction):
    member = interaction.user
    if not isinstance(member, discord.Member) or not is_staff(member):
        await interaction.response.send_message("Команда доступна только стаффу.", ephemeral=True)
        return
    row = await database.fetchrow(
        """
        UPDATE shifts SET ended_at = NOW()
        WHERE id = (
            SELECT id FROM shifts WHERE guild_id = $1 AND user_id = $2 AND ended_at IS NULL
            ORDER BY started_at DESC LIMIT 1
        ) RETURNING started_at, ended_at
        """,
        interaction.guild_id, member.id,
    )
    if row is None:
        await interaction.response.send_message("У тебя нет активной смены.", ephemeral=True)
        return
    seconds = int((row["ended_at"] - row["started_at"]).total_seconds())
    await add_activity(interaction.guild_id, member.id, "shift_end")
    await add_log(interaction.guild_id, member.id, "SHIFT_END", f"Продолжительность: {fmt_duration(seconds)}", member.id)
    await interaction.response.send_message(embed=card("🔴 Смена завершена", f"Продолжительность: **{fmt_duration(seconds)}**", discord.Color.orange()), ephemeral=True)


@bot.tree.command(name="shifts", description="Статистика смен сотрудника")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(member="Сотрудник", days="Период в днях")
async def shifts(interaction: discord.Interaction, member: discord.Member, days: app_commands.Range[int, 1, 365] = 30):
    since = datetime.now(timezone.utc) - timedelta(days=days)
    total_seconds = await sum_time("shifts", interaction.guild_id, member.id, since)
    count = await database.fetchrow(
        "SELECT COUNT(*) AS total FROM shifts WHERE guild_id = $1 AND user_id = $2 AND started_at >= $3",
        interaction.guild_id, member.id, since,
    )
    active = await database.fetchrow(
        "SELECT started_at FROM shifts WHERE guild_id = $1 AND user_id = $2 AND ended_at IS NULL",
        interaction.guild_id, member.id,
    )
    description = (
        f"**Смен за период:** {count['total']}\n"
        f"**Общее время:** {fmt_duration(total_seconds)}\n"
        f"**Сейчас в смене:** {'Да' if active else 'Нет'}"
    )
    if active:
        description += f"\n**Начало смены:** {fmt_date(active['started_at'])}"
    await interaction.response.send_message(embed=card(f"🕒 Смены: {member.display_name}", description), ephemeral=True)


@bot.tree.command(name="warn", description="Выдать предупреждение сотруднику")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(member="Сотрудник", reason="Причина предупреждения")
async def warn(interaction: discord.Interaction, member: discord.Member, reason: str):
    if not is_staff(member):
        await interaction.response.send_message("Выдать предупреждение можно только стаффу.", ephemeral=True)
        return
    reason = reason.strip()
    if not reason or len(reason) > 500:
        await interaction.response.send_message("Причина должна быть длиной от 1 до 500 символов.", ephemeral=True)
        return
    row = await database.fetchrow(
        """
        INSERT INTO warnings (guild_id, user_id, moderator_id, reason)
        VALUES ($1, $2, $3, $4) RETURNING id
        """,
        interaction.guild_id, member.id, interaction.user.id, reason,
    )
    await add_log(interaction.guild_id, interaction.user.id, "WARNING", f"Предупреждение #{row['id']}: {reason}", member.id)
    await interaction.response.send_message(
        embed=card(
            "⚠️ Выдано предупреждение",
            f"**Сотрудник:** {member.mention}\n**Выдал:** {interaction.user.mention}\n"
            f"**ID:** {row['id']}\n**Причина:** {reason}",
            discord.Color.orange(),
        ),
        ephemeral=True,
    )


@bot.tree.command(name="warnings", description="Посмотреть предупреждения сотрудника")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
async def warnings(interaction: discord.Interaction, member: discord.Member):
    rows = await database.fetch(
        """
        SELECT id, reason, moderator_id, created_at FROM warnings
        WHERE guild_id = $1 AND user_id = $2 AND is_active = TRUE
        ORDER BY created_at DESC LIMIT 15
        """,
        interaction.guild_id, member.id,
    )
    lines = [
        f"**#{row['id']}** · {fmt_date(row['created_at'])}\n{row['reason']}\nВыдал: <@{row['moderator_id']}>"
        for row in rows
    ]
    await interaction.response.send_message(embed=card(f"⚠️ Предупреждения: {member.display_name}", "\n\n".join(lines) or "Активных предупреждений нет."), ephemeral=True)


@bot.tree.command(name="unwarn", description="Снять предупреждение по ID")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(warning_id="ID предупреждения из команды /warnings")
async def unwarn(interaction: discord.Interaction, warning_id: app_commands.Range[int, 1, 2147483647]):
    row = await database.fetchrow(
        """
        UPDATE warnings SET is_active = FALSE, removed_at = NOW(), removed_by = $3
        WHERE id = $1 AND guild_id = $2 AND is_active = TRUE
        RETURNING user_id, reason
        """,
        warning_id, interaction.guild_id, interaction.user.id,
    )
    if row is None:
        await interaction.response.send_message("Активное предупреждение с таким ID не найдено.", ephemeral=True)
        return
    await add_log(interaction.guild_id, interaction.user.id, "WARNING_REMOVED", f"Снято предупреждение #{warning_id}: {row['reason']}", int(row["user_id"]))
    await interaction.response.send_message(embed=card("✅ Предупреждение снято", f"Предупреждение #{warning_id} больше не активно.", discord.Color.green()), ephemeral=True)


@bot.tree.command(name="logs", description="Журнал действий руководства")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(member="Фильтр по сотруднику (необязательно)")
async def logs(interaction: discord.Interaction, member: discord.Member | None = None):
    if member is None:
        rows = await database.fetch(
            """
            SELECT actor_id, target_id, action, details, created_at FROM staff_logs
            WHERE guild_id = $1 ORDER BY created_at DESC LIMIT 15
            """,
            interaction.guild_id,
        )
    else:
        rows = await database.fetch(
            """
            SELECT actor_id, target_id, action, details, created_at FROM staff_logs
            WHERE guild_id = $1 AND (target_id = $2 OR actor_id = $2)
            ORDER BY created_at DESC LIMIT 15
            """,
            interaction.guild_id, member.id,
        )
    lines = []
    for row in rows:
        target = f" → <@{row['target_id']}>" if row["target_id"] else ""
        details = f"\n{row['details']}" if row["details"] else ""
        lines.append(
            f"**{fmt_date(row['created_at'])}** · {row['action']}\n"
            f"Исполнитель: <@{row['actor_id']}>{target}{details}"
        )
    await interaction.response.send_message(embed=card("📋 Журнал действий стаффа", "\n\n".join(lines) or "Записей пока нет."), ephemeral=True)


@bot.tree.error
async def app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    original = getattr(error, "original", error)
    if isinstance(error, app_commands.MissingPermissions):
        message = "Для этой команды требуется право «Управление сервером»."
    elif isinstance(original, asyncpg.PostgresError):
        message = "Ошибка PostgreSQL. Проверьте подключение базы данных."
        traceback.print_exception(type(original), original, original.__traceback__)
    else:
        message = "Не удалось выполнить команду. Подробности смотрите в консоли."
        traceback.print_exception(type(original), original, original.__traceback__)
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


if __name__ == "__main__":
    bot.run(config.DISCORD_TOKEN)
