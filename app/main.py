"""Точка входа Telegram-бота."""

import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.fsm.storage.memory import (
    MemoryStorage,
    SimpleEventIsolation,
)
from aiogram.types import BotCommand, ErrorEvent

from app.admin import create_admin_router
from app.config import Settings, load_settings
from app.database import Database
from app.handlers import (
    ThrottleMiddleware,
    create_user_router,
)
from app.menu import create_menu_router
from app.receipt_admin import create_receipt_admin_router
from app.ticket_checkin import create_ticket_checkin_router
from app.ticket_delivery import create_ticket_delivery_router


logger = logging.getLogger(__name__)


def setup_logging() -> None:
    """Настраивает безопасное логирование."""

    logging.basicConfig(
        level=logging.INFO,
        format=(
            "%(asctime)s "
            "%(levelname)s "
            "%(name)s: "
            "%(message)s"
        ),
        force=True,
    )

    logging.getLogger("aiogram").setLevel(logging.WARNING)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


async def on_error(
    event: ErrorEvent,
) -> bool:
    """Обрабатывает ошибки Telegram-бота без записи секретных данных."""

    logger.error(
        "Ошибка обработки обновления Telegram: %s",
        type(event.exception).__name__,
    )

    update = event.update

    try:
        if update.callback_query:
            await update.callback_query.answer(
                "Произошла ошибка. Попробуйте позже.",
                show_alert=True,
            )

        elif update.message:
            await update.message.answer(
                "Произошла ошибка. Попробуйте позже."
            )

    except Exception as error:
        logger.warning(
            "Не удалось сообщить об ошибке: %s",
            type(error).__name__,
        )

    return True


def create_dispatcher(
    settings: Settings,
    db: Database,
) -> Dispatcher:
    """Создаёт диспетчер и подключает маршрутизаторы."""

    dispatcher = Dispatcher(
        storage=MemoryStorage(),
        events_isolation=SimpleEventIsolation(),
    )

    dispatcher["settings"] = settings
    dispatcher["db"] = db

    dispatcher.message.outer_middleware(
        ThrottleMiddleware(),
    )

    dispatcher.callback_query.outer_middleware(
        ThrottleMiddleware(),
    )

    dispatcher.errors.register(
        on_error,
    )

    # Административная панель.
    dispatcher.include_router(
        create_admin_router(),
    )

    # Генерация и повторная выдача PDF/PNG.
    dispatcher.include_router(
        create_ticket_delivery_router(),
    )

    # Контроль входа и проверка QR-кодов.
    dispatcher.include_router(
        create_ticket_checkin_router(),
    )

    # Проверка чеков и подтверждение платежей.
    dispatcher.include_router(
        create_receipt_admin_router(),
    )

    # Главное меню пользователя.
    dispatcher.include_router(
        create_menu_router(),
    )

    # Остальные пользовательские сценарии.
    dispatcher.include_router(
        create_user_router(),
    )

    return dispatcher


async def run() -> None:
    """Инициализирует базу и запускает Telegram-бота."""

    settings = load_settings()

    db = Database(
        settings.db_path,
        qr_filename=settings.qr_filename,
    )

    try:
        await db.connect()

        session = AiohttpSession(
            proxy=settings.proxy_url or None,
        )

        async with Bot(
            token=settings.bot_token,
            session=session,
        ) as bot:

            dispatcher = create_dispatcher(
                settings,
                db,
            )

            await bot.set_my_commands(
                [
                    BotCommand(
                        command="start",
                        description="Открыть главное меню",
                    ),
                    BotCommand(
                        command="pay",
                        description="Мои заказы и оплата",
                    ),
                    BotCommand(
                        command="tickets",
                        description="Мои билеты",
                    ),
                    BotCommand(
                        command="delete",
                        description="Удалить мои данные",
                    ),
                    BotCommand(
                        command="cancel",
                        description="Отменить действие",
                    ),
                ]
            )

            await bot.delete_webhook(
                drop_pending_updates=False,
            )

            logger.info("Telegram-бот запускается")

            await dispatcher.start_polling(
                bot,
                allowed_updates=dispatcher.resolve_used_update_types(),
                close_bot_session=False,
            )

    finally:
        await db.close()
        logger.info("Соединение с базой данных закрыто")


def main() -> None:
    """Главная функция."""

    if os.name == "posix":
        os.umask(0o077)

    setup_logging()

    try:
        asyncio.run(run())

    except KeyboardInterrupt:
        logger.info("Бот остановлен пользователем")

    except Exception as error:
        logger.critical(
            "Не удалось запустить бота: %s",
            type(error).__name__,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()