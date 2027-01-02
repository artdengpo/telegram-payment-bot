"""Команды управления сотрудниками."""

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.config import Settings
from app.database import Database
from app.staff_access import (
    add_staff,
    list_staff,
    remove_staff,
    resolve_telegram_user,
)


def create_staff_admin_router() -> Router:
    router = Router(name="staff_admin")

    def is_owner(
        message: Message,
        settings: Settings,
    ) -> bool:
        return (
            message.from_user is not None
            and message.from_user.id in settings.admin_ids
            and message.chat.type == "private"
        )

    @router.message(Command("staff"))
    async def show_staff(
        message: Message,
        db: Database,
        settings: Settings,
    ) -> None:
        if not is_owner(message, settings):
            return

        staff = await list_staff(db, settings)

        if not staff:
            await message.answer(
                "Список сотрудников пока пуст."
            )
            return

        lines = [
            "👥 СОТРУДНИКИ",
            "",
        ]

        for item in staff:
            role = (
                "Администратор"
                if item["role"] == "admin"
                else "Проверяющий"
            )

            username = (
                f"@{item['username']}"
                if item.get("username")
                else "username неизвестен"
            )

            source = (
                " (из .env)"
                if item.get("from_env")
                else ""
            )

            lines.append(
                f"{role}{source}\n"
                f"{username}\n"
                f"ID: {item['tg_id']}"
            )

        lines.append(
            "\nДобавить:\n"
            "/staff_add @username checker\n"
            "или\n"
            "/staff_add 123456789 admin\n\n"
            "Удалить:\n"
            "/staff_remove @username"
        )

        await message.answer(
            "\n\n".join(lines)
        )

    @router.message(Command("staff_add"))
    async def add_staff_command(
        message: Message,
        db: Database,
        settings: Settings,
    ) -> None:
        if not is_owner(message, settings):
            return

        parts = (message.text or "").split()

        if len(parts) != 3:
            await message.answer(
                "Формат:\n"
                "/staff_add @username checker\n"
                "или\n"
                "/staff_add 123456789 admin"
            )
            return

        identifier = parts[1]
        role = parts[2].lower()

        if role not in {"checker", "admin"}:
            await message.answer(
                "Роль должна быть checker или admin."
            )
            return

        resolved = await resolve_telegram_user(
            db,
            identifier,
        )

        if resolved is None:
            await message.answer(
                "Пользователь по этому username не найден "
                "или username давно не обновлялся.\n\n"
                "Username доступен только для зарегистрированных покупателей "
                "и сотрудников с профилем в реестре. Нового сотрудника сначала "
                "добавь по числовому Telegram ID."
            )
            return

        try:
            await add_staff(
                db,
                int(resolved["tg_id"]),
                role,
                message.from_user.id,
                settings,
            )

        except ValueError as error:
            await message.answer(str(error))
            return

        role_name = (
            "администратор"
            if role == "admin"
            else "проверяющий"
        )

        username = (
            f"@{resolved['username']}"
            if resolved.get("username")
            else "без username"
        )

        await message.answer(
            f"✅ Добавлен {role_name}: {username}\n"
            f"Telegram ID: {resolved['tg_id']}"
        )

    @router.message(Command("staff_remove"))
    async def remove_staff_command(
        message: Message,
        db: Database,
        settings: Settings,
    ) -> None:
        if not is_owner(message, settings):
            return

        parts = (message.text or "").split()

        if len(parts) != 2:
            await message.answer(
                "Формат:\n"
                "/staff_remove @username\n"
                "или\n"
                "/staff_remove 123456789"
            )
            return

        resolved = await resolve_telegram_user(
            db,
            parts[1],
        )

        if resolved is None:
            await message.answer(
                "Не нашёл этот username или он давно не обновлялся.\n"
                "Для поиска по username профиль уже должен быть в реестре. "
                "Нового сотрудника добавь по числовому Telegram ID; "
                "после его следующего обращения бот сохранит username."
            )
            return

        try:
            deleted = await remove_staff(
                db,
                int(resolved["tg_id"]),
                settings,
            )

        except ValueError as error:
            await message.answer(str(error))
            return

        if deleted:
            await message.answer(
                f"✅ Доступ пользователя "
                f"{resolved['tg_id']} удалён."
            )
        else:
            await message.answer(
                "Такой сотрудник не найден."
            )

    return router