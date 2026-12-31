"""Клавиатуры пользовательской и административной частей бота."""

from collections.abc import Mapping
from typing import Final

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)


LINK_TITLES: Final[dict[str, str]] = {
    "link_sbp": "СБП",
    "link_tbank": "Т-Банк",
    "link_alfa": "Альфа-Банк",
    "link_vtb": "ВТБ",
}


# Согласие
CALLBACK_CONSENT_YES = "consent:yes"
CALLBACK_CONSENT_NO = "consent:no"
CALLBACK_REGISTRATION_PATRONYMIC_SKIP = "registration:patronymic:skip"

# Главное меню
CALLBACK_USER_MENU = "menu:home"
CALLBACK_MY_TICKETS = "menu:tickets"
CALLBACK_USER_HELP = "menu:help"

# Покупки
CALLBACK_BUY_ONE = "order:buy:one"
CALLBACK_BUY_MULTIPLE = "order:buy:many"
CALLBACK_MY_ORDERS = "order:my"
CALLBACK_ORDER_OPEN_PREFIX = "order:open"

CALLBACK_PARTICIPANT_ME = "order:participant:me"
CALLBACK_PARTICIPANT_OTHER = "order:participant:other"
CALLBACK_PATRONYMIC_SKIP = "order:patronymic:skip"
CALLBACK_ORDER_CONFIRM = "order:confirm"
CALLBACK_ORDER_CANCEL = "order:cancel"

# Оплата и чеки
CALLBACK_PAYMENT_DETAILS = "pay:details"
CALLBACK_PAYMENT_HELP = "pay:help"
CALLBACK_PAYMENT_QR_HELP = "pay:qr_help"
CALLBACK_PAYMENT_SBP_HELP = "pay:sbp_help"
CALLBACK_RECEIPT_START_PREFIX = "pay:receipt"
CALLBACK_RECEIPT_STATUS = "pay:receipt:status"

# Администратор
CALLBACK_ADMIN_PAYMENT_APPROVE = "admin:payment:approve"
CALLBACK_ADMIN_PAYMENT_REJECT = "admin:payment:reject"

# Удаление данных
CALLBACK_DELETE_YES = "delete:yes"
CALLBACK_DELETE_NO = "delete:no"


def _callback_button(
    text: str,
    callback_data: str,
) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=text,
        callback_data=callback_data,
    )


def consent_keyboard(
    policy_url: str,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📄 Политика обработки данных",
                    url=policy_url,
                )
            ],
            [
                _callback_button(
                    "✅ Согласен",
                    CALLBACK_CONSENT_YES,
                ),
                _callback_button(
                    "❌ Не согласен",
                    CALLBACK_CONSENT_NO,
                ),
            ],
        ]
    )


def registration_patronymic_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _callback_button(
                    "Пропустить",
                    CALLBACK_REGISTRATION_PATRONYMIC_SKIP,
                )
            ]
        ]
    )


def phone_request_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(
                    text="📱 Отправить мой номер телефона",
                    request_contact=True,
                )
            ]
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder="Нажмите кнопку ниже",
    )


def remove_reply_keyboard() -> ReplyKeyboardRemove:
    return ReplyKeyboardRemove(
        remove_keyboard=True,
    )


def user_menu_keyboard() -> InlineKeyboardMarkup:
    """Главное меню зарегистрированного пользователя."""

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _callback_button(
                    "🎟 Купить один билет",
                    CALLBACK_BUY_ONE,
                )
            ],
            [
                _callback_button(
                    "🎫 Купить несколько билетов",
                    CALLBACK_BUY_MULTIPLE,
                )
            ],
            [
                _callback_button(
                    "📋 Мои заказы",
                    CALLBACK_MY_ORDERS,
                ),
                _callback_button(
                    "🎟 Мои билеты",
                    CALLBACK_MY_TICKETS,
                ),
            ],
            [
                _callback_button(
                    "💬 Помощь и поддержка",
                    CALLBACK_USER_HELP,
                )
            ],
        ]
    )


def ticket_count_keyboard() -> InlineKeyboardMarkup:
    rows = []

    for start in range(2, 11, 3):
        row = []

        for count in range(start, min(start + 3, 11)):
            row.append(
                _callback_button(
                    str(count),
                    f"order:count:{count}",
                )
            )

        rows.append(row)

    rows.append([
        _callback_button(
            "❌ Отмена",
            CALLBACK_ORDER_CANCEL,
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=rows,
    )


def participant_type_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _callback_button(
                    "Для меня",
                    CALLBACK_PARTICIPANT_ME,
                ),
                _callback_button(
                    "Для другого человека",
                    CALLBACK_PARTICIPANT_OTHER,
                ),
            ],
            [
                _callback_button(
                    "❌ Отменить оформление",
                    CALLBACK_ORDER_CANCEL,
                )
            ],
        ]
    )


def skip_patronymic_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _callback_button(
                    "Пропустить",
                    CALLBACK_PATRONYMIC_SKIP,
                )
            ],
            [
                _callback_button(
                    "❌ Отменить оформление",
                    CALLBACK_ORDER_CANCEL,
                )
            ],
        ]
    )


def order_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _callback_button(
                    "✅ Всё верно, продолжить",
                    CALLBACK_ORDER_CONFIRM,
                )
            ],
            [
                _callback_button(
                    "❌ Отменить заказ",
                    CALLBACK_ORDER_CANCEL,
                )
            ],
        ]
    )


def user_orders_keyboard(
    orders: list[dict],
) -> InlineKeyboardMarkup:
    """Клавиатура списка заказов."""

    rows = []

    for order in orders:
        status = {
            "pending": "Ожидает оплаты",
            "partially_paid": "Частично оплачено",
            "paid": "Оплачено",
            "cancelled": "Отменён",
        }.get(order["status"], "Неизвестный статус")

        rows.append([
            _callback_button(
                f"Заказ №{order['id']} · {status}",
                f"{CALLBACK_ORDER_OPEN_PREFIX}:{order['id']}",
            )
        ])

    rows.append([
        _callback_button(
            "🎟 Купить ещё билет",
            CALLBACK_BUY_ONE,
        )
    ])

    rows.append([
        _callback_button(
            "🏠 Главное меню",
            CALLBACK_USER_MENU,
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=rows,
    )


def payment_keyboard(
    links: Mapping[str, str],
    participants: list[dict],
) -> InlineKeyboardMarkup:
    """Банковские ссылки и отдельная отправка чека за каждый билет."""

    rows = []
    bank_buttons = []

    for key, title in LINK_TITLES.items():
        url = (links.get(key) or "").strip()

        if url:
            bank_buttons.append(
                InlineKeyboardButton(
                    text=title,
                    url=url,
                )
            )

    for index in range(0, len(bank_buttons), 2):
        rows.append(
            bank_buttons[index:index + 2]
        )

    rows.append([
        _callback_button(
            "Как оплатить по QR",
            CALLBACK_PAYMENT_QR_HELP,
        ),
        _callback_button(
            "Как оплатить по СБП",
            CALLBACK_PAYMENT_SBP_HELP,
        ),
    ])

    for participant in participants:
        payment_id = participant.get("payment_id")

        if not payment_id or participant.get("payment_status") == "paid":
            continue

        receipt_status = participant.get("receipt_status", "none")

        if receipt_status == "submitted":
            rows.append([
                _callback_button(
                    f"⏳ Чек отправлен · билет {participant['position']}",
                    CALLBACK_RECEIPT_STATUS,
                )
            ])
        else:
            rows.append([
                _callback_button(
                    f"📎 Отправить чек · билет {participant['position']}",
                    f"{CALLBACK_RECEIPT_START_PREFIX}:{payment_id}",
                )
            ])

    rows.append([
        _callback_button(
            "Реквизиты",
            CALLBACK_PAYMENT_DETAILS,
        ),
        _callback_button(
            "Поддержка",
            CALLBACK_PAYMENT_HELP,
        ),
    ])

    rows.append([
        _callback_button(
            "🏠 Главное меню",
            CALLBACK_USER_MENU,
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=rows,
    )


def admin_payment_review_keyboard(
    payment_id: int,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _callback_button(
                    "✅ Подтвердить оплату",
                    f"{CALLBACK_ADMIN_PAYMENT_APPROVE}:{payment_id}",
                )
            ],
            [
                _callback_button(
                    "❌ Отклонить чек",
                    f"{CALLBACK_ADMIN_PAYMENT_REJECT}:{payment_id}",
                )
            ],
        ]
    )


def delete_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _callback_button(
                    "Да, удалить мои данные",
                    CALLBACK_DELETE_YES,
                )
            ],
            [
                _callback_button(
                    "Отмена",
                    CALLBACK_DELETE_NO,
                )
            ],
        ]
    )