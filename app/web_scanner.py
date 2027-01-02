"""Веб-сервер публичного сайта и закрытого сканера билетов."""

import hashlib
import hmac
import json
import logging
import os
import re
import time

from collections import deque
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
from app.staff_access import has_checkin_access


logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"

PUBLIC_FILE = WEB_DIR / "index.html"
SCANNER_FILE = WEB_DIR / "scanner.html"
ASSETS_DIR = WEB_DIR / "assets"

TICKET_CODE_RE = re.compile(r"^TKT-[A-F0-9]{10}$")


class ScannerAdminFilter(BaseFilter):
    """Разрешает запуск сканера сотрудникам с правом проверки."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
        db: Database,
    ) -> bool:
        if message.from_user is None:
            return False

        if message.chat.type != ChatType.PRIVATE:
            return False

        return await has_checkin_access(
            db,
            message.from_user.id,
            settings,
        )


def validate_telegram_init_data(
    init_data: str,
    bot_token: str,
) -> int | None:
    """Проверяет подпись Telegram Mini App."""

    if not init_data or len(init_data) > 10_000:
        return None

    try:
        pairs = parse_qsl(
            init_data,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=64,
        )

        # Повторяющиеся ключи делают интерпретацию initData неоднозначной.
        keys = [key for key, _ in pairs]
        if len(keys) != len(set(keys)):
            return None

        values = dict(pairs)
        received_hash = values.pop("hash", None)

        if (
            not received_hash
            or not re.fullmatch(r"[A-Fa-f0-9]{64}", received_hash)
        ):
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
        now = int(time.time())

        if auth_date <= 0:
            return None

        # Разрешаем только небольшой запас на рассинхронизацию часов.
        # Данные из будущего не должны проходить проверку.
        if auth_date > now + 30:
            return None

        if now - auth_date > 3600:
            return None

        user_data = json.loads(values.get("user", "{}"))

        if not isinstance(user_data, dict):
            return None

        user_id = user_data.get("id")

        if (
            isinstance(user_id, bool)
            or not isinstance(user_id, int)
            or user_id <= 0
        ):
            return None

        return user_id

    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def create_scanner_router() -> Router:
    """Создаёт дополнительную команду открытия сканера."""

    router = Router(name="scanner_menu")
    router.message.filter(ScannerAdminFilter())

    @router.message(Command("open_scanner"))
    async def open_scanner(message: Message) -> None:
        base_url = os.getenv(
            "SCANNER_PUBLIC_URL",
            "",
        ).strip().rstrip("/")

        if not base_url.startswith("https://"):
            await message.answer(
                "⚠️ Публичный адрес сканера не настроен.\n\n"
                "Проверьте SCANNER_PUBLIC_URL в файле .env."
            )
            return

        scanner_url = f"{base_url}/scanner"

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
            "Откройте сканер кнопкой ниже.",
            reply_markup=keyboard,
            parse_mode="HTML",
        )

    return router


def create_scanner_app(
    settings: Settings,
    db: Database,
) -> web.Application:
    """Создаёт приложение публичного сайта и сканера."""

    app = web.Application(
        client_max_size=16 * 1024,
    )

    # Ограничение частоты проверок для каждого авторизованного сотрудника.
    checkin_attempts: dict[int, deque[float]] = {}

    # -----------------------------------------------------
    # ПУБЛИЧНЫЙ САЙТ
    # -----------------------------------------------------

    async def public_page(
        request: web.Request,
    ) -> web.StreamResponse:
        if not PUBLIC_FILE.is_file():
            logger.error(
                "Главная страница не найдена: %s",
                PUBLIC_FILE,
            )

            raise web.HTTPNotFound(
                text="Главная страница сайта не найдена."
            )

        return web.FileResponse(PUBLIC_FILE)

    # -----------------------------------------------------
    # ЗАКРЫТЫЙ СКАНЕР
    # -----------------------------------------------------

    async def scanner_page(
        request: web.Request,
    ) -> web.StreamResponse:
        if not SCANNER_FILE.is_file():
            logger.error(
                "Файл сканера не найден: %s",
                SCANNER_FILE,
            )

            raise web.HTTPNotFound(
                text="Файл сканера не найден."
            )

        return web.FileResponse(SCANNER_FILE)

    # -----------------------------------------------------
    # ИКОНКА САЙТА
    # -----------------------------------------------------

    async def favicon(
        request: web.Request,
    ) -> web.Response:
        return web.Response(status=204)

    # -----------------------------------------------------
    # API ПРОВЕРКИ БИЛЕТОВ
    # -----------------------------------------------------

    async def checkin_api(
        request: web.Request,
    ) -> web.Response:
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

        code = str(
            payload.get("code", "")
        ).strip().upper()

        init_data = payload.get("init_data", "")

        if not isinstance(init_data, str):
            logger.warning(
                "Mini App: init_data имеет неправильный тип."
            )

            return web.json_response(
                {
                    "status": "error",
                    "message": (
                        "Не удалось получить данные авторизации Telegram."
                    ),
                },
                status=403,
            )

        if not init_data:
            logger.warning(
                "Mini App: получен пустой initData."
            )

            return web.json_response(
                {
                    "status": "error",
                    "message": (
                        "Telegram не передал данные авторизации. "
                        "Откройте сканер через кнопку в боте."
                    ),
                },
                status=403,
            )

        admin_id = validate_telegram_init_data(
            init_data,
            settings.bot_token,
        )

        if admin_id is None:
            logger.warning(
                "Mini App: проверка подписи initData не пройдена. "
                "Длина данных: %s символов.",
                len(init_data),
            )

            return web.json_response(
                {
                    "status": "error",
                    "message": (
                        "Не удалось подтвердить подпись Telegram. "
                        "Закройте сканер и откройте его заново."
                    ),
                },
                status=403,
            )

        if not await has_checkin_access(
            db,
            admin_id,
            settings,
        ):
            logger.warning(
                "Mini App: у пользователя ID %s нет доступа к проверке.",
                admin_id,
            )

            return web.json_response(
                {
                    "status": "error",
                    "message": (
                        "У вашего аккаунта нет прав "
                        "на проверку билетов."
                    ),
                },
                status=403,
            )

        now = time.monotonic()
        attempts = checkin_attempts.setdefault(
            admin_id,
            deque(),
        )

        while attempts and now - attempts[0] >= 60:
            attempts.popleft()

        if len(attempts) >= 120:
            return web.json_response(
                {
                    "status": "error",
                    "message": "Слишком много проверок. Подождите минуту.",
                },
                status=429,
            )

        attempts.append(now)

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
                    "message": (
                        "Ошибка базы данных. Повторите попытку."
                    ),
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
                "message": (
                    "⛔ Оплата не подтверждена. "
                    "Проход запрещён."
                ),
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

    # -----------------------------------------------------
    # РЕГИСТРАЦИЯ МАРШРУТОВ
    # -----------------------------------------------------

    app.router.add_get("/", public_page)

    app.router.add_get(
        "/scanner",
        scanner_page,
    )

    app.router.add_get(
        "/scanner/",
        scanner_page,
    )

    app.router.add_get(
        "/favicon.ico",
        favicon,
    )

    if ASSETS_DIR.is_dir():
        app.router.add_static(
            "/assets/",
            path=ASSETS_DIR,
            show_index=False,
        )
    else:
        logger.warning(
            "Папка фотографий не найдена: %s",
            ASSETS_DIR,
        )

    app.router.add_post(
        "/api/checkin",
        checkin_api,
    )

    return app


async def start_scanner_server(
    settings: Settings,
    db: Database,
) -> tuple[web.AppRunner, web.TCPSite]:
    """Запускает HTTP-сервер сайта и сканера."""

    port_raw = os.getenv(
        "SCANNER_PORT",
        "8080",
    )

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
        "Веб-сервер запущен на порту %s",
        port,
    )

    logger.info(
        "Публичная страница: http://127.0.0.1:%s/",
        port,
    )

    logger.info(
        "Сканер билетов: http://127.0.0.1:%s/scanner",
        port,
    )

    return runner, site