from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from setup_wizard import ensure_config

ROOT = Path(__file__).resolve().parent


def start_local_postgres() -> None:
    if os.getenv("DB_MODE", "local").strip().lower() != "local":
        return
    if shutil.which("docker") is None:
        raise RuntimeError(
            "Docker не найден. Установите Docker Desktop и запустите его, "
            "либо настройте внешнюю PostgreSQL через DB_MODE=remote."
        )
    print("Запускаю PostgreSQL...")
    subprocess.run(["docker", "compose", "up", "-d", "postgres"], cwd=ROOT, check=True)


def main() -> None:
    ensure_config()
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=True)

    try:
        start_local_postgres()
    except (subprocess.CalledProcessError, RuntimeError) as exc:
        print(f"\nОшибка запуска PostgreSQL: {exc}")
        sys.exit(1)

    import config
    import bot
    print("Запускаю Discord-бота...")
    bot.bot.run(config.DISCORD_TOKEN)


if __name__ == "__main__":
    main()
