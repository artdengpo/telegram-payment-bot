"""Выдача электронных билетов в форматах PDF и PNG."""

from __future__ import annotations

import logging
import os
import re

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from app.config import Settings
from app.database import Database
from app.keyboards import CALLBACK_MY_TICKETS, user_menu_keyboard
from app.ticket_pdf import build_ticket_pdf, build_ticket_png


logger = logging.getLogger(__name__)


class TicketAdminMessageFilter(BaseFilter):
    """Проверяет администратора для команд выдачи билетов."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
    ) -> bool:
        user = message.from_user

        return (
            user is not None
            and user.id in settings.admin_ids
            and message.chat.type == ChatType.PRIVATE
        )


class TicketAdminCallbackFilter(BaseFilter):
    """Проверяет права администратора при подтверждении платежа."""

    async def __call__(
        self,
        callback: CallbackQuery,
        settings: Settings,
    ) -> bool:
        if callback.from_user.id not in settings.admin_ids:
            return False

        if not isinstance(callback.message, Message):
            return False

        return callback.message.chat.id == settings.admin_chat_id or (
            callback.message.chat.type == ChatType.PRIVATE
            and callback.message.chat.id in settings.admin_ids
        )


def _ticket_filename(
    ticket: dict,
    extension: str,
) -> str:
    """Создаёт безопасное имя файла билета."""

    code = re.sub(
        r"[^A-Za-z0-9_-]",
        "",
        str(ticket.get("ticket_code") or "ticket"),
    )

    return (
        f"ticket_{ticket.get('order_id', 'order')}_"
        f"{ticket.get('position', 'number')}_"
        f"{code}.{extension}"
    )


def _fallback_ticket_text(ticket: dict) -> str:
    """Формирует текстовый вариант, если файл не удалось отправить."""

    code = str(ticket.get("ticket_code") or "не указан")
    test_ticket = code.upper().startswith("TEST-")

    warning = (
        "\n\nТЕСТОВЫЙ БИЛЕТ. НЕ ДЕЙСТВИТЕЛЕН."
        if test_ticket
        else ""
    )

    return (
        "Ваш билет создан.\n\n"
        f"Заказ: №{ticket.get('order_id', '—')}\n"
        f"Билет: №{ticket.get('position', '—')}\n"
        f"Уникальный номер: {code}"
        f"{warning}\n\n"
        "Повторно получить файлы можно командой /tickets."
    )


async def _prepare_ticket(
    ticket: dict,
    db: Database,
    settings: Settings,
    tg_id: int,
) -> dict:
    """Дополняет билет количеством мест и данными оператора."""

    order_id = int(ticket.get("order_id") or 0)

    if order_id <= 0:
        raise ValueError("У билета отсутствует номер заказа")

    details = await db.get_order_details(
        order_id,
        tg_id=tg_id,
    )

    if details is None:
        raise ValueError(
            "Не найден заказ, к которому относится билет"
        )

    order = details["order"]
    ticket_count = int(order.get("ticket_count") or 0)

    if ticket_count <= 0:
        raise ValueError(
            "В заказе не указано количество билетов"
        )

    prepared = dict(ticket)

    prepared.update({
        "ticket_count": ticket_count,
        "operator_name": settings.operator_name,
        "privacy_policy_url": settings.privacy_policy_url,
        "support_contact": await db.get_setting("support_contact"),
        "payment_status": "paid",
    })

    if str(
        prepared.get("ticket_code", "")
    ).upper().startswith("TEST-"):
        prepared["test_mode"] = True

    return prepared


async def _send_ticket_files(
    bot: Bot,
    tg_id: int,
    ticket: dict,
    db: Database,
    settings: Settings,
) -> None:
    """Создаёт и отправляет оба формата без сжатия QR-кода."""

    prepared = await _prepare_ticket(
        ticket,
        db,
        settings,
        tg_id,
    )

    pdf_data = build_ticket_pdf(prepared)
    png_data = build_ticket_png(prepared)

    code = str(prepared.get("ticket_code") or "")
    is_test = code.upper().startswith("TEST-")

    caption = "Ваш электронный билет готов. Оплата проверена."
    png_caption = (
        "Изображение билета в формате PNG. "
        "QR-код сохранён без сжатия."
    )

    if is_test:
        caption = (
            "ТЕСТОВЫЙ БИЛЕТ. НЕ ДЕЙСТВИТЕЛЕН. "
            "Реальная оплата не проводилась."
        )
        png_caption = "ТЕСТОВЫЙ PNG-БИЛЕТ. НЕ ДЕЙСТВИТЕЛЕН."

    # PDF — для хранения и печати.
    await bot.send_document(
        chat_id=tg_id,
        document=BufferedInputFile(
            pdf_data,
            filename=_ticket_filename(prepared, "pdf"),
        ),
        caption=caption,
    )

    # PNG отправляем документом, а не сжатой фотографией.
    await bot.send_document(
        chat_id=tg_id,
        document=BufferedInputFile(
            png_data,
            filename=_ticket_filename(prepared, "png"),
        ),
        caption=png_caption,
    )


def _ticket_admin_result_text(
    payment_id: int,
    ticket: dict,
) -> str:
    code = str(ticket.get("ticket_code") or "не создан")
    is_test = code.upper().startswith("TEST-")

    prefix = (
        "🧪 Тестовый платёж"
        if is_test
        else "✅ Оплата"
    )

    return (
        f"{prefix} №{payment_id} подтверждена.\n"
        f"Номер билета: {code}\n"
        "PDF и PNG отправлены покупателю."
    )


async def _close_review_message(
    message: Message,
    result_text: str,
) -> None:
    """Убирает кнопки проверки после решения администратора."""

    try:
        if message.caption is not None:
            await message.edit_caption(
                caption=result_text,
                reply_markup=None,
            )
        else:
            await message.edit_text(
                text=result_text,
                reply_markup=None,
            )

    except TelegramBadRequest:
        pass


async def _deliver_user_tickets(
    message: Message,
    bot: Bot,
    db: Database,
    settings: Settings,
    tg_id: int,
) -> None:
    """Повторно отправляет пользователю все выданные билеты."""

    tickets = await db.get_user_tickets(tg_id)

    if not tickets:
        await message.answer(
            "🎟 <b>Мои билеты</b>\n\n"
            "Пока нет оплаченных билетов.\n"
            "После подтверждения оплаты они появятся здесь.",
            parse_mode="HTML",
            reply_markup=user_menu_keyboard(),
        )
        return

    await message.answer(
        f"Найдено оплаченных билетов: {len(tickets)}.\n"
        "Отправляю файлы PDF и PNG."
    )

    sent = 0
    failed = 0

    for ticket in tickets:
        try:
            await _send_ticket_files(
                bot,
                tg_id,
                ticket,
                db,
                settings,
            )

            sent += 1

        except Exception as error:
            logger.error(
                "Не удалось повторно отправить билет: %s",
                type(error).__name__,
            )

            failed += 1

            await message.answer(
                _fallback_ticket_text(ticket)
            )

    await message.answer(
        f"Готово. Успешно отправлено билетов: {sent}. "
        f"Не удалось отправить: {failed}.",
        reply_markup=user_menu_keyboard(),
    )


def create_ticket_delivery_router() -> Router:
    """Создаёт маршрутизатор PDF/PNG-билетов и тестовой выдачи."""

    router = Router(name="ticket_delivery")

    # --------------------------------------------------------
    # ПОВТОРНАЯ ВЫДАЧА БИЛЕТОВ
    # --------------------------------------------------------

    @router.message(
        Command("tickets"),
        F.chat.type == ChatType.PRIVATE,
    )
    async def tickets_command(
        message: Message,
        bot: Bot,
        db: Database,
        settings: Settings,
    ) -> None:
        if message.from_user is None:
            return

        await _deliver_user_tickets(
            message,
            bot,
            db,
            settings,
            message.from_user.id,
        )

    @router.callback_query(
        F.data == CALLBACK_MY_TICKETS,
        F.message.chat.type == ChatType.PRIVATE,
    )
    async def tickets_button(
        callback: CallbackQuery,
        bot: Bot,
        db: Database,
        settings: Settings,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        await callback.answer()

        await _deliver_user_tickets(
            callback.message,
            bot,
            db,
            settings,
            callback.from_user.id,
        )

    # --------------------------------------------------------
    # ТЕСТОВОЕ ПОДТВЕРЖДЕНИЕ
    # --------------------------------------------------------

    @router.message(
        Command("testpay"),
        TicketAdminMessageFilter(),
    )
    async def test_payment(
        message: Message,
        command: CommandObject,
        db: Database,
        bot: Bot,
        settings: Settings,
    ) -> None:
        if os.getenv(
            "BOT_TEST_MODE",
            "false",
        ).strip().lower() not in {"1", "true", "yes", "on"}:
            await message.answer(
                "Тестовый режим выключен."
            )
            return

        try:
            payment_id = int(
                (command.args or "").strip()
            )

            if payment_id <= 0:
                raise ValueError

        except ValueError:
            await message.answer(
                "Использование: /testpay 123"
            )
            return

        ticket = await db.approve_payment(
            payment_id,
            test_mode=True,
        )

        if ticket is None:
            await message.answer(
                "Не удалось провести тестовое подтверждение. "
                "Проверьте ID платежа и его статус."
            )
            return

        try:
            await _send_ticket_files(
                bot,
                int(ticket["tg_id"]),
                ticket,
                db,
                settings,
            )

        except Exception as error:
            logger.error(
                "Не удалось отправить тестовый билет: %s",
                type(error).__name__,
            )

            await bot.send_message(
                chat_id=int(ticket["tg_id"]),
                text=_fallback_ticket_text(ticket),
            )

        await message.answer(
            f"Тестовый платёж №{payment_id} подтверждён.\n"
            "Создан тестовый билет. Реальных денег не поступало."
        )

    # --------------------------------------------------------
    # ПОДТВЕРЖДЕНИЕ ОПЛАТЫ АДМИНИСТРАТОРОМ
    # --------------------------------------------------------

    @router.callback_query(
        F.data.startswith("admin:payment:approve:"),
        TicketAdminCallbackFilter(),
    )
    async def approve_payment(
        callback: CallbackQuery,
        bot: Bot,
        db: Database,
        settings: Settings,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        try:
            payment_id = int(
                (callback.data or "").rsplit(":", 1)[1]
            )

            if payment_id <= 0:
                raise ValueError

        except (ValueError, IndexError):
            await callback.answer(
                "Некорректный номер платежа.",
                show_alert=True,
            )
            return

        ticket = await db.approve_payment(
            payment_id,
            test_mode=False,
        )

        if ticket is None:
            await callback.answer(
                "Платёж уже обработан или чек не найден.",
                show_alert=True,
            )
            return

        await callback.answer(
            "Оплата подтверждена."
        )

        try:
            await _send_ticket_files(
                bot,
                int(ticket["tg_id"]),
                ticket,
                db,
                settings,
            )

        except Exception as error:
            logger.error(
                "Не удалось отправить PDF/PNG-билет: %s",
                type(error).__name__,
            )

            await bot.send_message(
                chat_id=int(ticket["tg_id"]),
                text=_fallback_ticket_text(ticket),
            )

        await _close_review_message(
            callback.message,
            _ticket_admin_result_text(payment_id, ticket),
        )

    return router