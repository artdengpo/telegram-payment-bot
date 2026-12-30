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


logger = logging.getLogger(__name__)


def setup_logging() -> None:
    """Настраивает безопасное логирование приложения."""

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

    # Не включаем подробные диагностические сообщения библиотек.
    logging.getLogger("aiogram").setLevel(logging.WARNING)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


async def on_error(
    event: ErrorEvent,
) -> bool:
    """
    Глобальный обработчик исключений Telegram-бота.

    Не записывает в журналы:
    - тексты пользовательских сообщений;
    - ФИО;
    - e-mail;
    - токены;
    - содержимое исключений, которое может содержать секреты.
    """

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
            "Не удалось сообщить об ошибке пользователю: %s",
            type(error).__name__,
        )

    return True


def create_dispatcher(
    settings: Settings,
    db: Database,
) -> Dispatcher:
    """Создаёт и настраивает диспетчер Telegram-бота."""

    dispatcher = Dispatcher(
        storage=MemoryStorage(),
        events_isolation=SimpleEventIsolation(),
    )

    # Передача зависимостей обработчикам через workflow data.
    dispatcher["settings"] = settings
    dispatcher["db"] = db

    # Защита от слишком частых сообщений.
    dispatcher.message.outer_middleware(
        ThrottleMiddleware(),
    )

    # Защита от слишком частых callback-запросов.
    dispatcher.callback_query.outer_middleware(
        ThrottleMiddleware(),
    )

    # Глобальный обработчик ошибок.
    dispatcher.errors.register(
        on_error,
    )

    # Регистрация административного маршрутизатора.
    dispatcher.include_router(
        create_admin_router(),
    )

    # Регистрация пользовательского маршрутизатора.
    dispatcher.include_router(
        create_user_router(),
    )

    return dispatcher


async def run() -> None:
    """Инициализирует приложение и запускает polling."""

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

            # Команды пользовательского интерфейса.
            await bot.set_my_commands(
                [
                    BotCommand(
                        command="start",
                        description="Оформить заявку",
                    ),
                    BotCommand(
                        command="pay",
                        description="Открыть экран оплаты",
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

            # Используем long polling.
            # Если ранее был установлен webhook, удаляем его.
            await bot.delete_webhook(
                drop_pending_updates=False,
            )

            logger.info(
                "Telegram-бот запускается"
            )

            await dispatcher.start_polling(
                bot,
                allowed_updates=dispatcher.resolve_used_update_types(),
                close_bot_session=False,
            )

    finally:
        await db.close()

        logger.info(
            "Соединение с базой данных закрыто"
        )


def main() -> None:
    """Главная функция приложения."""

    # Новые файлы на Linux создаются с закрытыми правами.
    if os.name == "posix":
        os.umask(0o077)

    setup_logging()

    try:
        asyncio.run(
            run()
        )

    except KeyboardInterrupt:
        logger.info(
            "Бот остановлен пользователем"
        )

    except Exception as error:
        # Не выводим текст исключения, поскольку он может
        # содержать конфиденциальную информацию.
        logger.critical(
            "Не удалось запустить или продолжить работу бота: %s",
            type(error).__name__,
        )

        raise SystemExit(1) from None


if __name__ == "__main__":
    main()