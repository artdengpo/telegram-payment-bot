"""Проверка электронных билетов и регистрация прохода."""

from __future__ import annotations

import html
import logging
import re

from datetime import datetime, timezone

from aiogram import Router
from aiogram.enums import ChatType, ParseMode
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import Message

from app.config import Settings
from app.database import Database


logger = logging.getLogger(__name__)

TICKET_CODE_RE = re.compile(
    r"^TKT-[A-F0-9]{10}$",
)


class TicketCheckinAdminFilter(BaseFilter):
    """Разрешает проверку билетов только администраторам."""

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


async def _ensure_checkin_columns(
    db: Database,
) -> None:
    """Безопасно добавляет поля фиксации прохода в существующую БД."""

    async with db._lock:
        async with db.conn.execute(
            "PRAGMA table_info(participants)"
        ) as cursor:
            columns = {
                row["name"]
                for row in await cursor.fetchall()
            }

        migrations = {
            "ticket_used_at": "TEXT",
            "ticket_used_by": "INTEGER",
        }

        for column, definition in migrations.items():
            if column not in columns:
                await db.conn.execute(
                    f"ALTER TABLE participants "
                    f"ADD COLUMN {column} {definition}"
                )

        await db.conn.commit()


async def _redeem_ticket(
    db: Database,
    ticket_code: str,
    admin_id: int,
) -> tuple[str, dict | None]:
    """Проверяет билет и атомарно регистрирует первый проход."""

    await _ensure_checkin_columns(db)

    now = datetime.now(
        timezone.utc
    ).isoformat(timespec="seconds")

    async with db._lock:
        connection = db.conn

        try:
            await connection.execute(
                "BEGIN IMMEDIATE"
            )

            query = (
                "SELECT "
                "pa.id AS participant_id, "
                "pa.ticket_code, "
                "pa.ticket_status, "
                "pa.ticket_used_at, "
                "pa.ticket_used_by, "
                "pa.position, "
                "pa.last_name, "
                "pa.first_name, "
                "pa.patronymic, "
                "o.id AS order_id, "
                "o.ticket_count, "
                "p.status AS payment_status "
                "FROM participants pa "
                "JOIN orders o ON o.id = pa.order_id "
                "LEFT JOIN payments p "
                "ON p.participant_id = pa.id "
                "WHERE pa.ticket_code = ? "
                "ORDER BY p.id DESC "
                "LIMIT 1"
            )

            async with connection.execute(
                query,
                (ticket_code,),
            ) as cursor:
                row = await cursor.fetchone()

            if row is None:
                await connection.rollback()
                return "not_found", None

            ticket = dict(row)

            if ticket["ticket_used_at"]:
                await connection.rollback()
                return "already_used", ticket

            if ticket["payment_status"] != "paid":
                await connection.rollback()
                return "not_paid", ticket

            if ticket["ticket_status"] != "issued":
                await connection.rollback()
                return "not_issued", ticket

            cursor = await connection.execute(
                "UPDATE participants "
                "SET ticket_used_at = ?, ticket_used_by = ? "
                "WHERE id = ? "
                "AND ticket_status = 'issued' "
                "AND ticket_used_at IS NULL",
                (
                    now,
                    admin_id,
                    ticket["participant_id"],
                ),
            )

            updated = cursor.rowcount
            await cursor.close()

            if updated != 1:
                await connection.rollback()
                return "already_used", ticket

            await connection.commit()

            ticket["ticket_used_at"] = now
            ticket["ticket_used_by"] = admin_id

            return "valid", ticket

        except Exception:
            await connection.rollback()
            raise


def _participant_name(ticket: dict) -> str:
    """Формирует ФИО участника."""

    return " ".join(
        str(value)
        for value in (
            ticket.get("last_name"),
            ticket.get("first_name"),
            ticket.get("patronymic"),
        )
        if value
    )


def create_ticket_checkin_router() -> Router:
    """Создаёт административный маршрутизатор контроля входа."""

    router = Router(name="ticket_checkin")

    router.message.filter(
        TicketCheckinAdminFilter(),
    )

    @router.message(Command("checkticket"))
    async def check_ticket(
        message: Message,
        command: CommandObject,
        db: Database,
    ) -> None:
        """Проверяет QR-код и регистрирует проход."""

        raw_code = (command.args or "").strip().upper()

        if not raw_code:
            await message.answer(
                "🎟 <b>Проверка билета</b>\n\n"
                "Отправьте команду вместе с кодом из QR:\n\n"
                "<code>/checkticket TKT-XXXXXXXXXX</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        # Тестовые билеты никогда не принимаются на вход.
        if raw_code.startswith("TEST-"):
            await message.answer(
                "⛔ <b>ТЕСТОВЫЙ БИЛЕТ</b>\n\n"
                "Этот билет создан для проверки бота.\n"
                "Он не является действительным и не даёт права прохода.",
                parse_mode=ParseMode.HTML,
            )
            return

        if not TICKET_CODE_RE.fullmatch(raw_code):
            await message.answer(
                "⛔ Некорректный код билета.\n\n"
                "Ожидается код формата:\n"
                "<code>TKT-XXXXXXXXXX</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        try:
            status, ticket = await _redeem_ticket(
                db,
                raw_code,
                message.from_user.id,
            )

        except Exception as error:
            logger.error(
                "Ошибка проверки билета: %s",
                type(error).__name__,
            )

            await message.answer(
                "Не удалось проверить билет. "
                "Попробуйте ещё раз или обратитесь к администратору."
            )
            return

        if status == "not_found":
            await message.answer(
                "⛔ <b>БИЛЕТ НЕ НАЙДЕН</b>\n\n"
                "Такого номера нет в базе выданных билетов.\n"
                "Не пропускайте посетителя по этому QR-коду.",
                parse_mode=ParseMode.HTML,
            )
            return

        assert ticket is not None

        name = html.escape(
            _participant_name(ticket) or "Не указано"
        )

        code = html.escape(
            str(ticket["ticket_code"])
        )

        if status == "already_used":
            await message.answer(
                "⛔ <b>БИЛЕТ УЖЕ ИСПОЛЬЗОВАН</b>\n\n"
                f"Участник: {name}\n"
                f"Заказ: №{ticket['order_id']}\n"
                f"Билет: №{ticket['position']} "
                f"из {ticket['ticket_count']}\n"
                f"Код: <code>{code}</code>\n\n"
                f"Первый проход: {ticket['ticket_used_at']}\n"
                f"Проверил администратор ID: "
                f"{ticket['ticket_used_by']}\n\n"
                "Повторный проход по этому билету запрещён.",
                parse_mode=ParseMode.HTML,
            )
            return

        if status == "not_paid":
            await message.answer(
                "⛔ <b>ОПЛАТА НЕ ПОДТВЕРЖДЕНА</b>\n\n"
                f"Участник: {name}\n"
                f"Код: <code>{code}</code>\n\n"
                "Не пропускайте посетителя.",
                parse_mode=ParseMode.HTML,
            )
            return

        if status == "not_issued":
            await message.answer(
                "⛔ <b>БИЛЕТ НЕ АКТИВЕН</b>\n\n"
                "Билет не имеет статуса выданного. "
                "Обратитесь к администратору.",
                parse_mode=ParseMode.HTML,
            )
            return

        await message.answer(
            "✅ <b>БИЛЕТ ДЕЙСТВИТЕЛЕН</b>\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "✅ Первый проход зарегистрирован.\n\n"
            f"Участник: {name}\n"
            f"Заказ: №{ticket['order_id']}\n"
            f"Билет: №{ticket['position']} "
            f"из {ticket['ticket_count']}\n"
            f"Код: <code>{code}</code>\n\n"
            f"Время проверки: {ticket['ticket_used_at']}\n"
            f"Администратор ID: {message.from_user.id}\n\n"
            "Повторно использовать этот билет нельзя.",
            parse_mode=ParseMode.HTML,
        )

    return router