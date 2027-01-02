
"""Управление сотрудниками бота."""

from datetime import datetime, timezone

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.config import Settings
from app.database import Database


def create_staff_admin_router() -> Router:
    router = Router(name="staff_admin")

    async def is_owner(message: Message, settings: Settings) -> bool:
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
        if not await is_owner(message, settings):
            return

        async with db._lock:
            async with db.conn.execute(
                "SELECT tg_id, role, added_by, created_at "
                "FROM staff ORDER BY role, tg_id"
            ) as cursor:
                rows = await cursor.fetchall()

        if not rows:
            await message.answer(
                "Список сотрудников пока пуст.\n\n"
                "Добавить проверяющего:\n"
                "/staff_add ID checker\n\n"
                "Добавить администратора:\n"
                "/staff_add ID admin"
            )
            return

        lines = ["СОТРУДНИКИ", ""]

        for row in rows:
            role_name = (
                "Администратор"
                if row["role"] == "admin"
                else "Проверяющий"
            )
            lines.append(
                f"ID: {row['tg_id']}\n"
                f"Роль: {role_name}\n"
                f"Добавил: {row['added_by']}\n"
            )

        lines.append(
            "Добавить сотрудника:\n"
            "/staff_add ID checker\n"
            "/staff_add ID admin\n\n"
            "Удалить доступ:\n"
            "/staff_remove ID"
        )

        await message.answer("\n".join(lines))

    @router.message(Command("staff_add"))
    async def add_staff_command(
        message: Message,
        db: Database,
        settings: Settings,
    ) -> None:
        if not await is_owner(message, settings):
            return

        parts = (message.text or "").split()

        if len(parts) != 3:
            await message.answer(
                "Формат команды:\n"
                "/staff_add TELEGRAM_ID checker\n"
                "или\n"
                "/staff_add TELEGRAM_ID admin"
            )
            return

        try:
            tg_id = int(parts[1])
        except ValueError:
            await message.answer("Telegram ID должен быть числом.")
            return

        role = parts[2].lower()

        if tg_id <= 0:
            await message.answer("Telegram ID должен быть положительным числом.")
            return

        if role not in {"checker", "admin"}:
            await message.answer(
                "Неизвестная роль. Используй checker или admin."
            )
            return

        if tg_id in settings.admin_ids:
            await message.answer(
                "Этот пользователь уже является владельцем бота."
            )
            return

        added_by = message.from_user.id
        created_at = datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        )

        async with db._lock:
            await db.conn.execute(
                "INSERT INTO staff (tg_id, role, added_by, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(tg_id) DO UPDATE SET "
                "role = excluded.role, "
                "added_by = excluded.added_by, "
                "created_at = excluded.created_at",
                (tg_id, role, added_by, created_at),
            )
            await db.conn.commit()

        role_name = (
            "администратор"
            if role == "admin"
            else "проверяющий"
        )

        await message.answer(
            f"Сотрудник добавлен.\n"
            f"Telegram ID: {tg_id}\n"
            f"Роль: {role_name}"
        )

    @router.message(Command("staff_remove"))
    async def remove_staff_command(
        message: Message,
        db: Database,
        settings: Settings,
    ) -> None:
        if not await is_owner(message, settings):
            return

        parts = (message.text or "").split()

        if len(parts) != 2:
            await message.answer(
                "Формат команды:\n"
                "/staff_remove TELEGRAM_ID"
            )
            return

        try:
            tg_id = int(parts[1])
        except ValueError:
            await message.answer("Telegram ID должен быть числом.")
            return

        if tg_id <= 0:
            await message.answer("Некорректный Telegram ID.")
            return

        if tg_id in settings.admin_ids:
            await message.answer(
                "Нельзя удалить владельца бота через эту команду."
            )
            return

        async with db._lock:
            cursor = await db.conn.execute(
                "DELETE FROM staff WHERE tg_id = ?",
                (tg_id,),
            )
            deleted = cursor.rowcount
            await cursor.close()
            await db.conn.commit()

        if deleted:
            await message.answer(
                f"Доступ сотрудника {tg_id} удалён."
            )
        else:
            await message.answer(
                f"Сотрудник {tg_id} не найден."
            )

    return router
