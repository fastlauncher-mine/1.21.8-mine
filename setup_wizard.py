from __future__ import annotations

import getpass
import secrets
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"


def read_env() -> dict[str, str]:
    result: dict[str, str] = {}
    if not ENV_FILE.exists():
        return result
    for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        result[key.strip()] = value
    return result


def ask(label: str, current: str = "", default: str = "") -> str:
    shown = current or default
    suffix = f" [{shown}]" if shown else ""
    while True:
        value = input(f"{label}{suffix}: ").strip() or current or default
        if value:
            return value
        print("Поле обязательно.")


def ask_secret(label: str, current: str = "") -> str:
    if current:
        return current
    while True:
        value = getpass.getpass(f"{label}: ").strip()
        if value:
            return value
        print("Поле обязательно.")


def ask_id(label: str, current: str = "", default: str = "") -> str:
    while True:
        value = ask(label, current, default)
        if value.isdigit() and int(value) > 0:
            return value
        print("Введите положительный числовой ID.")


def ask_roles(current: str = "") -> str:
    while True:
        value = ask("ID стафф-ролей через запятую", current)
        values = [part.strip() for part in value.split(",") if part.strip()]
        if values and all(item.isdigit() and int(item) > 0 for item in values):
            return ",".join(dict.fromkeys(values))
        print("Введите хотя бы один числовой ID роли.")


def ask_timezone(current: str = "") -> str:
    while True:
        value = ask("Часовой пояс", current, "Europe/Warsaw")
        try:
            ZoneInfo(value)
            return value
        except ZoneInfoNotFoundError:
            print("Неизвестный часовой пояс. Пример: Europe/Warsaw")


def write_env(values: dict[str, str]) -> None:
    lines = ["# Создано мастером первого запуска. Не публикуйте этот файл."]
    for key, value in values.items():
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{key}="{escaped}"')
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        ENV_FILE.chmod(0o600)
    except OSError:
        pass


def ensure_config() -> None:
    current = read_env()
    required_keys = ("DISCORD_TOKEN", "GUILD_ID", "STAFF_ROLE_IDS", "DATABASE_URL")
    if all(current.get(key, "").strip() for key in required_keys):
        print("Найдена сохранённая конфигурация .env. Запускаю с ней.")
        return

    print("\n" + "=" * 58)
    print("       STAFF ACTIVITY BOT — ПЕРВЫЙ ЗАПУСК")
    print("=" * 58)

    token = ask_secret("Discord Bot Token (ввод скрыт)", current.get("DISCORD_TOKEN", ""))
    guild_id = ask_id("ID Discord-сервера", current.get("GUILD_ID", ""))
    roles = ask_roles(current.get("STAFF_ROLE_IDS", ""))
    timezone = ask_timezone(current.get("TIMEZONE", ""))

    mode = current.get("DB_MODE", "").lower()
    if mode not in ("local", "remote"):
        print("\nPostgreSQL:")
        print("  1 — локальная база через Docker (рекомендуется)")
        print("  2 — уже существующая внешняя база")
        choice = input("Выберите 1 или 2 [1]: ").strip() or "1"
        while choice not in ("1", "2"):
            choice = input("Введите 1 или 2: ").strip()
        mode = "local" if choice == "1" else "remote"

    values = {
        "DISCORD_TOKEN": token,
        "GUILD_ID": guild_id,
        "STAFF_ROLE_IDS": roles,
        "TIMEZONE": timezone,
        "DB_MODE": mode,
    }

    if mode == "local":
        db_name = ask("Имя базы PostgreSQL", current.get("POSTGRES_DB", ""), "staff_activity")
        db_user = ask("Пользователь PostgreSQL", current.get("POSTGRES_USER", ""), "staffbot")
        db_port = ask_id("Порт PostgreSQL", current.get("POSTGRES_PORT", ""), "5432")
        password = current.get("POSTGRES_PASSWORD", "") or secrets.token_urlsafe(32)
        values.update({
            "POSTGRES_DB": db_name,
            "POSTGRES_USER": db_user,
            "POSTGRES_PASSWORD": password,
            "POSTGRES_PORT": db_port,
            "DATABASE_URL": (
                f"postgresql://{quote(db_user, safe='')}:{quote(password, safe='')}"
                f"@127.0.0.1:{db_port}/{quote(db_name, safe='')}"
            ),
        })
        print("Пароль PostgreSQL создан автоматически.")
    else:
        dsn = current.get("DATABASE_URL", "")
        if not dsn:
            dsn = ask_secret("Строка подключения PostgreSQL (DATABASE_URL)")
        if not dsn.startswith("postgresql://"):
            raise ValueError("DATABASE_URL должен начинаться с postgresql://")
        values["DATABASE_URL"] = dsn

    write_env(values)
    print("\nНастройки сохранены в .env. Токен не будет опубликован.")
    print("При следующих запусках мастер настройки больше не появится.")
    print("=" * 58 + "\n")
