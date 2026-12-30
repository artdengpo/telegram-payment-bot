
"""Пользовательские обработчики Telegram-бота."""

import logging
import re
import time
import unicodedata

from datetime import datetime, timezone
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    Message,
    TelegramObject,
)

from pathlib import Path
from app.config import Settings
from app.database import Database
from app.keyboards import (
    CALLBACK_CONSENT_NO,
    CALLBACK_CONSENT_YES,
    CALLBACK_DELETE_NO,
    CALLBACK_DELETE_YES,
    CALLBACK_PAYMENT_DETAILS,
    CALLBACK_PAYMENT_HELP,
    consent_keyboard,
    delete_keyboard,
)
from app.payments import (
    details_text,
    help_text,
    show_payment_screen,
)
from app.states import Registration


logger = logging.getLogger(__name__)


NAME_MAX_LENGTH = 50
EMAIL_MAX_LENGTH = 254
THROTTLE_INTERVAL = 0.5
WELCOME_PHOTO_PATH = (
    Path(__file__).resolve().parent.parent
    / "assets"
    / "welcome.jpg"
)

NOT_COMMAND = ~F.text.startswith("/")


NAME_RE = re.compile(
    r"[^\W\d_]+(?:[ \-'’][^\W\d_]+)*",
    re.UNICODE,
)

EMAIL_RE = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"(?:"
    r"[A-Za-zА-Яа-яЁё0-9]"
    r"(?:[A-Za-zА-Яа-яЁё0-9-]{0,61}"
    r"[A-Za-zА-Яа-яЁё0-9])?"
    r"\."
    r")+"
    r"(?:"
    r"[A-Za-z]{2,63}"
    r"|[А-Яа-яЁё]{2,63}"
    r"|xn--[A-Za-z0-9-]{2,59}"
    r")",
    re.UNICODE,
)


REGISTRATION_STATES = {
    Registration.consent.state,
    Registration.last_name.state,
    Registration.first_name.state,
    Registration.email.state,
}


class ThrottleMiddleware(BaseMiddleware):
    """Ограничивает частоту обработки событий пользователя."""

    def __init__(
        self,
        interval: float = THROTTLE_INTERVAL,
    ) -> None:
        self.interval = interval
        self._last_event: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[
            [TelegramObject, dict[str, Any]],
            Awaitable[Any],
        ],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")

        if user is not None:
            now = time.monotonic()

            previous = self._last_event.get(
                user.id,
                0.0,
            )

            if now - previous < self.interval:
                if isinstance(event, CallbackQuery):
                    await event.answer(
                        "Не так быстро. Попробуйте чуть позже."
                    )

                return None

            self._last_event[user.id] = now

            if len(self._last_event) > 10000:
                self._last_event = {
                    user_id: timestamp
                    for user_id, timestamp in self._last_event.items()
                    if now - timestamp < 60
                }

        return await handler(event, data)


def clean_name(raw: str) -> str | None:
    """Нормализует и проверяет имя или фамилию."""

    if not isinstance(raw, str):
        return None

    value = unicodedata.normalize(
        "NFC",
        " ".join(raw.split()),
    )

    if not value:
        return None

    if len(value) > NAME_MAX_LENGTH:
        return None

    if not NAME_RE.fullmatch(value):
        return None

    return value


def clean_email(raw: str) -> str | None:
    """Проверяет длину и формат e-mail."""

    if not isinstance(raw, str):
        return None

    value = raw.strip()

    if not value or len(value) > EMAIL_MAX_LENGTH:
        return None

    if not EMAIL_RE.fullmatch(value):
        return None

    local_part, domain = value.rsplit("@", 1)

    if len(local_part) > 64:
        return None

    if (
        local_part.startswith(".")
        or local_part.endswith(".")
        or ".." in local_part
        or ".." in domain
    ):
        return None

    if any(character.isspace() for character in value):
        return None

    return value


async def remove_inline_keyboard(
    message: Message,
) -> None:
    """Удаляет inline-клавиатуру, если она ещё существует."""

    try:
        await message.edit_reply_markup(
            reply_markup=None,
        )
    except TelegramBadRequest:
        pass


def create_user_router() -> Router:
    """Создаёт маршрутизатор пользовательских обработчиков."""

    router = Router(name="user")

    router.message.filter(
        F.chat.type == ChatType.PRIVATE
    )

    router.callback_query.filter(
        F.message.chat.type == ChatType.PRIVATE
    )

    @router.message(CommandStart())
    async def start(
        message: Message,
        command: CommandObject,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
        """Приветствие с фотографией и отдельное сообщение согласия."""

        if message.from_user is None:
            return

        current_state = await state.get_state()

        # Не начинаем вторую анкету,
        # если первая ещё заполняется.
        if current_state in REGISTRATION_STATES:
            await message.answer(
                "Вы уже начали оформление заявки.\n\n"
                "Продолжите с того места, где остановились. "
                "Для отмены используйте /cancel."
            )
            return

        # Не создаём повторную заявку
        # зарегистрированному пользователю.
        if await db.has_user(message.from_user.id):
            await state.clear()

            await message.answer(
                "Вы уже оформляли заявку.\n\n"
                "Для повторного просмотра оплаты используйте /pay.\n"
                "Для удаления данных используйте /delete."
            )
            return

        await state.clear()

        source = (
            "site"
            if (command.args or "").strip().lower() == "site"
            else "direct"
        )

        # До согласия храним только источник запуска.
        await state.update_data(
            source=source,
        )

        await state.set_state(
            Registration.consent,
        )

        # Сначала отправляем приветствие с фотографией.
        if WELCOME_PHOTO_PATH.is_file():
            await message.answer_photo(
                photo=FSInputFile(WELCOME_PHOTO_PATH),
                caption=(
                    "Добро пожаловать!\n\n"
                    "Рады видеть вас. Для продолжения "
                    "ознакомьтесь с информацией "
                    "в следующем сообщении."
                ),
            )
        else:
            logger.warning(
                "Приветственная фотография не найдена: %s",
                WELCOME_PHOTO_PATH,
            )

            await message.answer(
                "Добро пожаловать!\n\n"
                "Рады видеть вас. Для продолжения "
                "ознакомьтесь с информацией "
                "в следующем сообщении."
            )

        # Затем отдельным сообщением отправляем согласие.
        await message.answer(
            "СОГЛАСИЕ НА ОБРАБОТКУ ПЕРСОНАЛЬНЫХ ДАННЫХ\n\n"
            f"Оператор: {settings.operator_name}\n\n"
            "Какие данные будут обрабатываться:\n"
            "• фамилия;\n"
            "• имя;\n"
            "• адрес электронной почты;\n"
            "• Telegram ID;\n"
            "• сведения об оформленной заявке и платеже.\n\n"
            "Цель обработки: оформление и сопровождение заявки, "
            "связь с заявителем и проверка поступления оплаты.\n\n"
            "Действия с данными: сбор, запись, систематизация, "
            "хранение, уточнение, использование и удаление.\n\n"
            "Срок хранения и порядок отзыва согласия указаны "
            "в политике обработки персональных данных.\n\n"
            f"Версия согласия: {settings.consent_version}\n\n"
            "Ознакомьтесь с политикой обработки персональных данных. "
            "Для продолжения необходимо дать отдельное согласие.",
            reply_markup=consent_keyboard(
                settings.privacy_policy_url,
            ),
        )

    @router.message(Command("cancel"))
    async def cancel(
        message: Message,
        state: FSMContext,
    ) -> None:
        """Отменяет пользовательское действие."""

        await state.clear()

        await message.answer(
            "Действие отменено.\n"
            "Чтобы начать заново, отправьте /start."
        )

    @router.message(Command("pay"))
    async def pay(
        message: Message,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
        """Повторно показывает экран оплаты."""

        await state.clear()

        if message.from_user is None:
            return

        if not await db.has_user(message.from_user.id):
            await message.answer(
                "Сначала необходимо оформить заявку через /start."
            )
            return

        await show_payment_screen(
            message,
            db,
            settings,
        )

    @router.message(Command("delete"))
    async def delete_request(
        message: Message,
        state: FSMContext,
    ) -> None:
        """Запрашивает подтверждение удаления данных."""

        await state.clear()

        await state.update_data(
            delete_confirmation=True,
        )

        await message.answer(
            "Вы действительно хотите отозвать согласие "
            "и удалить свою анкету вместе со связанными "
            "заявками из базы бота?",
            reply_markup=delete_keyboard(),
        )

    @router.callback_query(
        Registration.consent,
        F.data == CALLBACK_CONSENT_YES,
    )
    async def consent_yes(
        callback: CallbackQuery,
        state: FSMContext,
        settings: Settings,
    ) -> None:
        """Принимает согласие и только после этого начинает сбор ФИО."""

        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        data = await state.get_data()

        if data.get("source") not in {"site", "direct"}:
            await state.clear()

            await callback.answer(
                "Сессия устарела. Начните заново через /start.",
                show_alert=True,
            )
            return

        consent_at = datetime.now(
            timezone.utc
        ).isoformat(timespec="seconds")

        await state.update_data(
            consent_accepted=True,
            consent_version=settings.consent_version,
            consent_at=consent_at,
        )

        await state.set_state(
            Registration.last_name,
        )

        await callback.answer(
            "Согласие принято."
        )

        await remove_inline_keyboard(
            callback.message,
        )

        await callback.message.answer(
            "Спасибо. Согласие принято.\n\n"
            "Теперь можно заполнить заявку.\n"
            "Ваши данные будут сохранены после заполнения анкеты.\n\n"
            "Введите вашу фамилию:"
        )

    @router.callback_query(
        Registration.consent,
        F.data == CALLBACK_CONSENT_NO,
    )
    async def consent_no(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        """Обрабатывает отказ от согласия."""

        await state.clear()

        await callback.answer(
            "Вы отказались от обработки данных."
        )

        if not isinstance(callback.message, Message):
            return

        await remove_inline_keyboard(
            callback.message,
        )

        await callback.message.answer(
            "Без согласия оформить заявку невозможно.\n"
            "Фамилия, имя и e-mail не запрашивались "
            "и в базу бота не записаны.\n\n"
            "При необходимости вы можете начать заново "
            "командой /start."
        )

    @router.message(
        Registration.last_name,
        F.text,
        NOT_COMMAND,
    )
    async def last_name(
        message: Message,
        state: FSMContext,
    ) -> None:
        """Получает фамилию после принятия согласия."""

        value = clean_name(
            message.text or "",
        )

        if value is None:
            await message.answer(
                "Введите корректную фамилию.\n"
                "Разрешены буквы, пробел, дефис и апостроф.\n"
                f"Максимальная длина — {NAME_MAX_LENGTH} символов."
            )
            return

        await state.update_data(
            last_name=value,
        )

        await state.set_state(
            Registration.first_name,
        )

        await message.answer(
            "Введите ваше имя:"
        )

    @router.message(
        Registration.first_name,
        F.text,
        NOT_COMMAND,
    )
    async def first_name(
        message: Message,
        state: FSMContext,
    ) -> None:
        """Получает имя пользователя."""

        value = clean_name(
            message.text or "",
        )

        if value is None:
            await message.answer(
                "Введите корректное имя.\n"
                "Разрешены буквы, пробел, дефис и апостроф.\n"
                f"Максимальная длина — {NAME_MAX_LENGTH} символов."
            )
            return

        await state.update_data(
            first_name=value,
        )

        await state.set_state(
            Registration.email,
        )

        await message.answer(
            "Введите ваш e-mail:"
        )

    @router.message(
        Registration.email,
        F.text,
        NOT_COMMAND,
    )
    async def email(
        message: Message,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
        """Проверяет e-mail и сохраняет завершённую анкету."""

        value = clean_email(
            message.text or "",
        )

        if value is None:
            await message.answer(
                "Проверьте правильность e-mail.\n"
                "Пример: name@example.ru"
            )
            return

        data = await state.get_data()

        required_fields = {
            "source",
            "last_name",
            "first_name",
            "consent_accepted",
            "consent_version",
            "consent_at",
        }

        if not required_fields.issubset(data):
            await state.clear()

            await message.answer(
                "Не удалось восстановить анкету.\n"
                "Начните заново командой /start."
            )
            return

        if data.get("consent_accepted") is not True:
            await state.clear()

            await message.answer(
                "Согласие не подтверждено. "
                "Начните оформление заново через /start."
            )
            return

        if data["source"] not in {"site", "direct"}:
            await state.clear()

            await message.answer(
                "Некорректный источник заявки. "
                "Начните оформление заново через /start."
            )
            return

        try:
            await db.register(
                tg_id=message.from_user.id,
                last_name=data["last_name"],
                first_name=data["first_name"],
                email=value,
                source=data["source"],
                consent_version=data["consent_version"],
                amount_rub=settings.price_rub,
                consent_at=data["consent_at"],
            )

        except Exception as error:
            logger.error(
                "Ошибка сохранения анкеты: %s",
                type(error).__name__,
            )

            await message.answer(
                "Не удалось сохранить заявку. "
                "Проверьте данные и отправьте e-mail ещё раз."
            )
            return

        await state.clear()

        await message.answer(
            "Анкета успешно сохранена.\n"
            "Создан платёж со статусом pending — "
            "ожидает ручной проверки."
        )

        await show_payment_screen(
            message,
            db,
            settings,
        )

    @router.callback_query(
        F.data.in_(
            {
                CALLBACK_PAYMENT_DETAILS,
                CALLBACK_PAYMENT_HELP,
            }
        )
    )
    async def payment_info(
        callback: CallbackQuery,
        db: Database,
    ) -> None:
        """Показывает реквизиты или контакт поддержки."""

        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        if not await db.has_user(callback.from_user.id):
            await callback.answer(
                "Сначала оформите заявку через /start.",
                show_alert=True,
            )
            return

        await callback.answer()

        if callback.data == CALLBACK_PAYMENT_DETAILS:
            text = await details_text(db)
        else:
            text = await help_text(db)

        await callback.message.answer(
            text,
            parse_mode=ParseMode.HTML,
        )

    @router.callback_query(
        F.data.in_(
            {
                CALLBACK_DELETE_YES,
                CALLBACK_DELETE_NO,
            }
        )
    )
    async def delete_confirm(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
    ) -> None:
        """Подтверждает или отменяет удаление анкеты."""

        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        data = await state.get_data()

        if data.get("delete_confirmation") is not True:
            await callback.answer(
                "Кнопка устарела. Отправьте /delete заново.",
                show_alert=True,
            )
            return

        await state.clear()

        await callback.answer()

        await remove_inline_keyboard(
            callback.message,
        )

        if callback.data == CALLBACK_DELETE_YES:
            try:
                await db.delete_user(
                    callback.from_user.id,
                )

            except Exception as error:
                logger.error(
                    "Ошибка удаления данных: %s",
                    type(error).__name__,
                )

                await callback.message.answer(
                    "Не удалось выполнить удаление. "
                    "Попробуйте повторить команду /delete."
                )
                return

            await callback.message.answer(
                "Ваша анкета и связанные с ней платежи "
                "удалены из базы бота."
            )

        else:
            await callback.message.answer(
                "Удаление отменено. Данные не изменены."
            )

    @router.callback_query()
    async def stale_callback(
        callback: CallbackQuery,
    ) -> None:
        """Обрабатывает устаревшие и неизвестные кнопки."""

        await callback.answer(
            "Кнопка устарела. Начните заново через /start.",
            show_alert=True,
        )

    @router.message()
    async def fallback(
        message: Message,
    ) -> None:
        """Обрабатывает неизвестные сообщения."""

        await message.answer(
            "Не удалось распознать сообщение.\n\n"
            "Для начала работы отправьте /start.\n"
            "Для отмены используйте /cancel."
        )

    return router
