"""Асинхронная работа с базой данных SQLite."""

import asyncio
import os

from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import aiosqlite

from app.config import resolve_project_path


# ============================================================
# КЛЮЧИ НАСТРОЕК
# ============================================================

SETTING_KEYS = frozenset({
    "link_sbp",
    "link_tbank",
    "link_alfa",
    "link_vtb",
    "payment_details",
    "support_contact",
    "qr_filename",
})


SETTING_MAX_LENGTHS = {
    "link_sbp": 2048,
    "link_tbank": 2048,
    "link_alfa": 2048,
    "link_vtb": 2048,
    "payment_details": 1500,
    "support_contact": 200,
    "qr_filename": 255,
}


# ============================================================
# SQL-КОМАНДЫ
# Каждая команда выполняется отдельно.
# ============================================================

CREATE_USERS_TABLE = (
    "CREATE TABLE IF NOT EXISTS users ("
    "tg_id INTEGER PRIMARY KEY, "
    "last_name TEXT NOT NULL, "
    "first_name TEXT NOT NULL, "
    "email TEXT NOT NULL, "
    "source TEXT NOT NULL "
    "CHECK (source IN ('site', 'direct')), "
    "consent_version TEXT NOT NULL, "
    "consent_at TEXT NOT NULL"
    ")"
)

CREATE_PAYMENTS_TABLE = (
    "CREATE TABLE IF NOT EXISTS payments ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "tg_id INTEGER NOT NULL, "
    "amount_rub INTEGER NOT NULL "
    "CHECK (amount_rub > 0), "
    "status TEXT NOT NULL DEFAULT 'pending' "
    "CHECK (status IN ('pending', 'paid', 'rejected')), "
    "created_at TEXT NOT NULL, "
    "FOREIGN KEY (tg_id) "
    "REFERENCES users(tg_id) ON DELETE CASCADE"
    ")"
)

CREATE_SETTINGS_TABLE = (
    "CREATE TABLE IF NOT EXISTS settings ("
    "key TEXT PRIMARY KEY, "
    "value TEXT NOT NULL"
    ")"
)

CREATE_PENDING_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_payments_pending "
    "ON payments(tg_id) "
    "WHERE status = 'pending'"
)

CREATE_TG_ID_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_payments_tg_id "
    "ON payments(tg_id)"
)


# ============================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ============================================================

def _now_utc() -> str:
    """Возвращает текущее время UTC."""

    return datetime.now(
        timezone.utc
    ).isoformat(timespec="seconds")


def _validate_qr_filename(value: str) -> str:
    """Проверяет относительный путь к изображению QR."""

    if not isinstance(value, str):
        raise TypeError(
            "Имя QR-файла должно быть строкой"
        )

    if not value or len(value) > 255:
        raise ValueError(
            "Некорректная длина пути QR-файла"
        )

    if "\x00" in value or "\\" in value:
        raise ValueError(
            "Недопустимые символы в пути QR-файла"
        )

    if value.startswith("/"):
        raise ValueError(
            "Абсолютный путь QR-файла запрещён"
        )

    parts = value.split("/")

    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(
            "Некорректный относительный путь QR-файла"
        )

    parsed = PurePosixPath(value)

    if parsed.suffix.lower() not in {
        ".jpg",
        ".jpeg",
        ".png",
    }:
        raise ValueError(
            "QR-файл должен иметь формат JPG, JPEG или PNG"
        )

    resolved = resolve_project_path(
        value,
        variable_name="QR_FILENAME",
    )

    project_root = Path(__file__).resolve().parent.parent

    return resolved.relative_to(
        project_root
    ).as_posix()


async def _execute(
    connection: aiosqlite.Connection,
    query: str,
    parameters: tuple = (),
) -> None:
    """Выполняет SQL-команду без получения результата."""

    cursor = await connection.execute(
        query,
        parameters,
    )

    await cursor.close()


# ============================================================
# ОСНОВНОЙ КЛАСС БАЗЫ ДАННЫХ
# ============================================================

class Database:
    """Асинхронный интерфейс работы с SQLite."""

    def __init__(
        self,
        path: str | Path,
        *,
        qr_filename: str = "assets/payment_qr.jpg",
    ) -> None:

        self._path = resolve_project_path(
            path,
            variable_name="DB_PATH",
        )

        self._default_qr_filename = _validate_qr_filename(
            qr_filename
        )

        self._conn: aiosqlite.Connection | None = None

        self._lock = asyncio.Lock()

    # --------------------------------------------------------
    # ПОДКЛЮЧЕНИЕ
    # --------------------------------------------------------

    @property
    def conn(self) -> aiosqlite.Connection:
        """Возвращает действующее подключение."""

        if self._conn is None:
            raise RuntimeError(
                "База данных не подключена"
            )

        return self._conn

    async def connect(self) -> None:
        """Подключается к SQLite и создаёт структуру базы."""

        if self._conn is not None:
            return

        self._path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        if self._path.exists() and self._path.is_dir():
            raise RuntimeError(
                "DB_PATH должен указывать на файл"
            )

        connection = await aiosqlite.connect(
            self._path,
            timeout=10.0,
        )

        try:
            connection.row_factory = aiosqlite.Row

            # Настройки SQLite.
            await _execute(
                connection,
                "PRAGMA foreign_keys = ON",
            )

            await _execute(
                connection,
                "PRAGMA journal_mode = WAL",
            )

            await _execute(
                connection,
                "PRAGMA secure_delete = ON",
            )

            await _execute(
                connection,
                "PRAGMA busy_timeout = 10000",
            )

            await _execute(
                connection,
                "PRAGMA synchronous = FULL",
            )

            # Создание таблиц.
            await _execute(
                connection,
                CREATE_USERS_TABLE,
            )

            await _execute(
                connection,
                CREATE_PAYMENTS_TABLE,
            )

            await _execute(
                connection,
                CREATE_SETTINGS_TABLE,
            )

            # Создание индексов.
            await _execute(
                connection,
                CREATE_PENDING_INDEX,
            )

            await _execute(
                connection,
                CREATE_TG_ID_INDEX,
            )

            # Добавляем настройку QR при первом запуске.
            await _execute(
                connection,
                "INSERT OR IGNORE INTO settings (key, value) "
                "VALUES (?, ?)",
                (
                    "qr_filename",
                    self._default_qr_filename,
                ),
            )

            await connection.commit()

            # Ограничиваем права доступа к базе в Linux.
            if os.name == "posix":
                os.chmod(
                    self._path,
                    0o600,
                )

            self._conn = connection

        except Exception:
            await connection.close()
            raise

    # --------------------------------------------------------
    # ЗАКРЫТИЕ
    # --------------------------------------------------------

    async def close(self) -> None:
        """Закрывает соединение с базой данных."""

        async with self._lock:
            if self._conn is None:
                return

            connection = self._conn
            self._conn = None

            await connection.close()

    # --------------------------------------------------------
    # РЕГИСТРАЦИЯ ПОЛЬЗОВАТЕЛЯ
    # --------------------------------------------------------

    async def register(
        self,
        tg_id: int,
        last_name: str,
        first_name: str,
        email: str,
        source: str,
        consent_version: str,
        amount_rub: int,
        consent_at: str | None = None,
    ) -> None:
        """Сохраняет анкету после согласия пользователя."""

        if isinstance(tg_id, bool) or not isinstance(tg_id, int):
            raise ValueError("Некорректный Telegram ID")

        if tg_id <= 0:
            raise ValueError("Некорректный Telegram ID")

        if source not in {"site", "direct"}:
            raise ValueError("Некорректный источник регистрации")

        if isinstance(amount_rub, bool) or not isinstance(amount_rub, int):
            raise ValueError("Некорректная сумма платежа")

        if amount_rub <= 0:
            raise ValueError("Сумма должна быть положительной")

        if not all(
            isinstance(value, str) and value
            for value in (last_name, first_name, email)
        ):
            raise ValueError("Анкета содержит пустые поля")

        if len(last_name) > 50:
            raise ValueError("Слишком длинная фамилия")

        if len(first_name) > 50:
            raise ValueError("Слишком длинное имя")

        if len(email) > 254:
            raise ValueError("Слишком длинный e-mail")

        if not consent_version or len(consent_version) > 50:
            raise ValueError("Некорректная версия согласия")

        now = _now_utc()
        consent_timestamp = consent_at or now

        if (
            not isinstance(consent_timestamp, str)
            or not consent_timestamp
            or len(consent_timestamp) > 64
        ):
            raise ValueError("Некорректное время согласия")

        async with self._lock:
            connection = self.conn

            try:
                await connection.execute("BEGIN IMMEDIATE")

                await connection.execute(
                    "INSERT INTO users ("
                    "tg_id, last_name, first_name, email, "
                    "source, consent_version, consent_at"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(tg_id) DO UPDATE SET "
                    "last_name = excluded.last_name, "
                    "first_name = excluded.first_name, "
                    "email = excluded.email, "
                    "source = excluded.source, "
                    "consent_version = excluded.consent_version, "
                    "consent_at = excluded.consent_at",
                    (
                        tg_id,
                        last_name,
                        first_name,
                        email,
                        source,
                        consent_version,
                        consent_timestamp,
                    ),
                )

                cursor = await connection.execute(
                    "UPDATE payments "
                    "SET amount_rub = ?, created_at = ? "
                    "WHERE tg_id = ? AND status = 'pending'",
                    (
                        amount_rub,
                        now,
                        tg_id,
                    ),
                )

                payment_exists = cursor.rowcount > 0
                await cursor.close()

                if not payment_exists:
                    await connection.execute(
                        "INSERT INTO payments ("
                        "tg_id, amount_rub, status, created_at"
                        ") VALUES (?, ?, 'pending', ?)",
                        (
                            tg_id,
                            amount_rub,
                            now,
                        ),
                    )

                await connection.commit()

            except Exception:
                await connection.rollback()
                raise

    # --------------------------------------------------------
    # ПРОВЕРКА ПОЛЬЗОВАТЕЛЯ
    # --------------------------------------------------------

    async def has_user(
        self,
        tg_id: int,
    ) -> bool:
        """Проверяет, есть ли пользователь в базе."""

        async with self._lock:
            async with self.conn.execute(
                "SELECT 1 FROM users "
                "WHERE tg_id = ? LIMIT 1",
                (tg_id,),
            ) as cursor:

                row = await cursor.fetchone()

        return row is not None

    # --------------------------------------------------------
    # УДАЛЕНИЕ ПОЛЬЗОВАТЕЛЯ
    # --------------------------------------------------------

    async def delete_user(
        self,
        tg_id: int,
    ) -> None:
        """Удаляет анкету и связанные с ней платежи."""

        async with self._lock:
            connection = self.conn

            try:
                await connection.execute(
                    "BEGIN IMMEDIATE"
                )

                await _execute(
                    connection,
                    "DELETE FROM users WHERE tg_id = ?",
                    (tg_id,),
                )

                await connection.commit()

            except Exception:
                await connection.rollback()
                raise

    # --------------------------------------------------------
    # ПОЛУЧЕНИЕ НАСТРОЙКИ
    # --------------------------------------------------------

    async def get_setting(
        self,
        key: str,
    ) -> str:
        """
        Получает настройку по ключу.

        При отсутствии ключа возвращает пустую строку.
        """

        async with self._lock:
            async with self.conn.execute(
                "SELECT value FROM settings WHERE key = ?",
                (key,),
            ) as cursor:

                row = await cursor.fetchone()

        if row is None:
            return ""

        return str(row["value"])

    # --------------------------------------------------------
    # СОХРАНЕНИЕ НАСТРОЙКИ
    # --------------------------------------------------------

    async def set_setting(
        self,
        key: str,
        value: str,
    ) -> None:
        """Сохраняет настройку с проверкой допустимого ключа."""

        if key not in SETTING_KEYS:
            raise ValueError(
                "Неизвестный ключ настройки"
            )

        if not isinstance(value, str):
            raise TypeError(
                "Значение настройки должно быть строкой"
            )

        if len(value) > SETTING_MAX_LENGTHS[key]:
            raise ValueError(
                "Значение настройки превышает допустимую длину"
            )

        if "\x00" in value:
            raise ValueError(
                "Значение содержит недопустимый символ"
            )

        if key == "qr_filename":
            value = _validate_qr_filename(value)

        async with self._lock:
            connection = self.conn

            try:
                await _execute(
                    connection,
                    "INSERT INTO settings (key, value) "
                    "VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET "
                    "value = excluded.value",
                    (
                        key,
                        value,
                    ),
                )

                await connection.commit()

            except Exception:
                await connection.rollback()
                raise

    # --------------------------------------------------------
    # ЭКСПОРТ ЗАПИСЕЙ
    # --------------------------------------------------------

    async def export_rows(
        self,
    ) -> list[tuple[Any, ...]]:
        """Получает все заявки для формирования CSV и XLSX."""

        query = (
            "SELECT "
            "p.id, "
            "u.tg_id, "
            "u.last_name, "
            "u.first_name, "
            "u.email, "
            "u.source, "
            "p.amount_rub, "
            "p.status, "
            "p.created_at, "
            "u.consent_version, "
            "u.consent_at "
            "FROM payments AS p "
            "INNER JOIN users AS u "
            "ON u.tg_id = p.tg_id "
            "ORDER BY p.id ASC"
        )

        async with self._lock:
            async with self.conn.execute(query) as cursor:
                rows = await cursor.fetchall()

        return [
            tuple(row)
            for row in rows
        ]
    async def get_admin_stats(self) -> dict[str, int]:
        """Возвращает основные показатели для админ-панели."""

        query = (
            "SELECT "
            "(SELECT COUNT(*) FROM users) AS users_total, "
            "COUNT(*) AS payments_total, "
            "COALESCE(SUM(CASE WHEN status = 'pending' "
            "THEN 1 ELSE 0 END), 0) AS pending_count, "
            "COALESCE(SUM(CASE WHEN status = 'paid' "
            "THEN 1 ELSE 0 END), 0) AS paid_count, "
            "COALESCE(SUM(CASE WHEN status = 'rejected' "
            "THEN 1 ELSE 0 END), 0) AS rejected_count, "
            "COALESCE(SUM(CASE WHEN status = 'pending' "
            "THEN amount_rub ELSE 0 END), 0) AS pending_amount, "
            "COALESCE(SUM(CASE WHEN status = 'paid' "
            "THEN amount_rub ELSE 0 END), 0) AS paid_amount "
            "FROM payments"
        )

        async with self._lock:
            async with self.conn.execute(query) as cursor:
                row = await cursor.fetchone()

        if row is None:
            return {
                "users_total": 0,
                "payments_total": 0,
                "pending_count": 0,
                "paid_count": 0,
                "rejected_count": 0,
                "pending_amount": 0,
                "paid_amount": 0,
            }

        return {
            key: int(row[key] or 0)
            for key in (
                "users_total",
                "payments_total",
                "pending_count",
                "paid_count",
                "rejected_count",
                "pending_amount",
                "paid_amount",
            )
        }
    async def get_admin_users_page(
        self,
        page: int,
        page_size: int = 5,
    ) -> tuple[int, list[dict[str, Any]]]:
        """Возвращает страницу пользователей для админ-панели."""

        if isinstance(page, bool) or not isinstance(page, int) or page < 0:
            raise ValueError("Некорректный номер страницы")

        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not 1 <= page_size <= 50
        ):
            raise ValueError("Некорректный размер страницы")

        offset = page * page_size

        async with self._lock:
            async with self.conn.execute(
                "SELECT COUNT(*) AS total FROM users"
            ) as cursor:
                count_row = await cursor.fetchone()

            query = (
                "SELECT "
                "u.tg_id, "
                "u.last_name, "
                "u.first_name, "
                "p.id AS payment_id, "
                "p.amount_rub AS payment_amount, "
                "p.status AS payment_status "
                "FROM users AS u "
                "LEFT JOIN payments AS p ON p.id = ("
                "SELECT p2.id FROM payments AS p2 "
                "WHERE p2.tg_id = u.tg_id "
                "ORDER BY p2.id DESC LIMIT 1"
                ") "
                "ORDER BY COALESCE(p.id, 0) DESC, u.tg_id DESC "
                "LIMIT ? OFFSET ?"
            )

            async with self.conn.execute(
                query,
                (page_size, offset),
            ) as cursor:
                rows = await cursor.fetchall()

        total = int(count_row["total"] or 0)

        return total, [dict(row) for row in rows]

    async def get_admin_user_details(
        self,
        tg_id: int,
    ) -> dict[str, Any] | None:
        """Возвращает подробную информацию о пользователе."""

        if isinstance(tg_id, bool) or not isinstance(tg_id, int) or tg_id <= 0:
            raise ValueError("Некорректный Telegram ID")

        query = (
            "SELECT "
            "u.tg_id, "
            "u.last_name, "
            "u.first_name, "
            "u.email, "
            "u.source, "
            "u.consent_version, "
            "u.consent_at, "
            "p.id AS payment_id, "
            "p.amount_rub AS payment_amount, "
            "p.status AS payment_status, "
            "p.created_at AS payment_created_at, "
            "(SELECT COUNT(*) FROM payments "
            "WHERE tg_id = u.tg_id) AS payments_total, "
            "(SELECT COALESCE(SUM(amount_rub), 0) "
            "FROM payments WHERE tg_id = u.tg_id "
            "AND status = 'paid') AS paid_amount "
            "FROM users AS u "
            "LEFT JOIN payments AS p ON p.id = ("
            "SELECT p2.id FROM payments AS p2 "
            "WHERE p2.tg_id = u.tg_id "
            "ORDER BY p2.id DESC LIMIT 1"
            ") "
            "WHERE u.tg_id = ?"
        )

        async with self._lock:
            async with self.conn.execute(
                query,
                (tg_id,),
            ) as cursor:
                row = await cursor.fetchone()

        return dict(row) if row is not None else None