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
from app.admin_dashboard import create_admin_dashboard_router
from app.config import Settings, load_settings
from app.database import Database
from app.handlers import (
    ThrottleMiddleware,
    create_user_router,
)
from app.menu import create_menu_router
from app.receipt_admin import create_receipt_admin_router
from app.staff_access import (
    ConsentVersionMiddleware,
    TelegramUserRegistryMiddleware,
    ensure_staff_table,
)
from app.staff_admin import create_staff_admin_router
from app.ticket_checkin import create_ticket_checkin_router
from app.ticket_delivery import create_ticket_delivery_router
from app.web_scanner import start_scanner_server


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


async def on_error(event: ErrorEvent) -> bool:
    """Обрабатывает ошибки Telegram-бота."""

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

    # Ограничение частоты сообщений.
    dispatcher.message.outer_middleware(
        ThrottleMiddleware(),
    )

    dispatcher.callback_query.outer_middleware(
        ThrottleMiddleware(),
    )

    # Реестр обновляется только для зарегистрированных пользователей и сотрудников.
    dispatcher.message.outer_middleware(
        TelegramUserRegistryMiddleware(),
    )

    dispatcher.callback_query.outer_middleware(
        TelegramUserRegistryMiddleware(),
    )

    # Не разрешаем покупательские действия со старой версией согласия.
    dispatcher.message.outer_middleware(
        ConsentVersionMiddleware(),
    )

    dispatcher.callback_query.outer_middleware(
        ConsentVersionMiddleware(),
    )

    dispatcher.errors.register(on_error)

    dispatcher.include_router(create_admin_router())
    dispatcher.include_router(create_admin_dashboard_router())
    dispatcher.include_router(create_staff_admin_router())
    dispatcher.include_router(create_ticket_delivery_router())
    dispatcher.include_router(create_ticket_checkin_router())
    dispatcher.include_router(create_receipt_admin_router())
    dispatcher.include_router(create_menu_router())
    dispatcher.include_router(create_user_router())

    return dispatcher


async def run() -> None:
    """Инициализирует базу и запускает бота и веб-сервер."""

    settings = load_settings()

    db = Database(
        settings.db_path,
        qr_filename=settings.qr_filename,
    )

    scanner_runner = None

    try:
        await db.connect()

        # Создаём таблицы ролей и Telegram-пользователей.
        # Существующие заявки, оплаты и билеты не затрагиваются.
        await ensure_staff_table(db)

        scanner_runner, _ = await start_scanner_server(
            settings,
            db,
        )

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
                        command="checkin",
                        description="Открыть сканер билетов",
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
        if scanner_runner is not None:
            await scanner_runner.cleanup()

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