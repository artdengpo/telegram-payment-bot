"""Проверка чеков и подтверждение платежей администраторами."""

import logging
import os

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import CallbackQuery, Message

from app.config import Settings
from app.database import Database
from app.keyboards import admin_payment_review_keyboard
from app.staff_access import has_admin_access


logger = logging.getLogger(__name__)


class ReceiptAdminFilter(BaseFilter):
    """Проверяет права администратора для работы с оплатами."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
        db: Database,
    ) -> bool:
        if message.from_user is None:
            return False

        if message.chat.type != ChatType.PRIVATE:
            return False

        return await has_admin_access(
            db,
            message.from_user.id,
            settings,
        )


class ReceiptAdminCallbackFilter(BaseFilter):
    """Проверяет администратора для кнопок проверки чеков."""

    async def __call__(
        self,
        callback: CallbackQuery,
        settings: Settings,
        db: Database,
    ) -> bool:
        if not isinstance(callback.message, Message):
            return False

        if not await has_admin_access(
            db,
            callback.from_user.id,
            settings,
        ):
            return False

        return (
            callback.message.chat.id == settings.admin_chat_id
            or callback.message.chat.type == ChatType.PRIVATE
        )


def _ticket_text(
    ticket: dict,
) -> str:
    """Формирует текст выданного билета."""

    patronymic = ticket.get("patronymic")

    full_name = " ".join(
        item
        for item in (
            ticket.get("last_name"),
            ticket.get("first_name"),
            patronymic,
        )
        if item
    )

    test_label = (
        "\n\n⚠️ ТЕСТОВЫЙ БИЛЕТ. НЕ ДЕЙСТВИТЕЛЕН."
        if ticket.get("test_mode")
        else ""
    )

    return (
        "🎟 <b>Ваш билет готов!</b>\n\n"
        f"Участник: {full_name}\n"
        f"Заказ: №{ticket['order_id']}\n"
        f"Билет: №{ticket['position']}\n"
        f"Номер билета: <code>{ticket['ticket_code']}</code>\n\n"
        "Сохраните это сообщение и предъявите номер билета "
        "при входе на мероприятие."
        f"{test_label}"
    )


def _review_text(
    payment: dict,
) -> str:
    """Формирует карточку проверки чека."""

    participant_name = " ".join(
        item
        for item in (
            payment.get("last_name"),
            payment.get("first_name"),
            payment.get("patronymic"),
        )
        if item
    )

    buyer_name = " ".join(
        item
        for item in (
            payment.get("buyer_last_name"),
            payment.get("buyer_first_name"),
        )
        if item
    )

    return (
        "🧾 <b>Новый чек на проверку</b>\n\n"
        f"Платёж: №{payment['payment_id']}\n"
        f"Заказ: №{payment['order_id']}\n"
        f"Сумма: {payment['amount_rub']} ₽\n\n"
        f"Покупатель: {buyer_name}\n"
        f"Телефон покупателя: {payment.get('buyer_phone') or 'не указан'}\n"
        f"E-mail: {payment.get('buyer_email') or 'не указан'}\n\n"
        f"Билет участника: {payment.get('position')}\n"
        f"Участник: {participant_name or 'не указан'}\n\n"
        "Проверьте поступление денег в интернет-банке "
        "перед подтверждением."
    )


async def _send_ticket(
    bot,
    tg_id: int,
    ticket: dict,
) -> None:
    """Отправляет билет покупателю в Telegram."""

    await bot.send_message(
        chat_id=tg_id,
        text=_ticket_text(ticket),
        parse_mode="HTML",
    )


async def _close_review_message(
    message: Message,
    result_text: str,
) -> None:
    """Убирает кнопки после решения администратора."""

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


def create_receipt_admin_router() -> Router:
    """Создаёт маршрутизатор обработки чеков."""

    router = Router(name="receipt_admin")

    router.message.filter(
        ReceiptAdminFilter(),
    )

    router.callback_query.filter(
        ReceiptAdminCallbackFilter(),
    )

    @router.message(Command("receipts"))
    async def pending_receipts(
        message: Message,
        bot,
        db: Database,
    ) -> None:
        """Повторно отправляет чеки, ожидающие проверки."""

        receipts = await db.get_pending_receipts()

        if not receipts:
            await message.answer(
                "Сейчас нет чеков, ожидающих проверки."
            )
            return

        await message.answer(
            f"Чеков на проверке: {len(receipts)}."
        )

        for payment in receipts:
            keyboard = admin_payment_review_keyboard(
                int(payment["payment_id"])
            )

            caption = _review_text(payment)

            if payment["receipt_file_type"] == "photo":
                await bot.send_photo(
                    chat_id=message.chat.id,
                    photo=payment["receipt_file_id"],
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
            else:
                await bot.send_document(
                    chat_id=message.chat.id,
                    document=payment["receipt_file_id"],
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )

    @router.message(Command("pendingpayments"))
    async def pending_payments(
        message: Message,
        db: Database,
    ) -> None:
        """Показывает ID неоплаченных платежей для тестирования."""

        payments = await db.get_pending_payments()

        if not payments:
            await message.answer(
                "Ожидающих платежей пока нет."
            )
            return

        lines = ["<b>Ожидающие платежи</b>", ""]

        for payment in payments:
            lines.append(
                f"Платёж №{payment['payment_id']} · "
                f"заказ №{payment['order_id']} · "
                f"{payment['amount_rub']} ₽"
            )

            lines.append(
                f"{payment['last_name']} {payment['first_name']}"
            )

            lines.append("")

        lines.append(
            "Для локального теста используйте /testpay ID."
        )

        await message.answer(
            "\n".join(lines),
            parse_mode="HTML",
        )

    @router.message(Command("testpay"))
    async def test_payment(
        message: Message,
        command: CommandObject,
        db: Database,
        bot,
    ) -> None:
        """Тестовое подтверждение без реального платежа."""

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
            await _send_ticket(
                bot,
                int(ticket["tg_id"]),
                ticket,
            )
        except Exception as error:
            logger.error(
                "Не удалось отправить тестовый билет: %s",
                type(error).__name__,
            )

        await message.answer(
            f"Тестовый платёж №{payment_id} подтверждён.\n"
            "Тестовый билет создан. Реальных денег не поступало."
        )

    @router.callback_query(
        F.data.startswith("admin:payment:approve:")
    )
    async def approve_payment(
        callback: CallbackQuery,
        bot,
        db: Database,
    ) -> None:
        """Подтверждает платёж и выдаёт билет."""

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
            await _send_ticket(
                bot,
                int(ticket["tg_id"]),
                ticket,
            )
        except Exception as error:
            logger.error(
                "Не удалось отправить билет: %s",
                type(error).__name__,
            )

        await _close_review_message(
            callback.message,
            (
                f"✅ Оплата №{payment_id} подтверждена.\n"
                f"Билет: {ticket.get('ticket_code') or 'не создан'}"
            ),
        )

    @router.callback_query(
        F.data.startswith("admin:payment:reject:")
    )
    async def reject_payment(
        callback: CallbackQuery,
        bot,
        db: Database,
    ) -> None:
        """Отклоняет чек и разрешает покупателю отправить новый."""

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
        except (ValueError, IndexError):
            await callback.answer(
                "Некорректный номер платежа.",
                show_alert=True,
            )
            return

        tg_id = await db.reject_receipt(
            payment_id,
        )

        if tg_id is None:
            await callback.answer(
                "Этот чек уже обработан.",
                show_alert=True,
            )
            return

        await callback.answer(
            "Чек отклонён."
        )

        try:
            await bot.send_message(
                chat_id=tg_id,
                text=(
                    "Ваш чек не удалось принять.\n\n"
                    "Проверьте, что на нём видны сумма, дата и статус операции. "
                    "Затем откройте заказ через /pay и отправьте чек повторно."
                ),
            )
        except Exception as error:
            logger.error(
                "Не удалось уведомить покупателя: %s",
                type(error).__name__,
            )

        await _close_review_message(
            callback.message,
            f"❌ Чек по платежу №{payment_id} отклонён.",
        )

    return router