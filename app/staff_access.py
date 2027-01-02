"""Роли сотрудников и сохранение Telegram username пользователей."""

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.config import Settings
from app.database import Database
from app.keyboards import (
    CALLBACK_CONSENT_NO,
    CALLBACK_CONSENT_YES,
    CALLBACK_DELETE_NO,
    CALLBACK_DELETE_YES,
)


USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{5,32}$")


async def ensure_staff_table(db: Database) -> None:
    """Создаёт таблицы ролей и известных Telegram-пользователей."""

    async with db._lock:
        await db.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS staff (
                tg_id INTEGER PRIMARY KEY,
                role TEXT NOT NULL
                    CHECK (role IN ('checker', 'admin')),
                added_by INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )

        await db.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS telegram_users (
                tg_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )

        await db.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS ix_telegram_users_username
            ON telegram_users(username COLLATE NOCASE)
            """
        )

        await db.conn.commit()


class ConsentVersionMiddleware(BaseMiddleware):
    """Блокирует пользовательские действия до принятия новой версии согласия."""

    async def __call__(
        self,
        handler: Callable[
            [TelegramObject, dict[str, Any]],
            Awaitable[Any],
        ],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        db = data.get("db")
        settings = data.get("settings")
        user = getattr(event, "from_user", None)

        if db is None or settings is None or user is None:
            return await handler(event, data)

        # Сотрудники используют отдельный рабочий контур доступа.
        if await has_checkin_access(db, int(user.id), settings):
            return await handler(event, data)

        profile = await db.get_user(int(user.id))
        if (
            profile is None
            or profile.get("consent_version") == settings.consent_version
        ):
            return await handler(event, data)

        allowed = False

        if isinstance(event, Message):
            text = (event.text or "").strip()
            command = text.split(maxsplit=1)[0].split("@", 1)[0] if text else ""
            allowed = command in {"/start", "/delete", "/cancel"}

        elif isinstance(event, CallbackQuery):
            allowed = event.data in {
                CALLBACK_CONSENT_YES,
                CALLBACK_CONSENT_NO,
                CALLBACK_DELETE_YES,
                CALLBACK_DELETE_NO,
            }

        if allowed:
            return await handler(event, data)

        notice = (
            "Политика обработки персональных данных обновилась. "
            "Отправьте /start и примите новую версию, чтобы продолжить. "
            "Для удаления данных используйте /delete."
        )

        if isinstance(event, CallbackQuery):
            await event.answer(
                "Сначала отправьте /start и примите новую версию согласия.",
                show_alert=True,
            )
        elif isinstance(event, Message):
            await event.answer(notice)

        return None


async def remember_telegram_user(
    db: Database,
    user: Any,
) -> None:
    """Сохраняет актуальный username, когда человек пишет боту."""

    if user is None or not getattr(user, "id", None):
        return

    username = getattr(user, "username", None)

    if username:
        username = username.lstrip("@").strip()

        if not USERNAME_PATTERN.fullmatch(username):
            username = None

    first_name = getattr(user, "first_name", None)
    last_name = getattr(user, "last_name", None)

    updated_at = datetime.now(
        timezone.utc
    ).isoformat(timespec="seconds")

    async with db._lock:
        await db.conn.execute(
            """
            INSERT INTO telegram_users (
                tg_id,
                username,
                first_name,
                last_name,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                last_name = excluded.last_name,
                updated_at = excluded.updated_at
            """,
            (
                int(user.id),
                username,
                first_name,
                last_name,
                updated_at,
            ),
        )

        await db.conn.commit()


async def resolve_telegram_user(
    db: Database,
    identifier: str,
) -> dict[str, Any] | None:
    """Находит человека по ID или свежему username."""

    value = identifier.strip()

    if not value:
        return None

    if value.isdecimal():
        tg_id = int(value)

        if tg_id <= 0:
            return None

        async with db._lock:
            async with db.conn.execute(
                """
                SELECT
                    tg_id,
                    username,
                    first_name,
                    last_name
                FROM telegram_users
                WHERE tg_id = ?
                """,
                (tg_id,),
            ) as cursor:
                row = await cursor.fetchone()

        if row:
            return dict(row)

        return {
            "tg_id": tg_id,
            "username": None,
            "first_name": None,
            "last_name": None,
        }

    username = (
        value[1:]
        if value.startswith("@")
        else value
    )

    if not USERNAME_PATTERN.fullmatch(username):
        return None

    async with db._lock:
        async with db.conn.execute(
            """
            SELECT
                tg_id,
                username,
                first_name,
                last_name,
                updated_at
            FROM telegram_users
            WHERE username = ? COLLATE NOCASE
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (username,),
        ) as cursor:
            row = await cursor.fetchone()

    if row is None:
        return None

    # Не используем давно не обновлявшийся username:
    # человек мог сменить свой ник.
    try:
        updated_at = datetime.fromisoformat(
            str(row["updated_at"])
        )

        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(
                tzinfo=timezone.utc
            )

    except (TypeError, ValueError):
        return None

    if (
        datetime.now(timezone.utc) - updated_at
        > timedelta(days=7)
    ):
        return None

    return dict(row)


async def get_staff_role(
    db: Database,
    tg_id: int,
    settings: Settings,
) -> str | None:
    """Возвращает роль пользователя."""

    if tg_id in settings.admin_ids:
        return "owner"

    async with db._lock:
        async with db.conn.execute(
            "SELECT role FROM staff WHERE tg_id = ?",
            (tg_id,),
        ) as cursor:
            row = await cursor.fetchone()

    if row:
        return str(row["role"])

    if tg_id in settings.staff_ids:
        return "checker"

    return None


async def has_checkin_access(
    db: Database,
    tg_id: int,
    settings: Settings,
) -> bool:
    role = await get_staff_role(
        db,
        tg_id,
        settings,
    )

    return role in {"owner", "admin", "checker"}


async def has_admin_access(
    db: Database,
    tg_id: int,
    settings: Settings,
) -> bool:
    role = await get_staff_role(
        db,
        tg_id,
        settings,
    )

    return role in {"owner", "admin"}


async def add_staff(
    db: Database,
    tg_id: int,
    role: str,
    added_by: int,
    settings: Settings,
) -> None:
    """Добавляет сотрудника или меняет его роль."""

    if (
        isinstance(tg_id, bool)
        or not isinstance(tg_id, int)
        or tg_id <= 0
    ):
        raise ValueError(
            "Telegram ID должен быть положительным числом."
        )

    if role not in {"checker", "admin"}:
        raise ValueError("Неизвестная роль сотрудника.")

    if tg_id in settings.admin_ids:
        raise ValueError(
            "Нельзя менять роль владельца проекта."
        )

    created_at = datetime.now(
        timezone.utc
    ).isoformat(timespec="seconds")

    async with db._lock:
        await db.conn.execute(
            """
            INSERT INTO staff (
                tg_id,
                role,
                added_by,
                created_at
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                role = excluded.role,
                added_by = excluded.added_by,
                created_at = excluded.created_at
            """,
            (
                tg_id,
                role,
                added_by,
                created_at,
            ),
        )

        await db.conn.commit()


async def remove_staff(
    db: Database,
    tg_id: int,
    settings: Settings,
) -> bool:
    """Удаляет сотрудника, не затрагивая владельцев и роли из .env."""

    if tg_id in settings.admin_ids:
        raise ValueError(
            "Нельзя удалить владельца проекта."
        )

    if tg_id in settings.staff_ids:
        raise ValueError(
            "Этот проверяющий добавлен через STAFF_IDS в .env. "
            "Уберите его ID оттуда."
        )

    async with db._lock:
        cursor = await db.conn.execute(
            "DELETE FROM staff WHERE tg_id = ?",
            (tg_id,),
        )

        deleted = cursor.rowcount

        await cursor.close()
        await db.conn.commit()

    return deleted > 0


async def list_staff(
    db: Database,
    settings: Settings,
) -> list[dict[str, Any]]:
    """Возвращает сотрудников с username и признаком источника доступа."""

    async with db._lock:
        async with db.conn.execute(
            """
            SELECT
                s.tg_id,
                s.role,
                s.added_by,
                s.created_at,
                u.username,
                u.first_name,
                u.last_name
            FROM staff AS s
            LEFT JOIN telegram_users AS u
                ON u.tg_id = s.tg_id
            ORDER BY s.role, s.tg_id
            """
        ) as cursor:
            rows = await cursor.fetchall()

        result = {
            int(row["tg_id"]): dict(row)
            for row in rows
        }

        for tg_id in settings.staff_ids:
            if tg_id in result:
                continue

            async with db.conn.execute(
                """
                SELECT
                    username,
                    first_name,
                    last_name
                FROM telegram_users
                WHERE tg_id = ?
                """,
                (tg_id,),
            ) as cursor:
                user_row = await cursor.fetchone()

            user_data = (
                dict(user_row)
                if user_row
                else {}
            )

            result[tg_id] = {
                "tg_id": tg_id,
                "role": "checker",
                "added_by": None,
                "created_at": "из .env",
                "username": user_data.get("username"),
                "first_name": user_data.get("first_name"),
                "last_name": user_data.get("last_name"),
                "from_env": True,
            }

    for item in result.values():
        item.setdefault("from_env", False)

    return sorted(
        result.values(),
        key=lambda item: (
            item["role"],
            item["tg_id"],
        ),
    )


class TelegramUserRegistryMiddleware(BaseMiddleware):
    """Обновляет username пользователя при любом сообщении боту."""

    async def __call__(
        self,
        handler: Callable[
            [TelegramObject, dict[str, Any]],
            Awaitable[Any],
        ],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        db = data.get("db")
        user = getattr(event, "from_user", None)

        if db is not None and user is not None:
            try:
                settings = data.get("settings")
                profile = await db.get_user(int(user.id))
                is_registered = (
                    profile is not None
                    and settings is not None
                    and profile.get("consent_version")
                    == settings.consent_version
                )
                is_staff = (
                    settings is not None
                    and await has_checkin_access(
                        db,
                        int(user.id),
                        settings,
                    )
                )

                # Не создаём запись о случайном пользователе до
                # завершения регистрации и принятия согласия.
                if is_registered or is_staff:
                    await remember_telegram_user(
                        db,
                        user,
                    )
            except Exception:
                # Сбой обновления справочника
                # не должен ломать команды бота.
                pass

        return await handler(event, data)