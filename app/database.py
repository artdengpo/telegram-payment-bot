"""Асинхронная работа с базой данных SQLite."""

import asyncio
import os
import secrets

from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

import aiosqlite

from app.config import resolve_project_path


# ============================================================
# НАСТРОЙКИ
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
# ТАБЛИЦЫ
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
    "amount_rub INTEGER NOT NULL CHECK (amount_rub > 0), "
    "status TEXT NOT NULL DEFAULT 'pending' "
    "CHECK (status IN ('pending', 'paid', 'rejected')), "
    "created_at TEXT NOT NULL, "
    "FOREIGN KEY (tg_id) REFERENCES users(tg_id) ON DELETE CASCADE"
    ")"
)

CREATE_SETTINGS_TABLE = (
    "CREATE TABLE IF NOT EXISTS settings ("
    "key TEXT PRIMARY KEY, "
    "value TEXT NOT NULL"
    ")"
)

CREATE_ORDERS_TABLE = (
    "CREATE TABLE IF NOT EXISTS orders ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "tg_id INTEGER NOT NULL, "
    "ticket_count INTEGER NOT NULL CHECK (ticket_count BETWEEN 1 AND 10), "
    "total_amount_rub INTEGER NOT NULL CHECK (total_amount_rub > 0), "
    "status TEXT NOT NULL DEFAULT 'pending' "
    "CHECK (status IN ('pending', 'partially_paid', 'paid', 'cancelled')), "
    "created_at TEXT NOT NULL, "
    "FOREIGN KEY (tg_id) REFERENCES users(tg_id) ON DELETE CASCADE"
    ")"
)

CREATE_PARTICIPANTS_TABLE = (
    "CREATE TABLE IF NOT EXISTS participants ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "order_id INTEGER NOT NULL, "
    "position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 10), "
    "last_name TEXT NOT NULL, "
    "first_name TEXT NOT NULL, "
    "patronymic TEXT, "
    "ticket_status TEXT NOT NULL DEFAULT 'not_issued' "
    "CHECK (ticket_status IN ('not_issued', 'issued')), "
    "ticket_code TEXT, "
    "UNIQUE(order_id, position), "
    "FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE"
    ")"
)


# ============================================================
# МИГРАЦИИ СУЩЕСТВУЮЩЕЙ БАЗЫ
# ============================================================

USER_MIGRATION_COLUMNS = {
    "patronymic": "TEXT",
    "phone": "TEXT",
}

PARTICIPANT_MIGRATION_COLUMNS = {
    "ticket_code": "TEXT",
}

PAYMENT_MIGRATION_COLUMNS = {
    "payment_provider": "TEXT NOT NULL DEFAULT 'manual'",
    "provider_qrc_id": "TEXT",
    "provider_operation_id": "TEXT",
    "qr_payload": "TEXT",
    "qr_expires_at": "TEXT",
    "paid_at": "TEXT",
    "order_id": "INTEGER",
    "participant_id": "INTEGER",
    "receipt_file_id": "TEXT",
    "receipt_file_type": "TEXT",
    "receipt_status": "TEXT NOT NULL DEFAULT 'none'",
    "receipt_submitted_at": "TEXT",
}


# ============================================================
# ИНДЕКСЫ
# ============================================================

CREATE_TG_ID_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_payments_tg_id "
    "ON payments(tg_id)"
)

CREATE_ORDERS_USER_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_orders_tg_id "
    "ON orders(tg_id)"
)

CREATE_PARTICIPANTS_ORDER_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_participants_order_id "
    "ON participants(order_id)"
)

CREATE_PAYMENTS_ORDER_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_payments_order_id "
    "ON payments(order_id)"
)

CREATE_PAYMENTS_PARTICIPANT_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_payments_participant_id "
    "ON payments(participant_id)"
)

CREATE_PROVIDER_QRC_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_payments_provider_qrc_id "
    "ON payments(provider_qrc_id)"
)

CREATE_PROVIDER_OPERATION_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS "
    "ux_payments_provider_operation_id "
    "ON payments(provider_operation_id) "
    "WHERE provider_operation_id IS NOT NULL "
    "AND provider_operation_id <> ''"
)

CREATE_RECEIPT_STATUS_INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_payments_receipt_status "
    "ON payments(receipt_status)"
)


# ============================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ============================================================

def _now_utc() -> str:
    return datetime.now(
        timezone.utc
    ).isoformat(timespec="seconds")


def _execute_sync_placeholder() -> None:
    """Заглушка для документирования структуры модуля."""
    return None


async def _execute(
    connection: aiosqlite.Connection,
    query: str,
    parameters: tuple = (),
) -> None:
    cursor = await connection.execute(
        query,
        parameters,
    )
    await cursor.close()


def _validate_qr_filename(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("Имя QR-файла должно быть строкой")

    if not value or len(value) > 255:
        raise ValueError("Некорректная длина пути QR-файла")

    if "\x00" in value or "\\" in value or value.startswith("/"):
        raise ValueError("Недопустимый путь QR-файла")

    parts = value.split("/")

    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("Некорректный относительный путь")

    parsed = PurePosixPath(value)

    if parsed.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        raise ValueError("QR-файл должен быть JPG, JPEG или PNG")

    resolved = resolve_project_path(
        value,
        variable_name="QR_FILENAME",
    )

    root = Path(__file__).resolve().parent.parent

    return resolved.relative_to(root).as_posix()


def _validate_participant(
    participant: dict[str, Any],
) -> tuple[str, str, str | None]:
    if not isinstance(participant, dict):
        raise ValueError("Некорректные данные участника")

    last_name = participant.get("last_name")
    first_name = participant.get("first_name")
    patronymic = participant.get("patronymic")

    if not isinstance(last_name, str) or not last_name.strip():
        raise ValueError("Не указана фамилия")

    if not isinstance(first_name, str) or not first_name.strip():
        raise ValueError("Не указано имя")

    if patronymic is not None and not isinstance(patronymic, str):
        raise ValueError("Некорректное отчество")

    last_name = " ".join(last_name.split())
    first_name = " ".join(first_name.split())
    patronymic = " ".join(patronymic.split()) if patronymic else None

    if len(last_name) > 50 or len(first_name) > 50:
        raise ValueError("Слишком длинное имя или фамилия")

    if patronymic and len(patronymic) > 50:
        raise ValueError("Слишком длинное отчество")

    return last_name, first_name, patronymic


# ============================================================
# БАЗА ДАННЫХ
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

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База данных не подключена")
        return self._conn

    async def connect(self) -> None:
        """Подключение и безопасное обновление структуры БД."""

        if self._conn is not None:
            return

        self._path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        connection = await aiosqlite.connect(
            self._path,
            timeout=10.0,
        )

        try:
            connection.row_factory = aiosqlite.Row

            await _execute(connection, "PRAGMA foreign_keys = ON")
            await _execute(connection, "PRAGMA journal_mode = WAL")
            await _execute(connection, "PRAGMA secure_delete = ON")
            await _execute(connection, "PRAGMA busy_timeout = 10000")
            await _execute(connection, "PRAGMA synchronous = FULL")

            # Основные таблицы.
            await _execute(connection, CREATE_USERS_TABLE)
            await _execute(connection, CREATE_PAYMENTS_TABLE)
            await _execute(connection, CREATE_SETTINGS_TABLE)
            await _execute(connection, CREATE_ORDERS_TABLE)
            await _execute(connection, CREATE_PARTICIPANTS_TABLE)

            # Обновление таблицы users.
            async with connection.execute(
                "PRAGMA table_info(users)"
            ) as cursor:
                user_columns = {
                    row["name"]
                    for row in await cursor.fetchall()
                }

            for name, definition in USER_MIGRATION_COLUMNS.items():
                if name not in user_columns:
                    await _execute(
                        connection,
                        f"ALTER TABLE users ADD COLUMN {name} {definition}",
                    )

            # Обновление таблицы participants.
            async with connection.execute(
                "PRAGMA table_info(participants)"
            ) as cursor:
                participant_columns = {
                    row["name"]
                    for row in await cursor.fetchall()
                }

            for name, definition in PARTICIPANT_MIGRATION_COLUMNS.items():
                if name not in participant_columns:
                    await _execute(
                        connection,
                        f"ALTER TABLE participants ADD COLUMN {name} {definition}",
                    )

            # Обновление таблицы payments.
            async with connection.execute(
                "PRAGMA table_info(payments)"
            ) as cursor:
                payment_columns = {
                    row["name"]
                    for row in await cursor.fetchall()
                }

            for name, definition in PAYMENT_MIGRATION_COLUMNS.items():
                if name not in payment_columns:
                    await _execute(
                        connection,
                        f"ALTER TABLE payments ADD COLUMN {name} {definition}",
                    )

            # Убираем старое ограничение на один pending-платёж
            # у всего пользователя.
            await _execute(
                connection,
                "DROP INDEX IF EXISTS ux_payments_pending",
            )

            # Старый уникальный индекс QR заменяем обычным:
            # один QR заказчика может использоваться многими людьми.
            await _execute(
                connection,
                "DROP INDEX IF EXISTS ux_payments_provider_qrc_id",
            )

            # Индексы.
            for query in (
                CREATE_TG_ID_INDEX,
                CREATE_ORDERS_USER_INDEX,
                CREATE_PARTICIPANTS_ORDER_INDEX,
                CREATE_PAYMENTS_ORDER_INDEX,
                CREATE_PAYMENTS_PARTICIPANT_INDEX,
                CREATE_PROVIDER_QRC_INDEX,
                CREATE_PROVIDER_OPERATION_INDEX,
                CREATE_RECEIPT_STATUS_INDEX,
            ):
                await _execute(
                    connection,
                    query,
                )

            await _execute(
                connection,
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                ("qr_filename", self._default_qr_filename),
            )

            await connection.commit()

            if os.name == "posix":
                os.chmod(
                    self._path,
                    0o600,
                )

            self._conn = connection

        except Exception:
            await connection.close()
            raise

    async def close(self) -> None:
        async with self._lock:
            if self._conn is None:
                return

            connection = self._conn
            self._conn = None
            await connection.close()

    # --------------------------------------------------------
    # ПОКУПАТЕЛИ
    # --------------------------------------------------------

    async def register(
        self,
        tg_id: int,
        last_name: str,
        first_name: str,
        email: str,
        source: str,
        consent_version: str,
        consent_at: str | None = None,
        patronymic: str | None = None,
        phone: str = "",
    ) -> None:
        """Создаёт или обновляет профиль покупателя."""

        if isinstance(tg_id, bool) or not isinstance(tg_id, int) or tg_id <= 0:
            raise ValueError("Некорректный Telegram ID")

        if source not in {"site", "direct"}:
            raise ValueError("Некорректный источник регистрации")

        if not all(
            isinstance(value, str) and value.strip()
            for value in (last_name, first_name, email, phone)
        ):
            raise ValueError("Не заполнены обязательные поля")

        if len(last_name) > 50 or len(first_name) > 50:
            raise ValueError("Имя или фамилия слишком длинные")

        if patronymic is not None and len(patronymic) > 50:
            raise ValueError("Слишком длинное отчество")

        if len(email) > 254 or len(phone) > 30:
            raise ValueError("Слишком длинный e-mail или телефон")

        if not consent_version or len(consent_version) > 50:
            raise ValueError("Некорректная версия согласия")

        now = _now_utc()
        consent_timestamp = consent_at or now

        if len(consent_timestamp) > 64:
            raise ValueError("Некорректное время согласия")

        async with self._lock:
            connection = self.conn

            try:
                await connection.execute("BEGIN IMMEDIATE")

                await connection.execute(
                    "INSERT INTO users ("
                    "tg_id, last_name, first_name, email, "
                    "source, consent_version, consent_at, "
                    "patronymic, phone"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(tg_id) DO UPDATE SET "
                    "last_name = excluded.last_name, "
                    "first_name = excluded.first_name, "
                    "email = excluded.email, "
                    "source = excluded.source, "
                    "consent_version = excluded.consent_version, "
                    "consent_at = excluded.consent_at, "
                    "patronymic = excluded.patronymic, "
                    "phone = excluded.phone",
                    (
                        tg_id,
                        last_name.strip(),
                        first_name.strip(),
                        email.strip(),
                        source,
                        consent_version,
                        consent_timestamp,
                        patronymic,
                        phone.strip(),
                    ),
                )

                await connection.commit()

            except Exception:
                await connection.rollback()
                raise

    async def has_user(
        self,
        tg_id: int,
    ) -> bool:
        async with self._lock:
            async with self.conn.execute(
                "SELECT 1 FROM users WHERE tg_id = ? LIMIT 1",
                (tg_id,),
            ) as cursor:
                row = await cursor.fetchone()

        return row is not None

    async def get_user(
        self,
        tg_id: int,
    ) -> dict[str, Any] | None:
        async with self._lock:
            async with self.conn.execute(
                "SELECT * FROM users WHERE tg_id = ?",
                (tg_id,),
            ) as cursor:
                row = await cursor.fetchone()

        return dict(row) if row is not None else None

    async def update_user_consent(
        self,
        tg_id: int,
        consent_version: str,
        consent_at: str,
    ) -> bool:
        """Обновляет версию и время согласия существующего пользователя."""

        if not consent_version or len(consent_version) > 50:
            raise ValueError("Некорректная версия согласия")

        if not consent_at or len(consent_at) > 64:
            raise ValueError("Некорректное время согласия")

        async with self._lock:
            connection = self.conn

            try:
                await connection.execute("BEGIN IMMEDIATE")

                cursor = await connection.execute(
                    "UPDATE users SET consent_version = ?, consent_at = ? "
                    "WHERE tg_id = ?",
                    (consent_version, consent_at, tg_id),
                )
                updated = cursor.rowcount
                await cursor.close()

                await connection.commit()
                return updated == 1

            except Exception:
                await connection.rollback()
                raise

    async def delete_user(
        self,
        tg_id: int,
    ) -> None:
        async with self._lock:
            connection = self.conn

            try:
                await connection.execute("BEGIN IMMEDIATE")

                await _execute(
                    connection,
                    "DELETE FROM users WHERE tg_id = ?",
                    (tg_id,),
                )

                # Справочник Telegram-профилей не связан внешним ключом
                # с users. Проверяем наличие служебных таблиц, поскольку
                # Database может использоваться отдельно от staff middleware.
                async with connection.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' "
                    "AND name IN ('telegram_users', 'staff')"
                ) as cursor:
                    support_tables = {
                        row["name"]
                        for row in await cursor.fetchall()
                    }

                if "telegram_users" in support_tables:
                    if "staff" in support_tables:
                        await _execute(
                            connection,
                            "DELETE FROM telegram_users "
                            "WHERE tg_id = ? "
                            "AND NOT EXISTS ("
                            "SELECT 1 FROM staff WHERE staff.tg_id = ?"
                            ")",
                            (tg_id, tg_id),
                        )
                    else:
                        await _execute(
                            connection,
                            "DELETE FROM telegram_users WHERE tg_id = ?",
                            (tg_id,),
                        )

                await connection.commit()

            except Exception:
                await connection.rollback()
                raise

    # --------------------------------------------------------
    # ЗАКАЗЫ
    # --------------------------------------------------------

    async def create_order(
        self,
        tg_id: int,
        participants: list[dict[str, Any]],
        price_per_ticket_rub: int,
    ) -> int:
        """Создаёт заказ и отдельный платёж на каждого участника."""

        if not isinstance(participants, list) or not 1 <= len(participants) <= 10:
            raise ValueError("Количество билетов должно быть от 1 до 10")

        if (
            isinstance(price_per_ticket_rub, bool)
            or not isinstance(price_per_ticket_rub, int)
            or price_per_ticket_rub <= 0
        ):
            raise ValueError("Некорректная цена билета")

        normalized = [
            _validate_participant(item)
            for item in participants
        ]

        total = len(normalized) * price_per_ticket_rub
        now = _now_utc()

        async with self._lock:
            connection = self.conn

            try:
                await connection.execute("BEGIN IMMEDIATE")

                async with connection.execute(
                    "SELECT 1 FROM users WHERE tg_id = ?",
                    (tg_id,),
                ) as cursor:
                    user = await cursor.fetchone()

                if user is None:
                    raise ValueError("Покупатель не найден")

                cursor = await connection.execute(
                    "INSERT INTO orders ("
                    "tg_id, ticket_count, total_amount_rub, status, created_at"
                    ") VALUES (?, ?, ?, 'pending', ?)",
                    (
                        tg_id,
                        len(normalized),
                        total,
                        now,
                    ),
                )

                order_id = int(cursor.lastrowid)
                await cursor.close()

                for position, participant in enumerate(
                    normalized,
                    start=1,
                ):
                    cursor = await connection.execute(
                        "INSERT INTO participants ("
                        "order_id, position, last_name, first_name, patronymic"
                        ") VALUES (?, ?, ?, ?, ?)",
                        (
                            order_id,
                            position,
                            participant[0],
                            participant[1],
                            participant[2],
                        ),
                    )

                    participant_id = int(cursor.lastrowid)
                    await cursor.close()

                    await connection.execute(
                        "INSERT INTO payments ("
                        "tg_id, amount_rub, status, created_at, "
                        "payment_provider, order_id, participant_id, "
                        "receipt_status"
                        ") VALUES (?, ?, 'pending', ?, 'manual', ?, ?, 'none')",
                        (
                            tg_id,
                            price_per_ticket_rub,
                            now,
                            order_id,
                            participant_id,
                        ),
                    )

                await connection.commit()
                return order_id

            except Exception:
                await connection.rollback()
                raise

    async def get_user_orders(
        self,
        tg_id: int,
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT "
            "o.id, o.tg_id, o.ticket_count, "
            "o.total_amount_rub, o.status, o.created_at, "
            "COUNT(p.id) AS payments_total, "
            "SUM(CASE WHEN p.status = 'paid' THEN 1 ELSE 0 END) "
            "AS payments_paid "
            "FROM orders o "
            "LEFT JOIN payments p ON p.order_id = o.id "
            "WHERE o.tg_id = ? "
            "GROUP BY o.id "
            "ORDER BY o.id DESC"
        )

        async with self._lock:
            async with self.conn.execute(
                query,
                (tg_id,),
            ) as cursor:
                rows = await cursor.fetchall()

        return [dict(row) for row in rows]

    async def get_order_details(
        self,
        order_id: int,
        tg_id: int | None = None,
    ) -> dict[str, Any] | None:
        query = "SELECT * FROM orders WHERE id = ?"
        params: tuple[Any, ...] = (order_id,)

        if tg_id is not None:
            query += " AND tg_id = ?"
            params = (order_id, tg_id)

        async with self._lock:
            async with self.conn.execute(
                query,
                params,
            ) as cursor:
                order = await cursor.fetchone()

            if order is None:
                return None

            participant_query = (
                "SELECT "
                "pa.id AS participant_id, pa.position, "
                "pa.last_name, pa.first_name, pa.patronymic, "
                "pa.ticket_status, pa.ticket_code, "
                "p.id AS payment_id, p.amount_rub, "
                "p.status AS payment_status, "
                "p.receipt_status, p.receipt_submitted_at "
                "FROM participants pa "
                "LEFT JOIN payments p ON p.participant_id = pa.id "
                "WHERE pa.order_id = ? "
                "ORDER BY pa.position"
            )

            async with self.conn.execute(
                participant_query,
                (order_id,),
            ) as cursor:
                participants = await cursor.fetchall()

        return {
            "order": dict(order),
            "participants": [
                dict(row)
                for row in participants
            ],
        }

    # --------------------------------------------------------
    # ЧЕКИ
    # --------------------------------------------------------

    async def get_payment_for_user(
        self,
        payment_id: int,
        tg_id: int,
    ) -> dict[str, Any] | None:
        query = (
            "SELECT "
            "p.id AS payment_id, p.tg_id, p.amount_rub, "
            "p.status AS payment_status, p.receipt_status, "
            "p.order_id, p.participant_id, "
            "pa.position, pa.last_name, pa.first_name, pa.patronymic "
            "FROM payments p "
            "LEFT JOIN participants pa ON pa.id = p.participant_id "
                    "AND pa.order_id = p.order_id "
                    "AND pa.order_id = p.order_id "
            "WHERE p.id = ? AND p.tg_id = ?"
        )

        async with self._lock:
            async with self.conn.execute(
                query,
                (payment_id, tg_id),
            ) as cursor:
                row = await cursor.fetchone()

        return dict(row) if row is not None else None

    async def save_receipt(
        self,
        payment_id: int,
        tg_id: int,
        file_id: str,
        file_type: str,
    ) -> bool:
        """Сохраняет чек, не подтверждая оплату."""

        if file_type not in {"photo", "document"}:
            raise ValueError("Неподдерживаемый тип чека")

        if not file_id or len(file_id) > 500:
            raise ValueError("Некорректный файл чека")

        async with self._lock:
            connection = self.conn

            try:
                await connection.execute("BEGIN IMMEDIATE")

                async with connection.execute(
                    "SELECT status, receipt_status "
                    "FROM payments WHERE id = ? AND tg_id = ?",
                    (payment_id, tg_id),
                ) as cursor:
                    payment = await cursor.fetchone()

                if payment is None or payment["status"] != "pending":
                    await connection.rollback()
                    return False

                if payment["receipt_status"] == "submitted":
                    await connection.rollback()
                    return False

                await connection.execute(
                    "UPDATE payments SET "
                    "receipt_file_id = ?, "
                    "receipt_file_type = ?, "
                    "receipt_status = 'submitted', "
                    "receipt_submitted_at = ? "
                    "WHERE id = ? AND tg_id = ?",
                    (
                        file_id,
                        file_type,
                        _now_utc(),
                        payment_id,
                        tg_id,
                    ),
                )

                await connection.commit()
                return True

            except Exception:
                await connection.rollback()
                raise

    async def get_payment_review(
        self,
        payment_id: int,
    ) -> dict[str, Any] | None:
        query = (
            "SELECT "
            "p.id AS payment_id, p.tg_id, p.amount_rub, "
            "p.status AS payment_status, p.receipt_status, "
            "p.receipt_file_id, p.receipt_file_type, "
            "p.receipt_submitted_at, p.order_id, "
            "u.last_name AS buyer_last_name, "
            "u.first_name AS buyer_first_name, "
            "u.phone AS buyer_phone, u.email AS buyer_email, "
            "pa.position, pa.last_name, pa.first_name, pa.patronymic "
            "FROM payments p "
            "JOIN users u ON u.tg_id = p.tg_id "
            "LEFT JOIN participants pa ON pa.id = p.participant_id "
            "WHERE p.id = ?"
        )

        async with self._lock:
            async with self.conn.execute(
                query,
                (payment_id,),
            ) as cursor:
                row = await cursor.fetchone()

        return dict(row) if row is not None else None

    async def get_pending_receipts(
        self,
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT id AS payment_id "
            "FROM payments "
            "WHERE status = 'pending' "
            "AND receipt_status = 'submitted' "
            "ORDER BY receipt_submitted_at"
        )

        async with self._lock:
            async with self.conn.execute(query) as cursor:
                rows = await cursor.fetchall()

        result = []

        for row in rows:
            review = await self.get_payment_review(
                int(row["payment_id"])
            )

            if review is not None:
                result.append(review)

        return result

    async def get_pending_payments(
        self,
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT "
            "p.id AS payment_id, p.order_id, p.amount_rub, "
            "p.receipt_status, p.status AS payment_status, "
            "u.last_name, u.first_name "
            "FROM payments p "
            "JOIN users u ON u.tg_id = p.tg_id "
            "WHERE p.status = 'pending' "
            "AND p.order_id IS NOT NULL "
            "ORDER BY p.id"
        )

        async with self._lock:
            async with self.conn.execute(query) as cursor:
                rows = await cursor.fetchall()

        return [dict(row) for row in rows]

    async def reject_receipt(
        self,
        payment_id: int,
    ) -> int | None:
        """Отклоняет чек, но оставляет платёж ожидающим."""

        async with self._lock:
            connection = self.conn

            try:
                await connection.execute("BEGIN IMMEDIATE")

                async with connection.execute(
                    "SELECT tg_id FROM payments "
                    "WHERE id = ? AND status = 'pending' "
                    "AND receipt_status = 'submitted'",
                    (payment_id,),
                ) as cursor:
                    row = await cursor.fetchone()

                if row is None:
                    await connection.rollback()
                    return None

                await connection.execute(
                    "UPDATE payments SET receipt_status = 'rejected' "
                    "WHERE id = ?",
                    (payment_id,),
                )

                await connection.commit()
                return int(row["tg_id"])

            except Exception:
                await connection.rollback()
                raise

    # --------------------------------------------------------
    # ПОДТВЕРЖДЕНИЕ ОПЛАТЫ И ВЫДАЧА БИЛЕТА
    # --------------------------------------------------------

    async def approve_payment(
        self,
        payment_id: int,
        *,
        test_mode: bool = False,
    ) -> dict[str, Any] | None:
        """
        Подтверждает платёж и создаёт номер билета.

        В обычном режиме требуется отправленный чек.
        В тестовом режиме чек можно пропустить.
        """

        async with self._lock:
            connection = self.conn

            try:
                await connection.execute("BEGIN IMMEDIATE")

                query = (
                    "SELECT "
                    "p.id AS payment_id, p.tg_id, p.amount_rub, "
                    "p.status AS payment_status, p.receipt_status, "
                    "p.order_id, p.participant_id, "
                    "u.email, "
                    "pa.position, pa.last_name, pa.first_name, pa.patronymic "
                    "FROM payments p "
                    "JOIN users u ON u.tg_id = p.tg_id "
                    "LEFT JOIN participants pa ON pa.id = p.participant_id "
                    "WHERE p.id = ?"
                )

                async with connection.execute(
                    query,
                    (payment_id,),
                ) as cursor:
                    payment = await cursor.fetchone()

                if payment is None:
                    await connection.rollback()
                    return None

                if payment["payment_status"] == "paid":
                    await connection.rollback()
                    return None

                if payment["payment_status"] != "pending":
                    await connection.rollback()
                    return None

                if (
                    not test_mode
                    and payment["receipt_status"] != "submitted"
                ):
                    await connection.rollback()
                    return None

                # Платёж без корректно связанного участника нельзя
                # подтверждать: иначе деньги будут учтены без билета.
                if (
                    payment["participant_id"] is None
                    or payment["position"] is None
                ):
                    await connection.rollback()
                    return None

                ticket_code = (
                    "TEST-" if test_mode else "TKT-"
                ) + secrets.token_hex(5).upper()

                participant_cursor = await connection.execute(
                    "UPDATE participants SET "
                    "ticket_status = 'issued', "
                    "ticket_code = ? "
                    "WHERE id = ? "
                    "AND order_id = ? "
                    "AND ticket_status = 'not_issued' "
                    "AND ticket_code IS NULL",
                    (
                        ticket_code,
                        payment["participant_id"],
                        payment["order_id"],
                    ),
                )

                if participant_cursor.rowcount != 1:
                    await participant_cursor.close()
                    await connection.rollback()
                    return None

                await participant_cursor.close()

                payment_cursor = await connection.execute(
                    "UPDATE payments SET "
                    "status = 'paid', "
                    "paid_at = ?, "
                    "receipt_status = 'approved', "
                    "payment_provider = ? "
                    "WHERE id = ? AND status = 'pending'",
                    (
                        _now_utc(),
                        "test" if test_mode else "manual",
                        payment_id,
                    ),
                )

                if payment_cursor.rowcount != 1:
                    await payment_cursor.close()
                    await connection.rollback()
                    return None

                await payment_cursor.close()

                order_id = payment["order_id"]

                if order_id is not None:
                    async with connection.execute(
                        "SELECT COUNT(*) AS total, "
                        "SUM(CASE WHEN status = 'paid' THEN 1 ELSE 0 END) "
                        "AS paid "
                        "FROM payments WHERE order_id = ?",
                        (order_id,),
                    ) as cursor:
                        counts = await cursor.fetchone()

                    total = int(counts["total"] or 0)
                    paid = int(counts["paid"] or 0)

                    if total and paid == total:
                        order_status = "paid"
                    elif paid:
                        order_status = "partially_paid"
                    else:
                        order_status = "pending"

                    await connection.execute(
                        "UPDATE orders SET status = ? WHERE id = ?",
                        (
                            order_status,
                            order_id,
                        ),
                    )

                await connection.commit()

                result = dict(payment)
                result["ticket_code"] = ticket_code
                result["test_mode"] = test_mode

                return result

            except Exception:
                await connection.rollback()
                raise

    async def get_user_tickets(
        self,
        tg_id: int,
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT "
            "o.id AS order_id, "
            "pa.position, pa.last_name, pa.first_name, "
            "pa.patronymic, pa.ticket_code, "
            "p.amount_rub, p.paid_at "
            "FROM participants pa "
            "JOIN orders o ON o.id = pa.order_id "
            "JOIN payments p ON p.participant_id = pa.id "
            "WHERE o.tg_id = ? "
            "AND pa.ticket_status = 'issued' "
            "AND p.status = 'paid' "
            "ORDER BY o.id DESC, pa.position"
        )

        async with self._lock:
            async with self.conn.execute(
                query,
                (tg_id,),
            ) as cursor:
                rows = await cursor.fetchall()

        return [dict(row) for row in rows]

    # --------------------------------------------------------
    # НАСТРОЙКИ
    # --------------------------------------------------------

    async def get_setting(
        self,
        key: str,
    ) -> str:
        async with self._lock:
            async with self.conn.execute(
                "SELECT value FROM settings WHERE key = ?",
                (key,),
            ) as cursor:
                row = await cursor.fetchone()

        return str(row["value"]) if row else ""

    async def set_setting(
        self,
        key: str,
        value: str,
    ) -> None:
        if key not in SETTING_KEYS:
            raise ValueError("Неизвестный ключ настройки")

        if not isinstance(value, str):
            raise TypeError("Значение должно быть строкой")

        if len(value) > SETTING_MAX_LENGTHS[key]:
            raise ValueError("Значение слишком длинное")

        if "\x00" in value:
            raise ValueError("Недопустимый символ")

        if key == "qr_filename":
            value = _validate_qr_filename(value)

        async with self._lock:
            connection = self.conn

            try:
                await _execute(
                    connection,
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
                await connection.commit()

            except Exception:
                await connection.rollback()
                raise

    # --------------------------------------------------------
    # СТАТИСТИКА И ЭКСПОРТ
    # --------------------------------------------------------

    async def export_rows(self) -> list[tuple[Any, ...]]:
        """Сохраняет совместимость со старым CSV/XLSX-экспортом."""

        query = (
            "SELECT "
            "p.id, u.tg_id, u.last_name, u.first_name, "
            "u.email, u.source, p.amount_rub, p.status, "
            "p.created_at, u.consent_version, u.consent_at "
            "FROM payments p "
            "JOIN users u ON u.tg_id = p.tg_id "
            "ORDER BY p.id"
        )

        async with self._lock:
            async with self.conn.execute(query) as cursor:
                rows = await cursor.fetchall()

        return [tuple(row) for row in rows]

    async def get_admin_stats(self) -> dict[str, int]:
        query = (
            "SELECT "
            "(SELECT COUNT(*) FROM users) AS users_total, "
            "COUNT(*) AS payments_total, "
            "COALESCE(SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END), 0) "
            "AS pending_count, "
            "COALESCE(SUM(CASE WHEN status = 'paid' THEN 1 ELSE 0 END), 0) "
            "AS paid_count, "
            "COALESCE(SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END), 0) "
            "AS rejected_count, "
            "COALESCE(SUM(CASE WHEN status = 'pending' THEN amount_rub ELSE 0 END), 0) "
            "AS pending_amount, "
            "COALESCE(SUM(CASE WHEN status = 'paid' THEN amount_rub ELSE 0 END), 0) "
            "AS paid_amount "
            "FROM payments"
        )

        async with self._lock:
            async with self.conn.execute(query) as cursor:
                row = await cursor.fetchone()

        keys = (
            "users_total",
            "payments_total",
            "pending_count",
            "paid_count",
            "rejected_count",
            "pending_amount",
            "paid_amount",
        )

        return {
            key: int(row[key] or 0)
            for key in keys
        }

    async def get_admin_users_page(
        self,
        page: int,
        page_size: int = 5,
    ) -> tuple[int, list[dict[str, Any]]]:
        if (
            isinstance(page, bool)
            or not isinstance(page, int)
            or page < 0
        ):
            raise ValueError("Некорректная страница")

        if not 1 <= page_size <= 50:
            raise ValueError("Некорректный размер страницы")

        offset = page * page_size

        async with self._lock:
            async with self.conn.execute(
                "SELECT COUNT(*) AS total FROM users"
            ) as cursor:
                count_row = await cursor.fetchone()

            query = (
                "SELECT "
                "u.tg_id, u.last_name, u.first_name, "
                "p.id AS payment_id, p.amount_rub AS payment_amount, "
                "p.status AS payment_status "
                "FROM users u "
                "LEFT JOIN payments p ON p.id = ("
                "SELECT p2.id FROM payments p2 "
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

        return (
            int(count_row["total"] or 0),
            [dict(row) for row in rows],
        )

    async def get_admin_user_details(
        self,
        tg_id: int,
    ) -> dict[str, Any] | None:
        query = (
            "SELECT "
            "u.tg_id, u.last_name, u.first_name, u.patronymic, "
            "u.phone, u.email, u.source, "
            "u.consent_version, u.consent_at, "
            "p.id AS payment_id, p.amount_rub AS payment_amount, "
            "p.status AS payment_status, p.created_at AS payment_created_at, "
            "(SELECT COUNT(*) FROM payments WHERE tg_id = u.tg_id) "
            "AS payments_total, "
            "(SELECT COALESCE(SUM(amount_rub), 0) "
            "FROM payments WHERE tg_id = u.tg_id AND status = 'paid') "
            "AS paid_amount "
            "FROM users u "
            "LEFT JOIN payments p ON p.id = ("
            "SELECT p2.id FROM payments p2 "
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

        return dict(row) if row else None