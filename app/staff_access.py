"""Работа с ролями и доступом сотрудников."""

from datetime import datetime, timezone

from app.config import Settings
from app.database import Database


async def ensure_staff_table(db: Database) -> None:
    """Создаёт отдельную таблицу сотрудников."""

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
        await db.conn.commit()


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
    role = await get_staff_role(db, tg_id, settings)
    return role in {"owner", "admin", "checker"}


async def has_admin_access(
    db: Database,
    tg_id: int,
    settings: Settings,
) -> bool:
    role = await get_staff_role(db, tg_id, settings)
    return role in {"owner", "admin"}


async def add_staff(
    db: Database,
    tg_id: int,
    role: str,
    added_by: int,
    settings: Settings,
) -> None:
    if isinstance(tg_id, bool) or not isinstance(tg_id, int):
        raise ValueError("Telegram ID должен быть числом.")

    if tg_id <= 0:
        raise ValueError("Telegram ID должен быть положительным.")

    if role not in {"checker", "admin"}:
        raise ValueError("Неизвестная роль.")

    if tg_id in settings.admin_ids:
        raise ValueError("Нельзя менять роль владельца.")

    created_at = datetime.now(timezone.utc).isoformat(
        timespec="seconds"
    )

    async with db._lock:
        await db.conn.execute(
            """
            INSERT INTO staff (tg_id, role, added_by, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                role = excluded.role,
                added_by = excluded.added_by
            """,
            (tg_id, role, added_by, created_at),
        )
        await db.conn.commit()


async def remove_staff(
    db: Database,
    tg_id: int,
    settings: Settings,
) -> bool:
    if tg_id in settings.admin_ids:
        raise ValueError("Нельзя удалить владельца.")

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
) -> list[dict]:
    async with db._lock:
        async with db.conn.execute(
            """
            SELECT tg_id, role, added_by, created_at
            FROM staff
            ORDER BY role, tg_id
            """
        ) as cursor:
            rows = await cursor.fetchall()

    result = {
        int(row["tg_id"]): dict(row)
        for row in rows
    }

    for tg_id in settings.staff_ids:
        if tg_id not in result:
            result[tg_id] = {
                "tg_id": tg_id,
                "role": "checker",
                "added_by": None,
                "created_at": "из .env",
            }

    return sorted(
        result.values(),
        key=lambda item: (item["role"], item["tg_id"]),
    )
