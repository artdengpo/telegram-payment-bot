"""Главное меню и навигация пользователя."""

import html

from aiogram import F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.database import Database
from app.keyboards import (
    CALLBACK_MY_TICKETS,
    CALLBACK_USER_HELP,
    CALLBACK_USER_MENU,
    user_menu_keyboard,
)
from app.payments import help_text


def create_menu_router() -> Router:
    """Создаёт маршрутизатор главного меню пользователя."""

    router = Router(name="user_menu")

    router.callback_query.filter(
        F.message.chat.type == ChatType.PRIVATE
    )

    async def send_user_menu(
        message: Message,
        db: Database,
        tg_id: int,
    ) -> None:
        """Показывает главное меню зарегистрированному пользователю."""

        user = await db.get_user(tg_id)

        if user is None:
            await message.answer(
                "Сначала необходимо зарегистрироваться. "
                "Для этого отправьте /start."
            )
            return

        first_name = html.escape(
            str(user.get("first_name") or "")
        )

        await message.answer(
            "👋 <b>Главное меню</b>\n\n"
            f"Здравствуйте, {first_name}!\n\n"
            "Здесь вы можете оформить билеты, "
            "проверить свои заказы или получить помощь.\n\n"
            "<b>Выберите нужное действие:</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=user_menu_keyboard(),
        )

    @router.callback_query(
        F.data == CALLBACK_USER_MENU
    )
    async def open_main_menu(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
    ) -> None:
        """Возвращает пользователя в главное меню."""

        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        await state.clear()
        await callback.answer()

        await send_user_menu(
            callback.message,
            db,
            callback.from_user.id,
        )

    @router.callback_query(
        F.data == CALLBACK_MY_TICKETS
    )
    async def open_my_tickets(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
    ) -> None:
        """Показывает билеты пользователя."""

        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        await state.clear()
        await callback.answer()

        items = await db.get_user_tickets(
            callback.from_user.id,
        )

        if not items:
            await callback.message.answer(
                "🎟 <b>Мои билеты</b>\n\n"
                "Пока нет оплаченных билетов.\n"
                "После подтверждения оплаты они появятся здесь.",
                parse_mode=ParseMode.HTML,
                reply_markup=user_menu_keyboard(),
            )
            return

        await callback.message.answer(
            f"🎟 <b>Ваши билеты: {len(items)}</b>",
            parse_mode=ParseMode.HTML,
        )

        for item in items:
            full_name = " ".join(
                str(value)
                for value in (
                    item.get("last_name"),
                    item.get("first_name"),
                    item.get("patronymic"),
                )
                if value
            )

            await callback.message.answer(
                "🎟 <b>Электронный билет</b>\n\n"
                f"Заказ: №{item['order_id']}\n"
                f"Участник: {html.escape(full_name)}\n"
                f"Билет: №{item['position']}\n"
                f"Номер: <code>{html.escape(str(item['ticket_code']))}</code>\n\n"
                "Сохраните номер билета для входа.",
                parse_mode=ParseMode.HTML,
            )

        await callback.message.answer(
            "Для дальнейших действий вернитесь в главное меню:",
            reply_markup=user_menu_keyboard(),
        )

    @router.callback_query(
        F.data == CALLBACK_USER_HELP
    )
    async def open_user_help(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
    ) -> None:
        """Показывает информацию о поддержке."""

        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        await state.clear()
        await callback.answer()

        support = await help_text(db)

        await callback.message.answer(
            "💬 <b>Помощь и поддержка</b>\n\n"
            f"{support}\n\n"
            "По вопросам оформления заказа или оплаты "
            "обратитесь по указанному контакту.",
            parse_mode=ParseMode.HTML,
            reply_markup=user_menu_keyboard(),
        )

    return router