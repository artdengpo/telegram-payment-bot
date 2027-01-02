"""Пользовательские обработчики Telegram-бота."""

import html
import logging
import re
import time
import unicodedata

from datetime import datetime, timezone
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from aiogram import BaseMiddleware, Bot, F, Router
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

from app.config import Settings
from app.database import Database
from app.keyboards import (
    CALLBACK_CONSENT_NO,
    CALLBACK_CONSENT_YES,
    CALLBACK_REGISTRATION_PATRONYMIC_SKIP,
    CALLBACK_DELETE_NO,
    CALLBACK_DELETE_YES,
    CALLBACK_PAYMENT_DETAILS,
    CALLBACK_PAYMENT_HELP,
    CALLBACK_PAYMENT_QR_HELP,
    CALLBACK_PAYMENT_SBP_HELP,
    CALLBACK_BUY_ONE,
    CALLBACK_BUY_MULTIPLE,
    CALLBACK_MY_ORDERS,
    CALLBACK_ORDER_OPEN_PREFIX,
    CALLBACK_PARTICIPANT_ME,
    CALLBACK_PARTICIPANT_OTHER,
    CALLBACK_PATRONYMIC_SKIP,
    CALLBACK_ORDER_CONFIRM,
    CALLBACK_ORDER_CANCEL,
    CALLBACK_RECEIPT_START_PREFIX,
    CALLBACK_RECEIPT_STATUS,
    consent_keyboard,
    delete_keyboard,
    user_menu_keyboard,
    user_orders_keyboard,
    ticket_count_keyboard,
    participant_type_keyboard,
    registration_patronymic_keyboard,
    skip_patronymic_keyboard,
    phone_request_keyboard,
    remove_reply_keyboard,
    order_confirm_keyboard,
    admin_payment_review_keyboard,
)
from app.payments import (
    details_text,
    help_text,
    qr_instructions_text,
    sbp_instructions_text,
    show_order_payment_screen,
)
from app.states import Registration, OrderFlow


logger = logging.getLogger(__name__)


NAME_MAX_LENGTH = 50
EMAIL_MAX_LENGTH = 254
THROTTLE_INTERVAL = 0.5
MAX_TICKETS_PER_ORDER = 10
MAX_RECEIPT_SIZE = 10 * 1024 * 1024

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
    Registration.patronymic.state,
    Registration.phone.state,
    Registration.email.state,
}

ORDER_STATES = {
    OrderFlow.waiting_ticket_count.state,
    OrderFlow.waiting_participant_type.state,
    OrderFlow.waiting_last_name.state,
    OrderFlow.waiting_first_name.state,
    OrderFlow.waiting_patronymic.state,
    OrderFlow.waiting_confirmation.state,
    OrderFlow.waiting_receipt.state,
}


# ============================================================
# ПРОВЕРКА ДАННЫХ
# ============================================================

def clean_name(raw: str) -> str | None:
    """Проверяет имя, фамилию или отчество."""

    if not isinstance(raw, str):
        return None

    value = unicodedata.normalize(
        "NFC",
        " ".join(raw.split()),
    )

    if not value or len(value) > NAME_MAX_LENGTH:
        return None

    if not NAME_RE.fullmatch(value):
        return None

    return value


def clean_email(raw: str) -> str | None:
    """Проверяет e-mail."""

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


def clean_phone(raw: str) -> str | None:
    """Проверяет и нормализует номер телефона."""

    if not isinstance(raw, str):
        return None

    digits = re.sub(r"\D", "", raw)

    if len(digits) == 10:
        digits = "7" + digits
    elif len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]

    if not 10 <= len(digits) <= 15:
        return None

    return "+" + digits


async def remove_inline_keyboard(
    message: Message,
) -> None:
    """Убирает inline-кнопки."""

    try:
        await message.edit_reply_markup(
            reply_markup=None,
        )
    except TelegramBadRequest:
        pass


def participant_full_name(
    participant: dict[str, Any],
) -> str:
    """Формирует ФИО участника."""

    return " ".join(
        item
        for item in (
            participant.get("last_name"),
            participant.get("first_name"),
            participant.get("patronymic"),
        )
        if item
    )


def order_preview(
    participants: list[dict[str, Any]],
    price_rub: int,
) -> str:
    """Формирует итоговый список заказа."""

    lines = [
        "<b>Проверьте заказ</b>",
        "",
    ]

    for index, participant in enumerate(
        participants,
        start=1,
    ):
        lines.append(
            f"{index}. {html.escape(participant_full_name(participant))}"
        )

    total = len(participants) * price_rub

    lines.extend([
        "",
        f"Количество билетов: <b>{len(participants)}</b>",
        f"Цена одного билета: <b>{price_rub} ₽</b>",
        f"Итого: <b>{total} ₽</b>",
        "",
        "Если всё правильно, нажмите кнопку подтверждения.",
    ])

    return "\n".join(lines)


def receipt_caption(
    payment: dict[str, Any],
) -> str:
    """Формирует информацию для администратора."""

    buyer = " ".join(
        item
        for item in (
            payment.get("buyer_last_name"),
            payment.get("buyer_first_name"),
        )
        if item
    )

    participant = participant_full_name(payment)

    return (
        "<b>Новый чек на проверку</b>\n\n"
        f"Платёж: №{payment['payment_id']}\n"
        f"Заказ: №{payment['order_id']}\n"
        f"Сумма: {payment['amount_rub']} ₽\n\n"
        f"Покупатель: {html.escape(buyer)}\n"
        f"Телефон: {html.escape(payment.get('buyer_phone') or 'не указан')}\n"
        f"E-mail: {html.escape(payment.get('buyer_email') or 'не указан')}\n\n"
        f"Участник: {html.escape(participant or 'не указан')}\n"
        f"Билет: №{payment.get('position')}\n\n"
        "Перед подтверждением проверьте реальное поступление "
        "денег в Точка Банке."
    )


# ============================================================
# ОГРАНИЧЕНИЕ ЧАСТОТЫ
# ============================================================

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


# ============================================================
# ПОЛЬЗОВАТЕЛЬСКИЙ МАРШРУТИЗАТОР
# ============================================================

def create_user_router() -> Router:
    router = Router(name="user")

    router.message.filter(
        F.chat.type == ChatType.PRIVATE
    )

    router.callback_query.filter(
        F.message.chat.type == ChatType.PRIVATE
    )

    # --------------------------------------------------------
    # НАЧАЛО РЕГИСТРАЦИИ
    # --------------------------------------------------------

    @router.message(CommandStart())
    async def start(
        message: Message,
        command: CommandObject,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
        if message.from_user is None:
            return

        current_state = await state.get_state()

        if current_state in REGISTRATION_STATES:
            await message.answer(
                "Вы уже начали регистрацию. "
                "Продолжите с того места, где остановились. "
                "Для отмены отправьте /cancel."
            )
            return

        if current_state in ORDER_STATES:
            await message.answer(
                "Вы уже оформляете заказ. "
                "Продолжите оформление или отправьте /cancel."
            )
            return

        existing_user = await db.get_user(message.from_user.id)

        if existing_user is not None:
            accepted_version = str(
                existing_user.get("consent_version") or ""
            )

            if accepted_version != settings.consent_version:
                await state.clear()
                await state.update_data(
                    source=existing_user["source"],
                    consent_renewal=True,
                )
                await state.set_state(Registration.consent)

                await message.answer(
                    "Политика обработки персональных данных обновилась. "
                    "Перед продолжением необходимо принять новую версию."
                )
                await message.answer(
                    "Перед оформлением заявки нужно согласие "
                    "на обработку персональных данных.\n\n"
                    f"<b>Оператор:</b> {html.escape(settings.operator_name)}\n\n"
                    "<b>Данные:</b> фамилия, имя, отчество (если указано), "
                    "номер телефона, e-mail и Telegram ID.\n\n"
                    "<b>Цель:</b> оформление заявки, связь с вами, "
                    "организация участия и учёт оплаты.\n\n"
                    "Порядок обработки, сроки хранения и отзыв согласия "
                    "описаны в политике по кнопке ниже.\n\n"
                    f"Версия согласия: {html.escape(settings.consent_version)}\n\n"
                    "Нажмите «Согласен», чтобы продолжить.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=consent_keyboard(
                        settings.privacy_policy_url,
                    ),
                )
                return

            await state.clear()
            await message.answer(
                "Ваши данные уже сохранены.\n"
                "Что хотите сделать?",
                reply_markup=user_menu_keyboard(),
            )
            return

        await state.clear()

        source = (
            "site"
            if (command.args or "").strip().lower() == "site"
            else "direct"
        )

        await state.update_data(
            source=source,
        )

        await state.set_state(
            Registration.consent,
        )

        if WELCOME_PHOTO_PATH.is_file():
            await message.answer_photo(
                photo=FSInputFile(WELCOME_PHOTO_PATH),
                caption="Добро пожаловать! Рады видеть вас 😊",
            )
        else:
            await message.answer(
                "Добро пожаловать! Рады видеть вас 😊"
            )

        await message.answer(
            "Перед оформлением заявки нужно согласие "
            "на обработку персональных данных.\n\n"
            f"<b>Оператор:</b> {html.escape(settings.operator_name)}\n\n"
            "<b>Данные:</b> фамилия, имя, отчество (если указано), "
            "номер телефона, e-mail и Telegram ID.\n\n"
            "<b>Цель:</b> оформление заявки, связь с вами, "
            "организация участия и учёт оплаты.\n\n"
            "Порядок обработки, сроки хранения и отзыв согласия "
            "описаны в политике по кнопке ниже.\n\n"
            f"Версия согласия: {html.escape(settings.consent_version)}\n\n"
            "Нажмите «Согласен», чтобы продолжить.",
            parse_mode=ParseMode.HTML,
            reply_markup=consent_keyboard(
                settings.privacy_policy_url,
            ),
        )

    # --------------------------------------------------------
    # ОТМЕНА
    # --------------------------------------------------------

    @router.message(Command("cancel"))
    async def cancel(
        message: Message,
        state: FSMContext,
    ) -> None:
        await state.clear()

        await message.answer(
            "Действие отменено.\n"
            "Чтобы начать заново, отправьте /start.",
            reply_markup=remove_reply_keyboard(),
        )

    @router.callback_query(
        F.data == CALLBACK_ORDER_CANCEL
    )
    async def order_cancel(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        await state.clear()
        await callback.answer("Оформление отменено.")

        if isinstance(callback.message, Message):
            await remove_inline_keyboard(callback.message)

            await callback.message.answer(
                "Заказ не создан. "
                "Чтобы попробовать снова, отправьте /start."
            )

    # --------------------------------------------------------
    # СОГЛАСИЕ
    # --------------------------------------------------------

    @router.callback_query(
        Registration.consent,
        F.data == CALLBACK_CONSENT_YES,
    )
    async def consent_yes(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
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
                "Сессия устарела. Начните заново.",
                show_alert=True,
            )
            return

        consent_at = datetime.now(
            timezone.utc
        ).isoformat(timespec="seconds")

        if data.get("consent_renewal") is True:
            updated = await db.update_user_consent(
                callback.from_user.id,
                settings.consent_version,
                consent_at,
            )

            if not updated:
                await state.clear()
                await callback.answer(
                    "Не удалось обновить согласие. Начните заново.",
                    show_alert=True,
                )
                return

            await state.clear()
            await callback.answer("Новая версия согласия принята.")
            await remove_inline_keyboard(callback.message)
            await callback.message.answer(
                "Спасибо! Согласие обновлено. Ваши данные сохранены.",
                reply_markup=user_menu_keyboard(),
            )
            return

        await state.update_data(
            consent_accepted=True,
            consent_version=settings.consent_version,
            consent_at=consent_at,
        )

        await state.set_state(
            Registration.last_name,
        )

        await callback.answer("Согласие принято.")
        await remove_inline_keyboard(callback.message)

        await callback.message.answer(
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
        await state.clear()
        await callback.answer("Вы отказались от обработки данных.")

        if isinstance(callback.message, Message):
            await remove_inline_keyboard(callback.message)

            await callback.message.answer(
                "Без согласия оформить заявку невозможно. "
                "Ваши данные анкеты не были сохранены."
            )

    # --------------------------------------------------------
    # ФАМИЛИЯ ПОКУПАТЕЛЯ
    # --------------------------------------------------------

    @router.message(
        Registration.last_name,
        F.text,
        NOT_COMMAND,
    )
    async def registration_last_name(
        message: Message,
        state: FSMContext,
    ) -> None:
        value = clean_name(message.text or "")

        if value is None:
            await message.answer("Введите корректную фамилию.")
            return

        await state.update_data(last_name=value)
        await state.set_state(Registration.first_name)

        await message.answer("Введите ваше имя:")

    # --------------------------------------------------------
    # ИМЯ ПОКУПАТЕЛЯ
    # --------------------------------------------------------

    @router.message(
        Registration.first_name,
        F.text,
        NOT_COMMAND,
    )
    async def registration_first_name(
        message: Message,
        state: FSMContext,
    ) -> None:
        value = clean_name(message.text or "")

        if value is None:
            await message.answer("Введите корректное имя.")
            return

        await state.update_data(first_name=value)
        await state.set_state(Registration.patronymic)

        await message.answer(
            "Введите ваше отчество или нажмите «Пропустить»:",
            reply_markup=registration_patronymic_keyboard(),
        )

    # --------------------------------------------------------
    # ОТЧЕСТВО ПОКУПАТЕЛЯ
    # --------------------------------------------------------

    @router.message(
        Registration.patronymic,
        F.text,
        NOT_COMMAND,
    )
    async def registration_patronymic(
        message: Message,
        state: FSMContext,
    ) -> None:
        value = clean_name(message.text or "")

        if value is None:
            await message.answer(
                "Введите корректное отчество "
                "или нажмите «Пропустить».",
                reply_markup=registration_patronymic_keyboard(),
            )
            return

        await state.update_data(patronymic=value)
        await state.set_state(Registration.phone)

        await message.answer(
            "Теперь поделитесь номером телефона.",
            reply_markup=phone_request_keyboard(),
        )

    @router.callback_query(
        Registration.patronymic,
        F.data == CALLBACK_REGISTRATION_PATRONYMIC_SKIP,
    )
    async def registration_patronymic_skip(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer()
            return

        await state.update_data(patronymic=None)
        await state.set_state(Registration.phone)

        await callback.answer("Отчество пропущено.")
        await remove_inline_keyboard(callback.message)

        await callback.message.answer(
            "Теперь поделитесь номером телефона.",
            reply_markup=phone_request_keyboard(),
        )

    # --------------------------------------------------------
    # ТЕЛЕФОН ПОКУПАТЕЛЯ
    # --------------------------------------------------------

    async def save_phone_and_ask_email(
        message: Message,
        state: FSMContext,
        phone: str,
    ) -> None:
        await state.update_data(phone=phone)
        await state.set_state(Registration.email)

        await message.answer(
            "Введите ваш e-mail:",
            reply_markup=remove_reply_keyboard(),
        )

    @router.message(
        Registration.phone,
        F.contact,
    )
    async def registration_phone_contact(
        message: Message,
        state: FSMContext,
    ) -> None:
        if message.from_user is None:
            return

        contact = message.contact

        # Не принимаем чужой контакт вместо номера владельца аккаунта.
        if contact.user_id != message.from_user.id:
            await message.answer(
                "Пожалуйста, отправьте именно свой номер "
                "через кнопку Telegram."
            )
            return

        phone = clean_phone(contact.phone_number)

        if phone is None:
            await message.answer(
                "Не удалось распознать номер. "
                "Попробуйте ещё раз."
            )
            return

        await save_phone_and_ask_email(
            message,
            state,
            phone,
        )

    @router.message(
        Registration.phone,
        F.text,
        NOT_COMMAND,
    )
    async def registration_phone_text(
        message: Message,
        state: FSMContext,
    ) -> None:
        phone = clean_phone(message.text or "")

        if phone is None:
            await message.answer(
                "Не удалось распознать номер телефона.\n"
                "Нажмите кнопку отправки контакта "
                "или введите номер вручную."
            )
            return

        await save_phone_and_ask_email(
            message,
            state,
            phone,
        )

    # --------------------------------------------------------
    # E-MAIL И СОХРАНЕНИЕ ПОКУПАТЕЛЯ
    # --------------------------------------------------------

    @router.message(
        Registration.email,
        F.text,
        NOT_COMMAND,
    )
    async def registration_email(
        message: Message,
        state: FSMContext,
        db: Database,
    ) -> None:
        if message.from_user is None:
            return

        email = clean_email(message.text or "")

        if email is None:
            await message.answer(
                "Проверьте e-mail.\n"
                "Пример: name@example.ru"
            )
            return

        data = await state.get_data()

        required = {
            "source",
            "last_name",
            "first_name",
            "phone",
            "consent_accepted",
            "consent_version",
            "consent_at",
        }

        if not required.issubset(data):
            await state.clear()
            await message.answer(
                "Не удалось восстановить анкету. "
                "Начните заново через /start."
            )
            return

        if data.get("consent_accepted") is not True:
            await state.clear()
            await message.answer(
                "Согласие не подтверждено. "
                "Начните заново через /start."
            )
            return

        try:
            await db.register(
                tg_id=message.from_user.id,
                last_name=data["last_name"],
                first_name=data["first_name"],
                patronymic=data.get("patronymic"),
                phone=data["phone"],
                email=email,
                source=data["source"],
                consent_version=data["consent_version"],
                consent_at=data["consent_at"],
            )

        except Exception as error:
            logger.error(
                "Ошибка сохранения анкеты: %s",
                type(error).__name__,
            )

            await message.answer(
                "Не удалось сохранить данные. "
                "Попробуйте отправить e-mail ещё раз."
            )
            return

        await state.clear()

        await message.answer(
            "Отлично! Данные сохранены.\n"
            "Теперь можно выбрать билеты.",
            reply_markup=user_menu_keyboard(),
        )

    # --------------------------------------------------------
    # ПОКУПКА ОДНОГО БИЛЕТА
    # --------------------------------------------------------

    async def begin_order(
        message: Message,
        state: FSMContext,
        count: int,
    ) -> None:
        if not 1 <= count <= MAX_TICKETS_PER_ORDER:
            await message.answer(
                "Можно оформить от 1 до 10 билетов."
            )
            return

        await state.clear()

        await state.update_data(
            ticket_count=count,
            participant_index=1,
            participants=[],
            self_added=False,
        )

        await ask_participant_type(
            message,
            state,
        )

    async def ask_participant_type(
        message: Message,
        state: FSMContext,
    ) -> None:
        data = await state.get_data()

        index = int(data.get("participant_index", 1))
        count = int(data.get("ticket_count", 1))

        await state.set_state(
            OrderFlow.waiting_participant_type,
        )

        await message.answer(
            f"<b>Билет {index} из {count}</b>\n\n"
            "Для кого оформляем билет?",
            parse_mode=ParseMode.HTML,
            reply_markup=participant_type_keyboard(),
        )

    async def add_participant(
        message: Message,
        state: FSMContext,
        settings: Settings,
        participant: dict[str, Any],
    ) -> None:
        data = await state.get_data()
        participants = data.get("participants", [])

        if not isinstance(participants, list):
            await state.clear()
            await message.answer(
                "Не удалось восстановить заказ. Начните заново."
            )
            return

        participants.append(participant)

        await state.update_data(
            participants=participants,
        )

        count = int(data.get("ticket_count", 1))

        if len(participants) == count:
            await state.set_state(
                OrderFlow.waiting_confirmation,
            )

            await message.answer(
                order_preview(
                    participants,
                    settings.price_rub,
                ),
                parse_mode=ParseMode.HTML,
                reply_markup=order_confirm_keyboard(),
            )
            return

        await state.update_data(
            participant_index=len(participants) + 1,
        )

        await ask_participant_type(
            message,
            state,
        )

    @router.callback_query(
        F.data == CALLBACK_BUY_ONE
    )
    async def buy_one(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
    ) -> None:
        if not await db.has_user(callback.from_user.id):
            await callback.answer(
                "Сначала пройдите регистрацию через /start.",
                show_alert=True,
            )
            return

        if not isinstance(callback.message, Message):
            await callback.answer()
            return

        await callback.answer()

        await begin_order(
            callback.message,
            state,
            1,
        )

    @router.callback_query(
        F.data == CALLBACK_BUY_MULTIPLE
    )
    async def buy_multiple(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
    ) -> None:
        if not await db.has_user(callback.from_user.id):
            await callback.answer(
                "Сначала пройдите регистрацию через /start.",
                show_alert=True,
            )
            return

        await state.clear()
        await state.set_state(
            OrderFlow.waiting_ticket_count,
        )

        await callback.answer()

        if isinstance(callback.message, Message):
            await callback.message.answer(
                "Сколько билетов хотите приобрести?",
                reply_markup=ticket_count_keyboard(),
            )

    @router.callback_query(
        OrderFlow.waiting_ticket_count,
        F.data.startswith("order:count:"),
    )
    async def choose_ticket_count(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer()
            return

        try:
            count = int(
                (callback.data or "").rsplit(":", 1)[1]
            )
        except (ValueError, IndexError):
            await callback.answer(
                "Некорректное количество.",
                show_alert=True,
            )
            return

        if not 2 <= count <= MAX_TICKETS_PER_ORDER:
            await callback.answer(
                "Выберите от 2 до 10 билетов.",
                show_alert=True,
            )
            return

        await callback.answer()

        await begin_order(
            callback.message,
            state,
            count,
        )

    # --------------------------------------------------------
    # УЧАСТНИК: ПОКУПАТЕЛЬ
    # --------------------------------------------------------

    @router.callback_query(
        OrderFlow.waiting_participant_type,
        F.data == CALLBACK_PARTICIPANT_ME,
    )
    async def participant_me(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer()
            return

        data = await state.get_data()

        if data.get("self_added"):
            await callback.answer(
                "Ваши данные уже добавлены в этот заказ.",
                show_alert=True,
            )
            return

        profile = await db.get_user(
            callback.from_user.id,
        )

        if profile is None:
            await state.clear()
            await callback.answer(
                "Анкета не найдена. Начните заново.",
                show_alert=True,
            )
            return

        participant = {
            "last_name": profile["last_name"],
            "first_name": profile["first_name"],
            "patronymic": profile.get("patronymic"),
        }

        await state.update_data(
            self_added=True,
        )

        await callback.answer("Ваши данные добавлены.")

        await add_participant(
            callback.message,
            state,
            settings,
            participant,
        )

    # --------------------------------------------------------
    # УЧАСТНИК: ДРУГОЙ ЧЕЛОВЕК
    # --------------------------------------------------------

    @router.callback_query(
        OrderFlow.waiting_participant_type,
        F.data == CALLBACK_PARTICIPANT_OTHER,
    )
    async def participant_other(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer()
            return

        data = await state.get_data()

        index = int(data.get("participant_index", 1))
        count = int(data.get("ticket_count", 1))

        await state.set_state(
            OrderFlow.waiting_last_name,
        )

        await callback.answer()

        await callback.message.answer(
            f"Участник {index} из {count}.\n\n"
            "Введите фамилию:"
        )

    @router.message(
        OrderFlow.waiting_last_name,
        F.text,
        NOT_COMMAND,
    )
    async def participant_last_name(
        message: Message,
        state: FSMContext,
    ) -> None:
        value = clean_name(message.text or "")

        if value is None:
            await message.answer("Введите корректную фамилию.")
            return

        await state.update_data(
            current_last_name=value,
        )

        await state.set_state(
            OrderFlow.waiting_first_name,
        )

        await message.answer("Введите имя:")

    @router.message(
        OrderFlow.waiting_first_name,
        F.text,
        NOT_COMMAND,
    )
    async def participant_first_name(
        message: Message,
        state: FSMContext,
    ) -> None:
        value = clean_name(message.text or "")

        if value is None:
            await message.answer("Введите корректное имя.")
            return

        await state.update_data(
            current_first_name=value,
        )

        await state.set_state(
            OrderFlow.waiting_patronymic,
        )

        await message.answer(
            "Введите отчество или нажмите «Пропустить»:",
            reply_markup=skip_patronymic_keyboard(),
        )

    @router.message(
        OrderFlow.waiting_patronymic,
        F.text,
        NOT_COMMAND,
    )
    async def participant_patronymic(
        message: Message,
        state: FSMContext,
        settings: Settings,
    ) -> None:
        value = clean_name(message.text or "")

        if value is None:
            await message.answer(
                "Введите корректное отчество "
                "или нажмите «Пропустить».",
                reply_markup=skip_patronymic_keyboard(),
            )
            return

        data = await state.get_data()

        participant = {
            "last_name": data["current_last_name"],
            "first_name": data["current_first_name"],
            "patronymic": value,
        }

        await add_participant(
            message,
            state,
            settings,
            participant,
        )

    @router.callback_query(
        OrderFlow.waiting_patronymic,
        F.data == CALLBACK_PATRONYMIC_SKIP,
    )
    async def participant_patronymic_skip(
        callback: CallbackQuery,
        state: FSMContext,
        settings: Settings,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer()
            return

        data = await state.get_data()

        participant = {
            "last_name": data["current_last_name"],
            "first_name": data["current_first_name"],
            "patronymic": None,
        }

        await callback.answer("Отчество пропущено.")
        await remove_inline_keyboard(callback.message)

        await add_participant(
            callback.message,
            state,
            settings,
            participant,
        )

    # --------------------------------------------------------
    # ПОДТВЕРЖДЕНИЕ И СОЗДАНИЕ ЗАКАЗА
    # --------------------------------------------------------

    @router.callback_query(
        OrderFlow.waiting_confirmation,
        F.data == CALLBACK_ORDER_CONFIRM,
    )
    async def order_confirm(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer()
            return

        data = await state.get_data()
        participants = data.get("participants", [])
        ticket_count = int(data.get("ticket_count", 0))

        if (
            not isinstance(participants, list)
            or not 1 <= ticket_count <= MAX_TICKETS_PER_ORDER
            or len(participants) != ticket_count
        ):
            await state.clear()
            await callback.answer(
                "Не удалось проверить заказ.",
                show_alert=True,
            )
            return

        try:
            order_id = await db.create_order(
                tg_id=callback.from_user.id,
                participants=participants,
                price_per_ticket_rub=settings.price_rub,
            )

        except Exception as error:
            logger.error(
                "Ошибка создания заказа: %s",
                type(error).__name__,
            )
            await callback.answer(
                "Не удалось создать заказ. Попробуйте позже.",
                show_alert=True,
            )
            return

        await state.clear()
        await callback.answer("Заказ создан.")
        await remove_inline_keyboard(callback.message)

        await callback.message.answer(
            f"✅ Заказ №{order_id} создан!\n\n"
            f"Билетов: {ticket_count}\n"
            f"Сумма: {ticket_count * settings.price_rub} ₽."
        )

        if ticket_count > 1:
            await callback.message.answer(
                f"Оплатите каждый билет отдельным платежом "
                f"по {settings.price_rub} ₽.\n"
                "Для каждого платежа отправьте отдельный чек."
            )

        await show_order_payment_screen(
            callback.message,
            db,
            settings,
            order_id,
            callback.from_user.id,
        )

    # --------------------------------------------------------
    # МОИ ЗАКАЗЫ
    # --------------------------------------------------------

    async def show_user_orders(
        message: Message,
        db: Database,
        tg_id: int,
    ) -> None:
        orders = await db.get_user_orders(tg_id)

        if not orders:
            await message.answer(
                "У вас пока нет заказов.",
                reply_markup=user_menu_keyboard(),
            )
            return

        await message.answer(
            "Ваши заказы. Выберите нужный:",
            reply_markup=user_orders_keyboard(orders),
        )

    @router.callback_query(
        F.data == CALLBACK_MY_ORDERS
    )
    async def my_orders(
        callback: CallbackQuery,
        db: Database,
    ) -> None:
        await callback.answer()

        if isinstance(callback.message, Message):
            await show_user_orders(
                callback.message,
                db,
                callback.from_user.id,
            )

    @router.callback_query(
        F.data.startswith(f"{CALLBACK_ORDER_OPEN_PREFIX}:")
    )
    async def open_order(
        callback: CallbackQuery,
        db: Database,
        settings: Settings,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer()
            return

        try:
            order_id = int(
                (callback.data or "").rsplit(":", 1)[1]
            )
        except (ValueError, IndexError):
            await callback.answer(
                "Некорректный номер заказа.",
                show_alert=True,
            )
            return

        await callback.answer()

        await show_order_payment_screen(
            callback.message,
            db,
            settings,
            order_id,
            callback.from_user.id,
        )

    # --------------------------------------------------------
    # КОМАНДА /PAY
    # --------------------------------------------------------

    @router.message(Command("pay"))
    async def pay(
        message: Message,
        state: FSMContext,
        db: Database,
    ) -> None:
        await state.clear()

        if message.from_user is None:
            return

        if not await db.has_user(message.from_user.id):
            await message.answer(
                "Сначала пройдите регистрацию через /start."
            )
            return

        await show_user_orders(
            message,
            db,
            message.from_user.id,
        )

    # --------------------------------------------------------
    # ПРОСМОТР ВЫДАННЫХ БИЛЕТОВ
    # --------------------------------------------------------

    @router.message(Command("tickets"))
    async def tickets(
        message: Message,
        db: Database,
    ) -> None:
        if message.from_user is None:
            return

        items = await db.get_user_tickets(
            message.from_user.id,
        )

        if not items:
            await message.answer(
                "Пока нет оплаченных билетов."
            )
            return

        for item in items:
            full_name = participant_full_name(item)

            await message.answer(
                "🎟 <b>Ваш билет</b>\n\n"
                f"Заказ: №{item['order_id']}\n"
                f"Участник: {html.escape(full_name)}\n"
                f"Билет: №{item['position']}\n"
                f"Номер: <code>{html.escape(item['ticket_code'])}</code>\n\n"
                "Сохраните этот номер для входа.",
                parse_mode=ParseMode.HTML,
            )

    # --------------------------------------------------------
    # НАЧАЛО ОТПРАВКИ ЧЕКА
    # --------------------------------------------------------

    @router.callback_query(
        F.data.startswith(f"{CALLBACK_RECEIPT_START_PREFIX}:")
    )
    async def receipt_start(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
    ) -> None:
        try:
            payment_id = int(
                (callback.data or "").rsplit(":", 1)[1]
            )
        except (ValueError, IndexError):
            await callback.answer(
                "Некорректный номер платежа.",
                show_alert=True,
            )
            return

        payment = await db.get_payment_for_user(
            payment_id,
            callback.from_user.id,
        )

        if payment is None or payment["payment_status"] != "pending":
            await callback.answer(
                "Платёж не найден или уже оплачен.",
                show_alert=True,
            )
            return

        if payment["receipt_status"] == "submitted":
            await callback.answer(
                "Чек уже отправлен на проверку.",
                show_alert=True,
            )
            return

        await state.clear()
        await state.set_state(
            OrderFlow.waiting_receipt,
        )
        await state.update_data(
            receipt_payment_id=payment_id,
        )

        await callback.answer()

        if isinstance(callback.message, Message):
            await callback.message.answer(
                f"Отправьте чек за билет №{payment['position']}.\n\n"
                "Можно отправить фотографию или PDF-файл.\n"
                "Проверьте, чтобы на чеке были видны сумма и дата платежа.\n\n"
                "Для отмены отправьте /cancel."
            )

    @router.callback_query(
        F.data == CALLBACK_RECEIPT_STATUS
    )
    async def receipt_status(
        callback: CallbackQuery,
    ) -> None:
        await callback.answer(
            "Чек уже отправлен. Дождитесь проверки администратора.",
            show_alert=True,
        )

    # --------------------------------------------------------
    # ПОЛУЧЕНИЕ ЧЕКА
    # --------------------------------------------------------

    @router.message(
        OrderFlow.waiting_receipt,
        F.photo | F.document,
    )
    async def receive_receipt(
        message: Message,
        state: FSMContext,
        bot: Bot,
        db: Database,
        settings: Settings,
    ) -> None:
        if message.from_user is None:
            return

        data = await state.get_data()
        payment_id = data.get("receipt_payment_id")

        if not isinstance(payment_id, int):
            await state.clear()
            await message.answer(
                "Не удалось определить платёж. Откройте заказ через /pay."
            )
            return

        if message.photo:
            media = message.photo[-1]

            if media.file_size and media.file_size > MAX_RECEIPT_SIZE:
                await message.answer(
                    "Файл слишком большой. Максимальный размер — 10 МБ."
                )
                return

            file_id = media.file_id
            file_type = "photo"

        else:
            document = message.document

            if document is None:
                return

            if (
                document.file_size
                and document.file_size > MAX_RECEIPT_SIZE
            ):
                await message.answer(
                    "Файл слишком большой. Максимальный размер — 10 МБ."
                )
                return

            mime_type = document.mime_type or ""

            if mime_type not in {
                "application/pdf",
                "image/jpeg",
                "image/png",
            }:
                await message.answer(
                    "Принимаются только PDF, JPG и PNG."
                )
                return

            file_id = document.file_id
            file_type = "document"

        try:
            saved = await db.save_receipt(
                payment_id=payment_id,
                tg_id=message.from_user.id,
                file_id=file_id,
                file_type=file_type,
            )

        except Exception as error:
            logger.error(
                "Ошибка сохранения чека: %s",
                type(error).__name__,
            )

            await message.answer(
                "Не удалось сохранить чек. Попробуйте отправить его ещё раз."
            )
            return

        if not saved:
            await message.answer(
                "Этот платёж уже оплачен или чек отправлен ранее."
            )
            await state.clear()
            return

        payment = await db.get_payment_review(
            payment_id,
        )

        if payment is None:
            await state.clear()
            await message.answer(
                "Чек сохранён, но не удалось загрузить информацию о платеже."
            )
            return

        caption = receipt_caption(payment)
        keyboard = admin_payment_review_keyboard(payment_id)

        try:
            if file_type == "photo":
                await bot.send_photo(
                    chat_id=settings.admin_chat_id,
                    photo=file_id,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard,
                )
            else:
                await bot.send_document(
                    chat_id=settings.admin_chat_id,
                    document=file_id,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard,
                )

            admin_notified = True

        except Exception as error:
            logger.error(
                "Не удалось отправить чек администратору: %s",
                type(error).__name__,
            )
            admin_notified = False

        await state.clear()

        if admin_notified:
            await message.answer(
                "✅ Чек отправлен администратору.\n"
                "После проверки вы получите билет."
            )
        else:
            await message.answer(
                "Чек сохранён, но уведомление администратору не отправилось. "
                "Пожалуйста, свяжитесь с поддержкой."
            )

        if payment["order_id"] is not None:
            await show_order_payment_screen(
                message,
                db,
                settings,
                int(payment["order_id"]),
                message.from_user.id,
            )

    @router.message(
        OrderFlow.waiting_receipt
    )
    async def receipt_wrong_file(
        message: Message,
    ) -> None:
        await message.answer(
            "Пожалуйста, отправьте фотографию чека или PDF-файл.\n"
            "Для отмены отправьте /cancel."
        )

    # --------------------------------------------------------
    # РЕКВИЗИТЫ И ИНСТРУКЦИИ
    # --------------------------------------------------------

    @router.callback_query(
        F.data.in_(
            {
                CALLBACK_PAYMENT_DETAILS,
                CALLBACK_PAYMENT_HELP,
                CALLBACK_PAYMENT_QR_HELP,
                CALLBACK_PAYMENT_SBP_HELP,
            }
        )
    )
    async def payment_info(
        callback: CallbackQuery,
        db: Database,
    ) -> None:
        await callback.answer()

        if callback.data == CALLBACK_PAYMENT_DETAILS:
            text = await details_text(db)

        elif callback.data == CALLBACK_PAYMENT_QR_HELP:
            text = qr_instructions_text()

        elif callback.data == CALLBACK_PAYMENT_SBP_HELP:
            text = sbp_instructions_text()

        else:
            text = await help_text(db)

        if isinstance(callback.message, Message):
            await callback.message.answer(
                text,
                parse_mode=ParseMode.HTML,
            )

    # --------------------------------------------------------
    # УДАЛЕНИЕ ПЕРСОНАЛЬНЫХ ДАННЫХ
    # --------------------------------------------------------

    @router.message(Command("delete"))
    async def delete_request(
        message: Message,
        state: FSMContext,
    ) -> None:
        await state.clear()
        await state.update_data(
            delete_confirmation=True,
        )

        await message.answer(
            "Вы действительно хотите удалить свою анкету, "
            "заказы и связанные платежи?",
            reply_markup=delete_keyboard(),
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
        if not isinstance(callback.message, Message):
            await callback.answer()
            return

        data = await state.get_data()

        if data.get("delete_confirmation") is not True:
            await callback.answer(
                "Кнопка устарела. Используйте /delete.",
                show_alert=True,
            )
            return

        await state.clear()
        await callback.answer()
        await remove_inline_keyboard(callback.message)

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
                    "Не удалось удалить данные. Попробуйте позже."
                )
                return

            await callback.message.answer(
                "Ваша анкета, заказы и связанные платежи удалены."
            )
        else:
            await callback.message.answer(
                "Удаление отменено."
            )

    # --------------------------------------------------------
    # НЕИЗВЕСТНЫЕ КНОПКИ
    # --------------------------------------------------------

    @router.callback_query()
    async def stale_callback(
        callback: CallbackQuery,
    ) -> None:
        await callback.answer(
            "Кнопка устарела. Начните заново через /start.",
            show_alert=True,
        )

    # --------------------------------------------------------
    # НЕИЗВЕСТНЫЕ СООБЩЕНИЯ
    # --------------------------------------------------------

    @router.message()
    async def fallback(
        message: Message,
    ) -> None:
        await message.answer(
            "Не удалось распознать сообщение.\n"
            "Для начала работы отправьте /start.\n"
            "Для отмены используйте /cancel."
        )

    return router