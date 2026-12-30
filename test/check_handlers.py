"""Проверка пользовательских функций и клавиатур."""

import sys

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.handlers import clean_name, clean_email
from app.payments import is_valid_payment_url
from app.keyboards import (
    LINK_TITLES,
    consent_keyboard,
    payment_keyboard,
    delete_keyboard,
    CALLBACK_CONSENT_YES,
    CALLBACK_CONSENT_NO,
    CALLBACK_PAYMENT_DETAILS,
    CALLBACK_PAYMENT_HELP,
    CALLBACK_DELETE_YES,
    CALLBACK_DELETE_NO,
)
from app.database import SETTING_KEYS


def main() -> None:
    """Запускает проверки пользовательских функций."""

    # 1. Проверка фамилии и имени.
    assert clean_name("Иванов") == "Иванов"
    assert clean_name(" Иванов-Петров ") == "Иванов-Петров"
    assert clean_name("Анна") == "Анна"
    assert clean_name("Иван123") is None
    assert clean_name("") is None
    assert clean_name("A" * 51) is None

    print("[OK] Проверка имён и фамилий")

    # 2. Проверка электронной почты.
    assert clean_email("test@example.ru") == "test@example.ru"
    assert clean_email("user.name@example.com") == "user.name@example.com"
    assert clean_email("user+tag@example.ru") == "user+tag@example.ru"
    assert clean_email("wrong-email") is None
    assert clean_email("test@@example.ru") is None
    assert clean_email("") is None
    assert clean_email("a" * 250 + "@example.ru") is None

    print("[OK] Проверка e-mail")

    # 3. Проверка банковских URL.
    assert is_valid_payment_url(
        "https://bank.example/pay"
    )

    assert is_valid_payment_url(
        "https://bank.example/pay?order=123"
    )

    assert not is_valid_payment_url(
        "http://bank.example/pay"
    )

    assert not is_valid_payment_url(
        "javascript:alert(1)"
    )

    assert not is_valid_payment_url(
        "data:text/html,test"
    )

    assert not is_valid_payment_url(
        "https://user:password@bank.example/pay"
    )

    assert not is_valid_payment_url(
        "https://bank example/pay"
    )

    assert not is_valid_payment_url(
        ""
    )

    print("[OK] Проверка банковских ссылок")

    # 4. Проверка единых ключей настроек.
    assert set(LINK_TITLES.keys()).issubset(SETTING_KEYS)

    print("[OK] Единые ключи настроек")

    # 5. Проверка клавиатуры оплаты.
    links = {
        "link_sbp": "https://bank.example/sbp",
        "link_tbank": "https://bank.example/tbank",
        "link_alfa": "https://bank.example/alfa",
        "link_vtb": "https://bank.example/vtb",
    }

    keyboard = payment_keyboard(links)

    assert len(keyboard.inline_keyboard) == 6

    assert (
        keyboard.inline_keyboard[0][0].url
        == links["link_sbp"]
    )

    assert (
        keyboard.inline_keyboard[1][0].url
        == links["link_tbank"]
    )

    assert (
        keyboard.inline_keyboard[-2][0].callback_data
        == CALLBACK_PAYMENT_DETAILS
    )

    assert (
        keyboard.inline_keyboard[-1][0].callback_data
        == CALLBACK_PAYMENT_HELP
    )

    # Проверяем клавиатуру с одной банковской ссылкой.
    single_keyboard = payment_keyboard({
        "link_sbp": links["link_sbp"],
    })

    assert len(single_keyboard.inline_keyboard) == 3

    print("[OK] Клавиатура оплаты")

    # 6. Проверка клавиатуры согласия.
    consent = consent_keyboard(
        "https://example.ru/privacy"
    )

    assert len(consent.inline_keyboard) == 3

    assert (
        consent.inline_keyboard[1][0].callback_data
        == CALLBACK_CONSENT_YES
    )

    assert (
        consent.inline_keyboard[2][0].callback_data
        == CALLBACK_CONSENT_NO
    )

    print("[OK] Клавиатура согласия")

    # 7. Проверка клавиатуры удаления.
    deletion = delete_keyboard()

    assert len(deletion.inline_keyboard) == 2

    assert (
        deletion.inline_keyboard[0][0].callback_data
        == CALLBACK_DELETE_YES
    )

    assert (
        deletion.inline_keyboard[1][0].callback_data
        == CALLBACK_DELETE_NO
    )

    print("[OK] Клавиатура удаления")

    print("\nHANDLERS_OK")


if __name__ == "__main__":
    main()