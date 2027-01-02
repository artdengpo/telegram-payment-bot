"""Главное меню и навигация пользователя."""

import html

from aiogram import F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.database import Database
from app.keyboards import (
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