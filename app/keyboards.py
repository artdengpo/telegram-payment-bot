"""Inline-клавиатуры Telegram-бота."""

from collections.abc import Mapping
from typing import Final

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)


# Единые ключи настроек и названия банковских кнопок.
LINK_TITLES: Final[dict[str, str]] = {
    "link_sbp": "СБП",
    "link_tbank": "Т-Банк",
    "link_alfa": "Альфа-Банк",
    "link_vtb": "ВТБ",
}


# Callback-команды пользовательского интерфейса.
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
                    text="Политика обработки ПДн",
                    url=policy_url,
                )
            ],
            [
                _callback_button(
                    text="✅ Даю согласие",
                    callback_data=CALLBACK_CONSENT_YES,
                )
            ],
            [
                _callback_button(
                    text="❌ Не даю согласие",
                    callback_data=CALLBACK_CONSENT_NO,
                )
            ],
        ]
    )


def payment_keyboard(
    links: Mapping[str, str],
) -> InlineKeyboardMarkup:
    """
    Создаёт клавиатуру оплаты.

    Банковские кнопки появляются только при наличии ссылок.
    Ключи ссылок соответствуют настройкам SQLite.
    """

    rows: list[list[InlineKeyboardButton]] = []

    for key, title in LINK_TITLES.items():
        url = (links.get(key) or "").strip()

        if url:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=title,
                        url=url,
                    )
                ]
            )

    rows.append(
        [
            _callback_button(
                text="Реквизиты для перевода",
                callback_data=CALLBACK_PAYMENT_DETAILS,
            )
        ]
    )

    rows.append(
        [
            _callback_button(
                text="Нужна помощь",
                callback_data=CALLBACK_PAYMENT_HELP,
            )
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