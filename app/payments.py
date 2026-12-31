"""Экран оплаты, QR-код и банковские инструкции."""

import html
import logging

from pathlib import Path
from urllib.parse import urlsplit

from aiogram.enums import ParseMode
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

    if not value or len(value) > 2048 or "\\" in value:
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

    if parts.scheme.lower() != "https" or not hostname:
        return False

    if parts.username is not None or parts.password is not None:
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


async def get_payment_links(
    db: Database,
) -> dict[str, str]:
    """Получает банковские ссылки из базы."""

    links = {}

    for key in LINK_TITLES:
        value = await db.get_setting(key)

        if value and is_valid_payment_url(value):
            links[key] = value

    return links


async def get_qr_path(
    db: Database,
    settings: Settings,
) -> Path | None:
    """Возвращает путь к сохранённому QR-коду."""

    qr_filename = await db.get_setting("qr_filename")

    if not qr_filename:
        qr_filename = settings.qr_filename

    try:
        qr_path = resolve_project_path(
            qr_filename,
            variable_name="QR_FILENAME",
        )
    except RuntimeError:
        logger.warning("Некорректный путь к QR-файлу")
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


async def show_order_payment_screen(
    message: Message,
    db: Database,
    settings: Settings,
    order_id: int,
    tg_id: int,
) -> None:
    """Показывает QR, сумму и отдельные кнопки отправки чеков."""

    details = await db.get_order_details(
        order_id,
        tg_id=tg_id,
    )

    if details is None:
        await message.answer(
            "Не удалось найти этот заказ."
        )
        return

    order = details["order"]
    participants = details["participants"]

    paid_count = sum(
        1
        for participant in participants
        if participant["payment_status"] == "paid"
    )

    submitted_count = sum(
        1
        for participant in participants
        if participant["receipt_status"] == "submitted"
    )

    total_count = len(participants)

    total_amount = int(
        order["total_amount_rub"]
    )

    remaining_count = total_count - paid_count

    lines = [
        f"<b>Заказ №{order_id}</b>",
        "",
        f"Билетов: <b>{total_count}</b>",
        f"Общая стоимость: <b>{total_amount} ₽</b>",
        f"Оплачено: <b>{paid_count} из {total_count}</b>",
    ]

    if remaining_count > 0:
        lines.extend([
            "",
            f"Стоимость одного билета: <b>{settings.price_rub} ₽</b>",
            "",
            "Для каждого билета нужен отдельный платёж.",
        ])

    if submitted_count:
        lines.extend([
            "",
            f"Чеков отправлено на проверку: <b>{submitted_count}</b>",
        ])

    if order["status"] == "paid":
        lines.extend([
            "",
            "<b>Все билеты оплачены!</b>",
            "Посмотреть билеты можно командой /tickets.",
        ])

    else:
        lines.extend([
            "",
            "После оплаты отправьте чек за соответствующий билет.",
        ])

    text = "\n".join(lines)

    qr_path = await get_qr_path(
        db,
        settings,
    )

    if qr_path is not None and remaining_count > 0:
        try:
            await message.answer_photo(
                photo=FSInputFile(
                    path=qr_path,
                    filename=qr_path.name,
                ),
                caption=(
                    "QR-код для оплаты.\n"
                    f"Один билет — {settings.price_rub} ₽."
                ),
            )

        except (TelegramBadRequest, OSError) as error:
            logger.warning(
                "Не удалось отправить QR: %s",
                type(error).__name__,
            )
            qr_path = None

    if qr_path is None and remaining_count > 0:
        text += (
            "\n\n<b>QR-код временно недоступен.</b>\n"
            "Используйте банковскую ссылку или обратитесь в поддержку."
        )

    links = await get_payment_links(db)

    await message.answer(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=payment_keyboard(
            links,
            participants,
        ),
    )


async def details_text(
    db: Database,
) -> str:
    """Возвращает реквизиты для перевода."""

    details = await db.get_setting("payment_details")

    if not details:
        return (
            "Реквизиты пока не добавлены.\n"
            "Обратитесь в поддержку."
        )

    return (
        "<b>Реквизиты для перевода:</b>\n\n"
        f"{html.escape(details)}"
    )


async def help_text(
    db: Database,
) -> str:
    """Возвращает контакт поддержки."""

    contact = await db.get_setting("support_contact")

    if not contact:
        return "Контакт поддержки пока не указан."

    return (
        "<b>Поддержка:</b>\n\n"
        f"{html.escape(contact)}"
    )


def qr_instructions_text() -> str:
    """Инструкция по оплате из галереи."""

    return (
        "<b>Как оплатить по QR-коду</b>\n\n"
        "1. Сохраните изображение QR-кода в галерею телефона.\n"
        "2. Откройте приложение банка.\n"
        "3. Перейдите в «Платежи» → «Оплата по QR-коду».\n"
        "4. Выберите QR-код из галереи и подтвердите оплату.\n\n"
        "<i>Названия пунктов могут различаться в разных банках.</i>"
    )


def sbp_instructions_text() -> str:
    """Инструкция по оплате через СБП."""

    return (
        "<b>Как оплатить через СБП</b>\n\n"
        "1. Нажмите кнопку «СБП».\n"
        "2. Откройте ссылку через Яндекс Браузер.\n"
        "3. Следуйте подсказкам и подтвердите оплату в банке.\n\n"
        "Если ссылка открылась в другом браузере, "
        "скопируйте её и откройте в Яндекс Браузере."
    )