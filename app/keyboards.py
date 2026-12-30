"""Inline-клавиатуры Telegram-бота."""

from collections.abc import Mapping
from typing import Final

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)


LINK_TITLES: Final[dict[str, str]] = {
    "link_sbp": "СБП",
    "link_tbank": "Т-Банк",
    "link_alfa": "Альфа-Банк",
    "link_vtb": "ВТБ",
}


CALLBACK_CONSENT_YES: Final[str] = "consent:yes"
CALLBACK_CONSENT_NO: Final[str] = "consent:no"

CALLBACK_PAYMENT_DETAILS: Final[str] = "pay:details"
CALLBACK_PAYMENT_HELP: Final[str] = "pay:help"

CALLBACK_DELETE_YES: Final[str] = "delete:yes"
CALLBACK_DELETE_NO: Final[str] = "delete:no"


def _callback_button(
    text: str,
    callback_data: str,
) -> InlineKeyboardButton:
    """Создаёт кнопку с callback_data."""

    return InlineKeyboardButton(
        text=text,
        callback_data=callback_data,
    )


def consent_keyboard(
    policy_url: str,
) -> InlineKeyboardMarkup:
    """Клавиатура согласия на обработку персональных данных."""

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
                    text="✅ Согласен",
                    callback_data=CALLBACK_CONSENT_YES,
                ),
                _callback_button(
                    text="❌ Не согласен",
                    callback_data=CALLBACK_CONSENT_NO,
                ),
            ],
        ]
    )


def payment_keyboard(
    links: Mapping[str, str],
) -> InlineKeyboardMarkup:
    """Создаёт компактную клавиатуру способов оплаты."""

    rows: list[list[InlineKeyboardButton]] = []
    bank_buttons: list[InlineKeyboardButton] = []

    for key, title in LINK_TITLES.items():
        url = (links.get(key) or "").strip()

        if url:
            bank_buttons.append(
                InlineKeyboardButton(
                    text=title,
                    url=url,
                )
            )

    # Банковские кнопки располагаются по две в строке.
    for index in range(0, len(bank_buttons), 2):
        rows.append(
            bank_buttons[index:index + 2]
        )

    # Дополнительные действия.
    rows.append(
        [
            _callback_button(
                text="Реквизиты",
                callback_data=CALLBACK_PAYMENT_DETAILS,
            ),
            _callback_button(
                text="Поддержка",
                callback_data=CALLBACK_PAYMENT_HELP,
            ),
        ]
    )

    return InlineKeyboardMarkup(
        inline_keyboard=rows,
    )


def delete_keyboard() -> InlineKeyboardMarkup:
    """Клавиатура подтверждения удаления пользовательских данных."""

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _callback_button(
                    text="Да, удалить мои данные",
                    callback_data=CALLBACK_DELETE_YES,
                )
            ],
            [
                _callback_button(
                    text="Отмена",
                    callback_data=CALLBACK_DELETE_NO,
                )
            ],
        ]
    )