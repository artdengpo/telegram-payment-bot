
from pathlib import Path
import shutil
from datetime import datetime


ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"

FILES = [
    "main.py",
    "admin.py",
    "ticket_checkin.py",
    "web_scanner.py",
    "receipt_admin.py",
]

BACKUP = ROOT / (
    "backup_before_staff_roles_"
    + datetime.now().strftime("%Y%m%d_%H%M%S")
)


def read_file(name):
    path = APP / name
    if not path.is_file():
        raise RuntimeError(f"Не найден файл: {path}")
    return path.read_text(encoding="utf-8")


def replace_once(content, old, new, filename):
    count = content.count(old)
    if count != 1:
        raise RuntimeError(
            f"{filename}: ожидался один фрагмент, найдено {count}. "
            "Файл не изменён."
        )
    return content.replace(old, new, 1)


def prepare_files():
    files = {name: read_file(name) for name in FILES}

    # --------------------------------------------------
    # ADMIN.PY
    # --------------------------------------------------

    name = "admin.py"
    content = files[name]

    content = replace_once(
        content,
        "from app.states import AdminUpload\n",
        (
            "from app.states import AdminUpload\n"
            "from app.staff_access import has_admin_access\n"
        ),
        name,
    )

    old = '''class IsAdmin(BaseFilter):
    """Проверяет администратора по числовому Telegram ID."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
    ) -> bool:
        user = message.from_user

        if user is None:
            return False

        if user.id not in settings.admin_ids:
            return False

        # Административные команды разрешены только
        # в личном чате с ботом.
        return message.chat.type == ChatType.PRIVATE


class IsAdminCallback(BaseFilter):
    """Проверяет права администратора для callback-запросов."""

    async def __call__(
        self,
        callback: CallbackQuery,
        settings: Settings,
    ) -> bool:
        user = callback.from_user

        if user.id not in settings.admin_ids:
            return False

        if not isinstance(callback.message, Message):
            return False

        return callback.message.chat.type == ChatType.PRIVATE
'''

    new = '''class IsAdmin(BaseFilter):
    """Проверяет права администратора."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
        db: Database,
    ) -> bool:
        user = message.from_user

        if user is None:
            return False

        if message.chat.type != ChatType.PRIVATE:
            return False

        return await has_admin_access(
            db,
            user.id,
            settings,
        )


class IsAdminCallback(BaseFilter):
    """Проверяет права администратора для кнопок."""

    async def __call__(
        self,
        callback: CallbackQuery,
        settings: Settings,
        db: Database,
    ) -> bool:
        if not isinstance(callback.message, Message):
            return False

        if callback.message.chat.type != ChatType.PRIVATE:
            return False

        return await has_admin_access(
            db,
            callback.from_user.id,
            settings,
        )
'''

    content = replace_once(content, old, new, name)
    files[name] = content

    # --------------------------------------------------
    # TICKET_CHECKIN.PY
    # --------------------------------------------------

    name = "ticket_checkin.py"
    content = files[name]

    content = replace_once(
        content,
        "from app.database import Database\n",
        (
            "from app.database import Database\n"
            "from app.staff_access import has_checkin_access\n"
        ),
        name,
    )

    old = '''class TicketCheckinAdminFilter(BaseFilter):
    """Разрешает проверку билетов только администраторам."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
    ) -> bool:
        user = message.from_user

        return (
            user is not None
            and user.id in settings.checkin_ids
            and message.chat.type == ChatType.PRIVATE
        )


class TicketCheckinCallbackFilter(BaseFilter):
    """Проверяет администратора для кнопок проверки билетов."""

    async def __call__(
        self,
        callback: CallbackQuery,
        settings: Settings,
    ) -> bool:
        return (
            callback.from_user.id in settings.checkin_ids
            and isinstance(callback.message, Message)
            and callback.message.chat.type == ChatType.PRIVATE
        )
'''

    new = '''class TicketCheckinAdminFilter(BaseFilter):
    """Разрешает проверку билетов сотрудникам с нужной ролью."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
        db: Database,
    ) -> bool:
        user = message.from_user

        if user is None:
            return False

        if message.chat.type != ChatType.PRIVATE:
            return False

        return await has_checkin_access(
            db,
            user.id,
            settings,
        )


class TicketCheckinCallbackFilter(BaseFilter):
    """Проверяет доступ сотрудника к кнопкам сканера."""

    async def __call__(
        self,
        callback: CallbackQuery,
        settings: Settings,
        db: Database,
    ) -> bool:
        if not isinstance(callback.message, Message):
            return False

        if callback.message.chat.type != ChatType.PRIVATE:
            return False

        return await has_checkin_access(
            db,
            callback.from_user.id,
            settings,
        )
'''

    content = replace_once(content, old, new, name)
    files[name] = content

    # --------------------------------------------------
    # WEB_SCANNER.PY
    # --------------------------------------------------

    name = "web_scanner.py"
    content = files[name]

    content = replace_once(
        content,
        "from app.ticket_checkin import _redeem_ticket\n",
        (
            "from app.ticket_checkin import _redeem_ticket\n"
            "from app.staff_access import has_checkin_access\n"
        ),
        name,
    )

    old = '''class ScannerAdminFilter(BaseFilter):
    """Разрешает запуск сканера только администраторам."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
    ) -> bool:
        return (
            message.from_user is not None
            and message.from_user.id in settings.checkin_ids
            and message.chat.type == ChatType.PRIVATE
        )
'''

    new = '''class ScannerAdminFilter(BaseFilter):
    """Разрешает запуск сканера сотрудникам с правом проверки."""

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

        return await has_checkin_access(
            db,
            message.from_user.id,
            settings,
        )
'''

    content = replace_once(content, old, new, name)

    old = '''        if admin_id not in settings.checkin_ids:
            logger.warning(
                "Mini App: пользователь ID %s "
                "не является главным администратором.",
                admin_id,
            )
'''

    new = '''        if not await has_checkin_access(
            db,
            admin_id,
            settings,
        ):
            logger.warning(
                "Mini App: у пользователя ID %s нет доступа к проверке.",
                admin_id,
            )
'''

    content = replace_once(content, old, new, name)
    files[name] = content

    # --------------------------------------------------
    # RECEIPT_ADMIN.PY
    # --------------------------------------------------

    name = "receipt_admin.py"
    content = files[name]

    content = replace_once(
        content,
        "from app.keyboards import admin_payment_review_keyboard\n",
        (
            "from app.keyboards import admin_payment_review_keyboard\n"
            "from app.staff_access import has_admin_access\n"
        ),
        name,
    )

    old = '''class ReceiptAdminFilter(BaseFilter):
    """Проверяет администратора."""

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


class ReceiptAdminCallbackFilter(BaseFilter):
    """Проверяет администратора для кнопок проверки чеков."""

    async def __call__(
        self,
        callback: CallbackQuery,
        settings: Settings,
    ) -> bool:
        user = callback.from_user

        if user.id not in settings.admin_ids:
            return False

        if not isinstance(callback.message, Message):
            return False

        return callback.message.chat.id == settings.admin_chat_id or (
            callback.message.chat.type == ChatType.PRIVATE
            and callback.message.chat.id in settings.admin_ids
        )
'''

    new = '''class ReceiptAdminFilter(BaseFilter):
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
'''

    content = replace_once(content, old, new, name)
    files[name] = content

    # --------------------------------------------------
    # MAIN.PY
    # --------------------------------------------------

    name = "main.py"
    content = files[name]

    content = replace_once(
        content,
        "from app.receipt_admin import create_receipt_admin_router\n",
        (
            "from app.receipt_admin import create_receipt_admin_router\n"
            "from app.staff_access import ensure_staff_table\n"
            "from app.staff_admin import create_staff_admin_router\n"
        ),
        name,
    )

    content = replace_once(
        content,
        "    dispatcher.include_router(create_admin_router())\n",
        (
            "    dispatcher.include_router(create_admin_router())\n"
            "    dispatcher.include_router(create_staff_admin_router())\n"
        ),
        name,
    )

    content = replace_once(
        content,
        "        await db.connect()\n",
        (
            "        await db.connect()\n"
            "        await ensure_staff_table(db)\n"
        ),
        name,
    )

    files[name] = content

    return files


STAFF_ACCESS = '''"""Работа с ролями и доступом сотрудников."""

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
'''


STAFF_ADMIN = '''"""Команды владельца для управления сотрудниками."""

from aiogram import Router
from aiogram.enums import ChatType
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import Message

from app.config import Settings
from app.database import Database
from app.staff_access import (
    add_staff,
    list_staff,
    remove_staff,
)


class OwnerFilter(BaseFilter):
    """Только владелец может управлять ролями."""

    async def __call__(
        self,
        message: Message,
        settings: Settings,
    ) -> bool:
        return (
            message.from_user is not None
            and message.chat.type == ChatType.PRIVATE
            and message.from_user.id in settings.admin_ids
        )


def create_staff_admin_router() -> Router:
    router = Router(name="staff_admin")
    router.message.filter(OwnerFilter())

    @router.message(Command("staff"))
    async def staff_list(
        message: Message,
        db: Database,
        settings: Settings,
    ) -> None:
        rows = await list_staff(db, settings)

        if not rows:
            await message.answer(
                "СОТРУДНИКИ\n\n"
                "Пока нет добавленных сотрудников.\n\n"
                "Добавить проверяющего:\n"
                "/staff_add ID checker\n\n"
                "Добавить администратора:\n"
                "/staff_add ID admin"
            )
            return

        lines = ["СОТРУДНИКИ", ""]

        for row in rows:
            role = (
                "Администратор"
                if row["role"] == "admin"
                else "Проверяющий"
            )
            lines.extend([
                f"ID: {row['tg_id']}",
                f"Роль: {role}",
                f"Добавлен: {row['created_at']}",
                "",
            ])

        lines.extend([
            "Добавить или изменить роль:",
            "/staff_add ID checker",
            "/staff_add ID admin",
            "",
            "Удалить сотрудника:",
            "/staff_remove ID",
        ])

        await message.answer("\\n".join(lines))

    @router.message(Command("staff_add"))
    async def staff_add_command(
        message: Message,
        command: CommandObject,
        db: Database,
        settings: Settings,
    ) -> None:
        parts = (command.args or "").split()

        if len(parts) != 2:
            await message.answer(
                "Формат команды:\\n"
                "/staff_add TELEGRAM_ID checker\\n"
                "/staff_add TELEGRAM_ID admin"
            )
            return

        try:
            tg_id = int(parts[0])
        except ValueError:
            await message.answer("Telegram ID должен быть числом.")
            return

        role = parts[1].lower()

        try:
            await add_staff(
                db,
                tg_id,
                role,
                message.from_user.id,
                settings,
            )
        except ValueError as error:
            await message.answer(str(error))
            return

        role_name = (
            "Администратор"
            if role == "admin"
            else "Проверяющий"
        )

        await message.answer(
            "СОТРУДНИК СОХРАНЁН\\n\\n"
            f"Telegram ID: {tg_id}\\n"
            f"Роль: {role_name}"
        )

    @router.message(Command("staff_remove"))
    async def staff_remove_command(
        message: Message,
        command: CommandObject,
        db: Database,
        settings: Settings,
    ) -> None:
        value = (command.args or "").strip()

        try:
            tg_id = int(value)
        except ValueError:
            await message.answer(
                "Формат: /staff_remove TELEGRAM_ID"
            )
            return

        try:
            removed = await remove_staff(
                db,
                tg_id,
                settings,
            )
        except ValueError as error:
            await message.answer(str(error))
            return

        if removed:
            await message.answer(
                f"Доступ для ID {tg_id} удалён."
            )
        else:
            await message.answer(
                f"Сотрудник с ID {tg_id} не найден."
            )

    return router
'''


def main():
    if not APP.is_dir():
        raise RuntimeError("Папка app не найдена.")

    # Сначала готовим и проверяем все изменения в памяти.
    updated = prepare_files()

    # Создаём резервную копию исходных файлов.
    BACKUP.mkdir(parents=True, exist_ok=False)

    for name in FILES:
        shutil.copy2(
            APP / name,
            BACKUP / name,
        )

    # Записываем обновлённые версии.
    for name, content in updated.items():
        (APP / name).write_text(
            content,
            encoding="utf-8",
        )

    # Создаём два новых модуля.
    (APP / "staff_access.py").write_text(
        STAFF_ACCESS,
        encoding="utf-8",
    )

    (APP / "staff_admin.py").write_text(
        STAFF_ADMIN,
        encoding="utf-8",
    )

    print("ГОТОВО!")
    print("Система ролей установлена.")
    print(f"Резервная копия: {BACKUP}")
    print("Изменены файлы:")
    for name in FILES:
        print(f"  app/{name}")
    print("Созданы файлы:")
    print("  app/staff_access.py")
    print("  app/staff_admin.py")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print("ОШИБКА УСТАНОВКИ:")
        print(error)
        print("Исходные файлы не должны быть изменены.")
        raise
