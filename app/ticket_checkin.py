"""Проверка электронных билетов и регистрация прохода."""

from __future__ import annotations

import html
import io
import logging
import os
import re

from datetime import datetime, timezone

import aiosqlite

from aiogram import Bot, F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from app.config import Settings
from app.database import Database
from app.staff_access import has_checkin_access


logger = logging.getLogger(__name__)

TICKET_CODE_RE = re.compile(
    r"^TKT-[A-F0-9]{10}$",
)

MAX_QR_IMAGE_SIZE = 5 * 1024 * 1024


class CheckinStates(StatesGroup):
    """Состояния проверки билетов."""

    waiting_qr_photo = State()
    waiting_manual_code = State()


class TicketCheckinAdminFilter(BaseFilter):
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


def checkin_keyboard(
    scanner_url: str = "",
) -> InlineKeyboardMarkup:
    """Клавиатура выбора способа проверки билета."""

    rows = []

    if scanner_url.startswith("https://"):
        rows.append([
            InlineKeyboardButton(
                text="📷 Сканировать камерой",
                web_app=WebAppInfo(url=scanner_url),
            )
        ])

    rows.extend([
        [
            InlineKeyboardButton(
                text="🖼 Проверить QR по фото",
                callback_data="checkin:photo",
            )
        ],
        [
            InlineKeyboardButton(
                text="⌨️ Ввести код вручную",
                callback_data="checkin:manual",
            )
        ],
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _ensure_checkin_columns(
    db: Database,
) -> None:
    """Добавляет поля фиксации прохода в существующую БД."""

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


def _decode_qr_image(raw: bytes) -> str | None:
    """Распознаёт QR-код на изображении."""

    if not raw or len(raw) > MAX_QR_IMAGE_SIZE:
        return None

    try:
        import cv2
        import numpy as np

        image_array = np.frombuffer(
            raw,
            dtype=np.uint8,
        )

        image = cv2.imdecode(
            image_array,
            cv2.IMREAD_COLOR,
        )

        if image is None:
            return None

        detector = cv2.QRCodeDetector()

        decoded_text, points, _ = detector.detectAndDecode(
            image
        )

        decoded_text = (decoded_text or "").strip()

        return decoded_text or None

    except Exception as error:
        logger.error(
            "Ошибка распознавания QR: %s",
            type(error).__name__,
        )
        return None


async def _download_image(
    message: Message,
    bot: Bot,
) -> bytes | None:
    """Загружает фотографию или изображение-документ."""

    file_id = None
    file_size = None

    if message.photo:
        photo = message.photo[-1]
        file_id = photo.file_id
        file_size = photo.file_size

    elif message.document:
        document = message.document

        if document.mime_type not in {
            "image/jpeg",
            "image/png",
            "image/webp",
        }:
            return None

        file_id = document.file_id
        file_size = document.file_size

    if not file_id:
        return None

    if file_size and file_size > MAX_QR_IMAGE_SIZE:
        return None

    buffer = io.BytesIO()

    await bot.download(
        file_id,
        destination=buffer,
    )

    raw = buffer.getvalue()

    if not raw or len(raw) > MAX_QR_IMAGE_SIZE:
        return None

    return raw


async def _process_ticket_code(
    message: Message,
    db: Database,
    admin_id: int,
    raw_code: str,
) -> None:
    """Проверяет код и выводит результат."""

    raw_code = raw_code.strip().upper()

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
            admin_id,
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
        f"Администратор ID: {admin_id}\n\n"
        "Повторно использовать этот билет нельзя.",
        parse_mode=ParseMode.HTML,
    )


def create_ticket_checkin_router() -> Router:
    """Создаёт административный маршрутизатор контроля входа."""

    router = Router(name="ticket_checkin")

    router.message.filter(
        TicketCheckinAdminFilter(),
    )

    # --------------------------------------------------------
    # ВЫБОР СПОСОБА ПРОВЕРКИ
    # --------------------------------------------------------

    @router.message(Command("checkin"))
    async def checkin_start(
        message: Message,
        state: FSMContext,
    ) -> None:
        await state.clear()

        scanner_url = os.getenv(
            "SCANNER_PUBLIC_URL",
            "",
        ).strip()

        if scanner_url.startswith("https://"):
            camera_description = (
                "📷 <b>Камерой</b> — откройте сканер и "
                "наведите камеру телефона на QR-код.\n\n"
            )
        else:
            camera_description = (
                "📷 <b>Камера</b> — пока не настроена. "
                "Добавьте HTTPS-ссылку в SCANNER_PUBLIC_URL файла .env.\n\n"
            )

        await message.answer(
            "🎟 <b>Проверка билетов</b>\n\n"
            "Выберите удобный способ:\n\n"
            f"{camera_description}"
            "🖼 <b>По фото</b> — отправьте фотографию QR-кода.\n\n"
            "⌨️ <b>Вручную</b> — введите код билета.",
            parse_mode=ParseMode.HTML,
            reply_markup=checkin_keyboard(scanner_url),
        )

    @router.callback_query(
        F.data == "checkin:photo",
        TicketCheckinCallbackFilter(),
    )
    async def select_photo(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        await state.set_state(
            CheckinStates.waiting_qr_photo
        )

        await callback.answer()

        if isinstance(callback.message, Message):
            await callback.message.answer(
                "📷 <b>Отправьте фотографию QR-кода билета.</b>\n\n"
                "Старайтесь, чтобы код был полностью виден "
                "и изображение было чётким.\n\n"
                "Если распознать QR не получится, "
                "можно выбрать ручной ввод командой /checkin.",
                parse_mode=ParseMode.HTML,
            )

    @router.callback_query(
        F.data == "checkin:manual",
        TicketCheckinCallbackFilter(),
    )
    async def select_manual(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        await state.set_state(
            CheckinStates.waiting_manual_code
        )

        await callback.answer()

        if isinstance(callback.message, Message):
            await callback.message.answer(
                "⌨️ <b>Введите код билета.</b>\n\n"
                "Например:\n"
                "<code>TKT-XXXXXXXXXX</code>",
                parse_mode=ParseMode.HTML,
            )

    # --------------------------------------------------------
    # РАСПОЗНАВАНИЕ QR ПО ФОТО
    # --------------------------------------------------------

    @router.message(
        CheckinStates.waiting_qr_photo,
        F.photo | F.document,
    )
    async def scan_qr_photo(
        message: Message,
        bot: Bot,
        db: Database,
        state: FSMContext,
    ) -> None:
        try:
            raw = await _download_image(
                message,
                bot,
            )

        except Exception as error:
            logger.error(
                "Не удалось загрузить QR-фото: %s",
                type(error).__name__,
            )
            raw = None

        if raw is None:
            await message.answer(
                "Не удалось загрузить изображение.\n\n"
                "Попробуйте отправить фотографию ещё раз "
                "или выберите ручной ввод через /checkin."
            )
            return

        code = _decode_qr_image(raw)

        if not code:
            await message.answer(
                "⚠️ <b>Не удалось распознать QR-код.</b>\n\n"
                "Попробуйте сделать фотографию чётче "
                "и отправить её ещё раз.\n\n"
                "Или выберите ручной ввод через /checkin.",
                parse_mode=ParseMode.HTML,
            )
            return

        await state.clear()

        await message.answer(
            "QR-код распознан:\n"
            f"<code>{html.escape(code)}</code>\n\n"
            "Проверяю билет...",
            parse_mode=ParseMode.HTML,
        )

        await _process_ticket_code(
            message,
            db,
            message.from_user.id,
            code,
        )

    # --------------------------------------------------------
    # РУЧНОЙ ВВОД КОДА
    # --------------------------------------------------------

    @router.message(
        CheckinStates.waiting_manual_code,
        F.text,
        ~F.text.startswith("/"),
    )
    async def manual_code_input(
        message: Message,
        db: Database,
        state: FSMContext,
    ) -> None:
        await state.clear()

        if message.from_user is None:
            return

        await _process_ticket_code(
            message,
            db,
            message.from_user.id,
            message.text or "",
        )

    # --------------------------------------------------------
    # СТАРАЯ КОМАНДА ОСТАЁТСЯ ДОСТУПНОЙ
    # --------------------------------------------------------

    @router.message(Command("checkticket"))
    async def check_ticket(
        message: Message,
        command: CommandObject,
        db: Database,
        state: FSMContext,
    ) -> None:
        await state.clear()

        raw_code = (command.args or "").strip()

        if not raw_code:
            await message.answer(
                "🎟 <b>Проверка билета</b>\n\n"
                "Введите код после команды:\n\n"
                "<code>/checkticket TKT-XXXXXXXXXX</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        if message.from_user is None:
            return

        await _process_ticket_code(
            message,
            db,
            message.from_user.id,
            raw_code,
        )

    return router