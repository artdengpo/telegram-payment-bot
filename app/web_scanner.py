
"""HTTPS-веб-сервер для проверки билетов через Telegram Mini App."""

import hashlib
import hmac
import json
import logging
import os
import re
import time

from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web
from aiogram import Router
from aiogram.enums import ChatType
from aiogram.filters import BaseFilter, Command
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from app.config import Settings
from app.database import Database
from app.ticket_checkin import _redeem_ticket


logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
SCANNER_FILE = BASE_DIR / "web" / "scanner.html"

TICKET_CODE_RE = re.compile(r"^TKT-[A-F0-9]{10}$")


class ScannerAdminFilter(BaseFilter):
    """Разрешает запуск сканера только администратору в личном чате."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
    ) -> bool:
        return (
            message.from_user is not None
            and message.from_user.id in settings.admin_ids
            and message.chat.type == ChatType.PRIVATE
        )


def validate_telegram_init_data(
    init_data: str,
    bot_token: str,
) -> int | None:
    """Проверяет подпись Telegram Web App и возвращает ID пользователя."""

    if not init_data or len(init_data) > 10_000:
        return None

    try:
        values = dict(parse_qsl(
            init_data,
            keep_blank_values=True,
            strict_parsing=True,
        ))

        received_hash = values.pop("hash", None)

        if not received_hash:
            return None

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(values.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            bot_token.encode("utf-8"),
            hashlib.sha256,
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(
            calculated_hash,
            received_hash,
        ):
            return None

        auth_date = int(values.get("auth_date", "0"))

        if auth_date <= 0 or abs(time.time() - auth_date) > 3600:
            return None

        user_data = json.loads(values.get("user", "{}"))
        user_id = user_data.get("id")

        if isinstance(user_id, bool) or not isinstance(user_id, int):
            return None

        return user_id

    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def create_scanner_router() -> Router:
    """Создаёт команду запуска сканера."""

    router = Router(name="scanner_menu")

    router.message.filter(ScannerAdminFilter())

    @router.message(Command("checkin"))
    async def open_scanner(
        message: Message,
    ) -> None:
        scanner_url = os.getenv(
            "SCANNER_PUBLIC_URL",
            "",
        ).strip()

        if not scanner_url.startswith("https://"):
            await message.answer(
                "⚠️ Ссылка на сканер пока не настроена.\n\n"
                "Сначала нужно запустить HTTPS-туннель "
                "и добавить его адрес в .env."
            )
            return

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="📷 Открыть сканер билетов",
                        web_app=WebAppInfo(url=scanner_url),
                    )
                ]
            ]
        )

        await message.answer(
            "🎟 <b>Проверка билетов</b>\n\n"
            "Нажмите кнопку ниже, чтобы открыть камеру.\n"
            "Наведите её на QR-код билета — проверка "
            "произойдёт автоматически.\n\n"
            "Если камера не распознает код, его можно "
            "ввести вручную.",
            reply_markup=keyboard,
            parse_mode="HTML",
        )

    return router


def create_scanner_app(
    settings: Settings,
    db: Database,
) -> web.Application:
    """Создаёт HTTP-приложение сканера."""

    app = web.Application(
        client_max_size=16 * 1024,
    )

    async def scanner_page(request: web.Request) -> web.StreamResponse:
        if not SCANNER_FILE.is_file():
            raise web.HTTPNotFound(
                text="Файл сканера не найден."
            )

        return web.FileResponse(SCANNER_FILE)

    async def checkin_api(request: web.Request) -> web.Response:
        try:
            payload = await request.json()
        except (json.JSONDecodeError, ValueError):
            return web.json_response(
                {
                    "status": "error",
                    "message": "Некорректный запрос.",
                },
                status=400,
            )

        if not isinstance(payload, dict):
            return web.json_response(
                {
                    "status": "error",
                    "message": "Некорректные данные.",
                },
                status=400,
            )

        code = str(payload.get("code", "")).strip().upper()
        init_data = payload.get("init_data", "")

        if not isinstance(init_data, str):
            return web.json_response(
                {
                    "status": "error",
                    "message": "Не удалось подтвердить администратора.",
                },
                status=401,
            )

        admin_id = validate_telegram_init_data(
            init_data,
            settings.bot_token,
        )

        if admin_id is None or admin_id not in settings.admin_ids:
            return web.json_response(
                {
                    "status": "error",
                    "message": "Доступ запрещён. Откройте сканер через Telegram.",
                },
                status=403,
            )

        if code.startswith("TEST-"):
            return web.json_response({
                "status": "error",
                "message": "⛔ Тестовый билет. Проход запрещён.",
            })

        if not TICKET_CODE_RE.fullmatch(code):
            return web.json_response({
                "status": "error",
                "message": "⛔ Некорректный QR-код билета.",
            })

        try:
            status, ticket = await _redeem_ticket(
                db,
                code,
                admin_id,
            )
        except Exception as error:
            logger.error(
                "Ошибка веб-проверки билета: %s",
                type(error).__name__,
            )

            return web.json_response(
                {
                    "status": "error",
                    "message": "Ошибка базы данных. Повторите попытку.",
                },
                status=500,
            )

        if status == "not_found":
            return web.json_response({
                "status": "error",
                "message": "⛔ Билет не найден.",
            })

        if ticket is None:
            return web.json_response({
                "status": "error",
                "message": "⛔ Не удалось проверить билет.",
            })

        name = " ".join(
            str(value)
            for value in (
                ticket.get("last_name"),
                ticket.get("first_name"),
                ticket.get("patronymic"),
            )
            if value
        ).strip() or "Имя не указано"

        if status == "already_used":
            return web.json_response({
                "status": "error",
                "message": (
                    "⛔ БИЛЕТ УЖЕ ИСПОЛЬЗОВАН\n"
                    f"Участник: {name}\n"
                    f"Первый проход: {ticket.get('ticket_used_at')}"
                ),
            })

        if status == "not_paid":
            return web.json_response({
                "status": "error",
                "message": "⛔ Оплата не подтверждена. Проход запрещён.",
            })

        if status == "not_issued":
            return web.json_response({
                "status": "error",
                "message": "⛔ Билет не активен.",
            })

        return web.json_response({
            "status": "valid",
            "name": name,
            "message": "Билет действителен.",
        })

    app.router.add_get("/", scanner_page)
    app.router.add_post("/api/checkin", checkin_api)

    return app


async def start_scanner_server(
    settings: Settings,
    db: Database,
) -> tuple[web.AppRunner, web.TCPSite]:
    """Запускает HTTP-сервер сканера."""

    port_raw = os.getenv("SCANNER_PORT", "8080")

    try:
        port = int(port_raw)
    except ValueError:
        raise RuntimeError(
            "SCANNER_PORT должен быть числом"
        ) from None

    if not 1 <= port <= 65535:
        raise RuntimeError(
            "SCANNER_PORT должен быть от 1 до 65535"
        )

    app = create_scanner_app(
        settings,
        db,
    )

    runner = web.AppRunner(app)
    await runner.setup()

    site = web.TCPSite(
        runner,
        host="0.0.0.0",
        port=port,
    )

    await site.start()

    logger.info(
        "Сервер сканера запущен на порту %s",
        port,
    )

    return runner, site
