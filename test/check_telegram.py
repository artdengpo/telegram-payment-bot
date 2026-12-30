"""Проверка подключения к Telegram Bot API."""

import asyncio
import sys

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession

from app.config import load_settings


async def main() -> None:
    settings = load_settings()

    session = AiohttpSession(
        proxy=settings.proxy_url or None
    )

    try:
        async with Bot(
            token=settings.bot_token,
            session=session,
        ) as bot:

            me = await bot.get_me()

            print("[OK] Подключение к Telegram API")
            print(f"[OK] ID бота: {me.id}")
            print(f"[OK] Username: @{me.username}")

            print("\nTELEGRAM_API_OK")

    except Exception as error:
        print("\nTELEGRAM_API_ERROR")
        print(f"Тип ошибки: {type(error).__name__}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    asyncio.run(main())