"""Экран оплаты, QR-код и банковские ссылки."""

import logging

from pathlib import Path
from urllib.parse import urlsplit

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, Message

from app.config import Settings, resolve_project_path
from app.database import Database
from app.keyboards import LINK_TITLES, payment_keyboard


logger = logging.getLogger(__name__)


def is_valid_payment_url(value: str) -> bool:
    """Проверяет безопасность HTTPS-ссылки."""

    if not isinstance(value, str):
        return False

    if not value or len(value) > 2048:
        return False

    if "\\" in value:
        return False

    if any(
        character.isspace() or ord(character) < 33
        for character in value
    ):
        return False

    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        _ = parts.port
    except ValueError:
        return False

    if parts.scheme.lower() != "https":
        return False

    if not hostname:
        return False

    if parts.username is not None or parts.password is not None:
        return False

    if "@" in parts.netloc:
        return False

    try:
        hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        return False

    labels = hostname.rstrip(".").split(".")

    if len(labels) < 2:
        return False

    for label in labels:
        if (
            not label
            or len(label) > 63
            or label.startswith("-")
            or label.endswith("-")
            or not all(
                character.isalnum() or character == "-"
                for character in label
            )
        ):
            return False

    return True


def payment_text(
    price_rub: int,
    qr_number: str,
    qr_valid_days: int,
    payment_url: str,
    tbank_url: str,
    alfa_url: str,
    vtb_url: str,
) -> str:
    """Формирует клиентское сообщение об оплате."""

    if not isinstance(price_rub, int) or price_rub <= 0:
        raise ValueError(
            "Некорректная стоимость заявки"
        )

    if not 1 <= qr_valid_days <= 3650:
        raise ValueError(
            "Некорректный срок действия QR-кода"
        )

    lines = [
        "ОПЛАТА ЗАЯВКИ",
        "",
        f"Стоимость: {price_rub:.2f} ₽",
        f"Номер QR-кода: {qr_number or 'Не указан'}",
        f"Срок действия QR-кода: {qr_valid_days} дней",
        "",
        "Ссылка на оплату:",
        payment_url or "Платёжная ссылка пока не настроена.",
        "",
        "Для оплаты через приложения без сертификатов Минцифры:",
    ]

    bank_links = (
        ("Т-Банк", tbank_url),
        ("Альфа-Банк", alfa_url),
        ("ВТБ", vtb_url),
    )

    for bank_name, bank_url in bank_links:
        if bank_url:
            lines.append(
                f"{bank_name}: {bank_url}"
            )

    lines.extend([
        "",
        "Как оплатить:",
        "1. Отсканируйте QR-код или откройте ссылку на оплату.",
        "2. Проверьте сумму и получателя.",
        "3. Подтвердите оплату в приложении банка.",
        "4. Сохраните чек до проверки платежа.",
    ])

    return "\n".join(lines)


async def get_payment_links(
    db: Database,
) -> dict[str, str]:
    """Получает и проверяет банковские ссылки из SQLite."""

    links: dict[str, str] = {}

    for key in LINK_TITLES:
        value = await db.get_setting(key)

        if value and is_valid_payment_url(value):
            links[key] = value

        elif value:
            logger.warning(
                "Некорректная ссылка в настройке %s",
                key,
            )

    return links


async def get_qr_path(
    db: Database,
    settings: Settings,
) -> Path | None:
    """Получает безопасный путь к QR-коду."""

    qr_filename = await db.get_setting(
        "qr_filename"
    )

    if not qr_filename:
        qr_filename = settings.qr_filename

    try:
        qr_path = resolve_project_path(
            qr_filename,
            variable_name="QR_FILENAME",
        )

    except RuntimeError:
        logger.warning(
            "Некорректный путь к QR-коду"
        )
        return None

    if qr_path.suffix.lower() not in {
        ".jpg",
        ".jpeg",
        ".png",
    }:
        return None

    if not qr_path.is_file():
        return None

    return qr_path


async def show_payment_screen(
    message: Message,
    db: Database,
    settings: Settings,
) -> None:
    """Отправляет клиенту QR-код, ссылки и кнопки оплаты."""

    links = await get_payment_links(db)

    payment_url = links.get(
        "link_sbp",
        "",
    )

    tbank_url = links.get(
        "link_tbank",
        "",
    )

    alfa_url = links.get(
        "link_alfa",
        "",
    )

    vtb_url = links.get(
        "link_vtb",
        "",
    )

    keyboard = payment_keyboard(
        links,
    )

    text = payment_text(
        price_rub=settings.price_rub,
        qr_number=settings.payment_qr_number,
        qr_valid_days=settings.payment_qr_valid_days,
        payment_url=payment_url,
        tbank_url=tbank_url,
        alfa_url=alfa_url,
        vtb_url=vtb_url,
    )

    qr_path = await get_qr_path(
        db,
        settings,
    )

    if qr_path is not None:
        try:
            photo = FSInputFile(
                path=qr_path,
                filename=qr_path.name,
            )

            if len(text) <= 1024:
                await message.answer_photo(
                    photo=photo,
                    caption=text,
                    reply_markup=keyboard,
                )
            else:
                await message.answer_photo(
                    photo=photo,
                    caption="QR-код для оплаты заявки.",
                )

                await message.answer(
                    text,
                    reply_markup=keyboard,
                )

            return

        except (TelegramBadRequest, OSError) as error:
            logger.warning(
                "Не удалось отправить QR-код: %s",
                type(error).__name__,
            )

    await message.answer(
        text + "\n\n"
        "QR-код сейчас недоступен. "
        "Используйте платёжные ссылки выше.",
        reply_markup=keyboard,
    )


async def details_text(
    db: Database,
) -> str:
    """Возвращает реквизиты для перевода."""

    details = await db.get_setting(
        "payment_details"
    )

    if not details:
        return (
            "Реквизиты для перевода пока не добавлены.\n"
            "Нажмите «Нужна помощь» для связи с поддержкой."
        )

    return (
        "Реквизиты для перевода:\n\n"
        f"{details}"
    )


async def help_text(
    db: Database,
) -> str:
    """Возвращает контакт поддержки."""

    contact = await db.get_setting(
        "support_contact"
    )

    if not contact:
        return (
            "Контакт поддержки пока не указан. "
            "Попробуйте позднее."
        )

    return (
        "Связаться с поддержкой:\n\n"
        f"{contact}"
    )