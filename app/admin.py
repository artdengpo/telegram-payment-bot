"""Административная панель Telegram-бота."""

import asyncio
import io
import logging
import os
import tempfile

from pathlib import Path
from urllib.parse import urlsplit

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from PIL import Image, UnidentifiedImageError

from app.config import Settings
from app.database import Database
from app.keyboards import LINK_TITLES
from app.payments import is_valid_payment_url
from app.reports import build_csv, build_xlsx
from app.states import AdminUpload


logger = logging.getLogger(__name__)


MAX_QR_BYTES = 2 * 1024 * 1024
MAX_QR_SIDE = 4096
MAX_QR_PIXELS = 16_000_000

MAX_URL_LENGTH = 2048
MAX_CONTACT_LENGTH = 200
MAX_DETAILS_LENGTH = 1500


LINK_ALIASES = {
    "sbp": "link_sbp",
    "tbank": "link_tbank",
    "alfa": "link_alfa",
    "vtb": "link_vtb",
}


class IsAdmin(BaseFilter):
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


def _validate_link_for_admin(url: str) -> bool:
    """Дополнительная проверка URL перед сохранением."""

    if not url or len(url) > MAX_URL_LENGTH:
        return False

    return is_valid_payment_url(url)


def _save_qr_image(
    raw: bytes,
    target: Path,
) -> None:
    """
    Проверяет изображение и атомарно сохраняет QR-код.

    Допускаются только JPEG и PNG.
    Проверяются реальные параметры изображения,
    а не только расширение файла.
    """

    if not raw:
        raise ValueError("Пустой файл")

    if len(raw) > MAX_QR_BYTES:
        raise ValueError("Превышен размер файла")

    with Image.open(
        io.BytesIO(raw),
        formats=("JPEG", "PNG"),
    ) as image:
        if image.format not in {"JPEG", "PNG"}:
            raise ValueError("Недопустимый формат изображения")

        width, height = image.size

        if width <= 0 or height <= 0:
            raise ValueError("Некорректные размеры изображения")

        if width > MAX_QR_SIDE or height > MAX_QR_SIDE:
            raise ValueError("Превышено разрешение изображения")

        if width * height > MAX_QR_PIXELS:
            raise ValueError("Превышено количество пикселей")

        image.verify()

    with Image.open(
        io.BytesIO(raw),
        formats=("JPEG", "PNG"),
    ) as image:
        image.load()

        rgba = image.convert("RGBA")

    target.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    extension = target.suffix.lower()

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".qr-",
        suffix=extension,
        dir=target.parent,
    )

    try:
        with os.fdopen(
            descriptor,
            "wb",
        ) as file:
            if extension == ".png":
                rgba.save(
                    file,
                    format="PNG",
                    optimize=True,
                )
            else:
                background = Image.new(
                    "RGB",
                    rgba.size,
                    "white",
                )

                background.paste(
                    rgba,
                    mask=rgba.getchannel("A"),
                )

                background.save(
                    file,
                    format="JPEG",
                    quality=95,
                    optimize=True,
                )

            file.flush()
            os.fsync(file.fileno())

        if os.name == "posix":
            os.chmod(
                temporary_name,
                0o600,
            )

        os.replace(
            temporary_name,
            target,
        )

    finally:
        Path(temporary_name).unlink(
            missing_ok=True,
        )


def _get_qr_media(message: Message):
    """Получает загруженное изображение из сообщения."""

    if message.photo:
        media = message.photo[-1]

        if not media.file_size:
            raise ValueError("Не удалось определить размер файла")

        return media

    if message.document:
        document = message.document

        filename = document.file_name or ""

        extension = Path(filename).suffix.lower()

        if extension not in {".jpg", ".jpeg", ".png"}:
            raise ValueError("Разрешены только JPG и PNG")

        if not document.file_size:
            raise ValueError("Не удалось определить размер файла")

        return document

    raise ValueError("Изображение отсутствует")


async def process_qr(
    message: Message,
    bot: Bot,
    state: FSMContext,
    settings: Settings,
    db: Database,
) -> None:
    """Загружает, проверяет и сохраняет QR-код."""

    try:
        media = _get_qr_media(message)

        if media.file_size > MAX_QR_BYTES:
            await message.answer(
                "Размер изображения превышает 2 МБ."
            )
            return

        buffer = io.BytesIO()

        await bot.download(
            media.file_id,
            destination=buffer,
        )

        raw = buffer.getvalue()

        if len(raw) > MAX_QR_BYTES:
            await message.answer(
                "Размер загруженного файла превышает 2 МБ."
            )
            return

        await asyncio.to_thread(
            _save_qr_image,
            raw,
            settings.qr_path,
        )

        await db.set_setting(
            "qr_filename",
            settings.qr_filename,
        )

        await state.clear()

        await message.answer(
            "QR-код успешно обновлён.\n\n"
            "Рекомендуется отсканировать его тестовым "
            "платежом перед использованием."
        )

    except (
        ValueError,
        OSError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
    ):
        await message.answer(
            "Не удалось обработать QR-код.\n"
            "Проверьте, что это корректное изображение JPG или PNG "
            "размером не более 2 МБ."
        )

    except Exception as error:
        logger.error(
            "Ошибка обработки QR: %s",
            type(error).__name__,
        )

        await message.answer(
            "Произошла ошибка при загрузке QR-кода."
        )


async def is_closed_chat(
    bot: Bot,
    settings: Settings,
) -> bool:
    """
    Проверяет получателя выгрузки.

    Разрешается:
    - личный чат с администратором из ADMIN_IDS;
    - закрытая группа или супергруппа без публичного username.

    Состав участников группы Telegram API здесь не проверяется.
    """

    chat = await bot.get_chat(
        settings.admin_chat_id,
    )

    if chat.type == ChatType.PRIVATE:
        return chat.id in settings.admin_ids

    if chat.type not in {
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    }:
        return False

    if getattr(chat, "username", None):
        return False

    if getattr(chat, "active_usernames", None):
        return False

    member = await bot.get_chat_member(
        chat_id=settings.admin_chat_id,
        user_id=bot.id,
    )

    if member.status in {"left", "kicked"}:
        return False

    if member.status == "restricted":
        if not getattr(member, "can_send_messages", False):
            return False

    return True

ADMIN_USERS_PAGE_SIZE = 5

PAYMENT_STATUS_LABELS = {
    "pending": "Ожидает проверки",
    "paid": "Оплачено",
    "rejected": "Отклонено",
}

PAYMENT_STATUS_SHORT = {
    "pending": "⏳ Ожидает",
    "paid": "✅ Оплачено",
    "rejected": "❌ Отклонено",
}


def format_rub(value: int) -> str:
    """Форматирует сумму в рублях."""

    return f"{int(value or 0):,}".replace(",", " ") + " ₽"


def admin_users_keyboard(
    rows: list[dict],
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    """Создаёт клавиатуру списка пользователей."""

    keyboard = []

    for row in rows:
        name = (
            f"{row['last_name']} {row['first_name']}"
        ).strip()

        if len(name) > 42:
            name = name[:41] + "…"

        status = PAYMENT_STATUS_SHORT.get(
            row["payment_status"],
            "Нет платежа",
        )

        keyboard.append([
            InlineKeyboardButton(
                text=f"{name} · {status}",
                callback_data=(
                    f"admin:user:{row['tg_id']}:{page}"
                ),
            )
        ])

    navigation = []

    if page > 0:
        navigation.append(
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data=f"admin:users:{page - 1}",
            )
        )

    if page + 1 < total_pages:
        navigation.append(
            InlineKeyboardButton(
                text="Вперёд ➡️",
                callback_data=f"admin:users:{page + 1}",
            )
        )

    if navigation:
        keyboard.append(navigation)

    keyboard.append([
        InlineKeyboardButton(
            text="↻ Обновить список",
            callback_data=f"admin:users:{page}",
        )
    ])

    return InlineKeyboardMarkup(
        inline_keyboard=keyboard,
    )


def admin_user_back_keyboard(
    page: int,
) -> InlineKeyboardMarkup:
    """Кнопка возврата к списку пользователей."""

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⬅️ Вернуться к заявкам",
                    callback_data=f"admin:users:{page}",
                )
            ]
        ]
    )


async def show_admin_users(
    message: Message,
    db: Database,
    page: int = 0,
    edit: bool = False,
) -> None:
    """Показывает страницу заявок."""

    total, rows = await db.get_admin_users_page(
        page,
        ADMIN_USERS_PAGE_SIZE,
    )

    total_pages = max(
        1,
        (total + ADMIN_USERS_PAGE_SIZE - 1)
        // ADMIN_USERS_PAGE_SIZE,
    )

    if page >= total_pages:
        page = total_pages - 1

        total, rows = await db.get_admin_users_page(
            page,
            ADMIN_USERS_PAGE_SIZE,
        )

    if rows:
        message_text = (
            "📋 СПИСОК ЗАЯВОК\n\n"
            f"Всего пользователей: {total}\n"
            f"Страница: {page + 1}/{total_pages}\n\n"
            "Выберите пользователя:"
        )
    else:
        message_text = (
            "📋 СПИСОК ЗАЯВОК\n\n"
            "Пока нет зарегистрированных пользователей."
        )

    keyboard = admin_users_keyboard(
        rows,
        page,
        total_pages,
    )

    if edit:
        try:
            await message.edit_text(
                message_text,
                reply_markup=keyboard,
            )
        except TelegramBadRequest:
            await message.answer(
                message_text,
                reply_markup=keyboard,
            )
    else:
        await message.answer(
            message_text,
            reply_markup=keyboard,
        )

def create_admin_router() -> Router:
    """Создаёт маршрутизатор административной панели."""

    router = Router(name="admin")

    export_lock = asyncio.Lock()

    # Все административные сообщения проходят проверку ID.
    router.message.filter(
        IsAdmin(),
    )

    # Будущие callback-обработчики админки также защищены ID.
    router.callback_query.filter(
        IsAdminCallback(),
    )

    @router.message(Command("admin"))
    async def admin_menu(
        message: Message,
        state: FSMContext,
    ) -> None:
        """Главное меню администратора."""

        await state.clear()

        await message.answer(
            "АДМИНИСТРАТИВНАЯ ПАНЕЛЬ\n\n"
            "/setqr — загрузить или заменить QR-код\n"
            "/setlink <sbp|tbank|alfa|vtb> <https://...> — "
            "установить банковскую ссылку\n"
            "/setcontact <контакт> — изменить контакт поддержки\n"
            "/setdetails <текст> — изменить реквизиты\n"
            "/users — просмотреть заявки пользователей\n"
            "/stats — посмотреть статистику бота\n"
            "/export — отправить CSV и XLSX в админ-чат\n"
            "/cancel — отменить текущее действие\n\n"
            "Для удаления банковской ссылки укажите вместо URL символ -."
        )

    @router.message(Command("stats"))
    async def admin_stats(
        message: Message,
        state: FSMContext,
        db: Database,
    ) -> None:
        """Показывает статистику бота."""

        await state.clear()

        stats = await db.get_admin_stats()

        pending_amount = (
            f"{stats['pending_amount']:,}".replace(",", " ")
        )

        paid_amount = (
            f"{stats['paid_amount']:,}".replace(",", " ")
        )

        await message.answer(
            "📊 СТАТИСТИКА БОТА\n\n"
            f"Всего анкет: {stats['users_total']}\n"
            f"Всего платежей: {stats['payments_total']}\n\n"
            "Ожидают проверки:\n"
            f"{stats['pending_count']} "
            f"на сумму {pending_amount} ₽\n\n"
            "Оплачено:\n"
            f"{stats['paid_count']} "
            f"на сумму {paid_amount} ₽\n\n"
            f"Отклонено: {stats['rejected_count']}"
        )

    @router.message(Command("users"))
    async def admin_users(
        message: Message,
        state: FSMContext,
        db: Database,
    ) -> None:
        """Открывает список заявок."""

        await state.clear()

        await show_admin_users(
            message,
            db,
        )

    @router.callback_query(
        F.data.startswith("admin:users:")
    )
    async def admin_users_page(
        callback: CallbackQuery,
        db: Database,
    ) -> None:
        """Переключает страницы списка заявок."""

        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        try:
            page = int(
                (callback.data or "").split(":")[2]
            )

            if page < 0:
                raise ValueError

        except (ValueError, IndexError):
            await callback.answer(
                "Некорректная страница.",
                show_alert=True,
            )
            return

        await callback.answer()

        await show_admin_users(
            callback.message,
            db,
            page,
            edit=True,
        )

    @router.callback_query(
        F.data.startswith("admin:user:")
    )
    async def admin_user_detail(
        callback: CallbackQuery,
        db: Database,
    ) -> None:
        """Показывает подробную информацию о заявке."""

        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        try:
            parts = (callback.data or "").split(":")
            tg_id = int(parts[2])
            page = int(parts[3])

            if tg_id <= 0 or page < 0:
                raise ValueError

        except (ValueError, IndexError):
            await callback.answer(
                "Некорректные данные.",
                show_alert=True,
            )
            return

        user = await db.get_admin_user_details(
            tg_id,
        )

        if user is None:
            await callback.answer(
                "Заявка не найдена.",
                show_alert=True,
            )
            return

        await callback.answer()

        if user["payment_id"] is None:
            payment_text = "Последний платёж: отсутствует"
        else:
            status = PAYMENT_STATUS_LABELS.get(
                user["payment_status"],
                "Неизвестный статус",
            )

            payment_text = (
                f"Номер платежа: {user['payment_id']}\n"
                f"Сумма: {format_rub(user['payment_amount'])}\n"
                f"Статус: {status}\n"
                f"Создан: {user['payment_created_at']} (UTC)"
            )

        text = (
            "👤 ИНФОРМАЦИЯ О ЗАЯВКЕ\n\n"
            f"Фамилия: {user['last_name']}\n"
            f"Имя: {user['first_name']}\n"
            f"E-mail: {user['email']}\n"
            f"Telegram ID: {user['tg_id']}\n"
            f"Источник: {user['source']}\n\n"
            "СОГЛАСИЕ НА ОБРАБОТКУ ДАННЫХ\n"
            f"Версия: {user['consent_version']}\n"
            f"Дата: {user['consent_at']} (UTC)\n\n"
            "ПЛАТЕЖИ\n"
            f"Всего платежей: {user['payments_total']}\n"
            "Сумма платежей со статусом «оплачено»: "
            f"{format_rub(user['paid_amount'])}\n\n"
            f"{payment_text}"
        )

        try:
            await callback.message.edit_text(
                text,
                reply_markup=admin_user_back_keyboard(page),
            )
        except TelegramBadRequest:
            await callback.message.answer(
                text,
                reply_markup=admin_user_back_keyboard(page),
            )
    @router.message(Command("cancel"))
    async def admin_cancel(
        message: Message,
        state: FSMContext,
    ) -> None:
        """Отмена административного действия."""

        await state.clear()

        await message.answer(
            "Административное действие отменено."
        )

    @router.message(Command("setqr"))
    async def set_qr(
        message: Message,
        bot: Bot,
        state: FSMContext,
        settings: Settings,
        db: Database,
    ) -> None:
        """Начало загрузки QR-кода."""

        await state.clear()

        await state.set_state(
            AdminUpload.waiting_qr,
        )

        if message.photo or message.document:
            await process_qr(
                message,
                bot,
                state,
                settings,
                db,
            )
            return

        await message.answer(
            "Пришлите фотографию QR-кода или файл JPG/PNG.\n"
            "Максимальный размер — 2 МБ.\n\n"
            "Для отмены отправьте /cancel."
        )

    @router.message(Command("setlink"))
    async def set_link(
        message: Message,
        command: CommandObject,
        state: FSMContext,
        db: Database,
    ) -> None:
        """Изменение банковской ссылки."""

        await state.clear()

        arguments = (command.args or "").split()

        if len(arguments) != 2:
            await message.answer(
                "Правильный формат:\n"
                "/setlink sbp https://example.ru\n\n"
                "Доступные банки: sbp, tbank, alfa, vtb.\n"
                "Чтобы удалить ссылку, вместо URL укажите -."
            )
            return

        bank_alias = arguments[0].lower()
        url = arguments[1]

        setting_key = LINK_ALIASES.get(
            bank_alias,
        )

        if setting_key is None:
            await message.answer(
                "Неизвестный банк.\n"
                "Используйте: sbp, tbank, alfa или vtb."
            )
            return

        if url == "-":
            await db.set_setting(
                setting_key,
                "",
            )

            await message.answer(
                "Банковская ссылка удалена."
            )
            return

        if not _validate_link_for_admin(url):
            await message.answer(
                "Некорректная ссылка.\n"
                "Разрешены только действительные HTTPS-ссылки "
                "без пробелов, логинов и паролей."
            )
            return

        await db.set_setting(
            setting_key,
            url,
        )

        await message.answer(
            f"Ссылка для {bank_alias} сохранена.\n"
            "Проверьте её через /pay."
        )

    @router.message(Command("setcontact"))
    async def set_contact(
        message: Message,
        command: CommandObject,
        state: FSMContext,
        db: Database,
    ) -> None:
        """Изменение контакта поддержки."""

        await state.clear()

        value = (command.args or "").strip()

        if not value:
            await message.answer(
                "Укажите контакт поддержки.\n"
                "Пример: /setcontact @support"
            )
            return

        if len(value) > MAX_CONTACT_LENGTH:
            await message.answer(
                f"Контакт не должен превышать "
                f"{MAX_CONTACT_LENGTH} символов."
            )
            return

        if not value.isprintable():
            await message.answer(
                "Контакт содержит недопустимые символы."
            )
            return

        if "\n" in value or "\r" in value:
            await message.answer(
                "Контакт должен быть указан одной строкой."
            )
            return

        await db.set_setting(
            "support_contact",
            value,
        )

        await message.answer(
            "Контакт поддержки успешно сохранён."
        )

    @router.message(Command("setdetails"))
    async def set_details(
        message: Message,
        command: CommandObject,
        state: FSMContext,
        db: Database,
    ) -> None:
        """Изменение платёжных реквизитов."""

        await state.clear()

        value = (command.args or "").strip()

        if not value:
            await message.answer(
                "Укажите реквизиты после команды.\n"
                "Пример: /setdetails Получатель: Иванов И.И."
            )
            return

        if len(value) > MAX_DETAILS_LENGTH:
            await message.answer(
                f"Реквизиты не должны превышать "
                f"{MAX_DETAILS_LENGTH} символов."
            )
            return

        if "\x00" in value:
            await message.answer(
                "Текст содержит недопустимые символы."
            )
            return

        if any(
            ord(character) < 32 and character not in "\n\t\r"
            for character in value
        ):
            await message.answer(
                "Текст содержит недопустимые символы."
            )
            return

        await db.set_setting(
            "payment_details",
            value,
        )

        await message.answer(
            "Платёжные реквизиты успешно сохранены."
        )

    @router.message(Command("export"))
    async def export(
        message: Message,
        bot: Bot,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
        """Экспортирует заявки в закрытый административный чат."""

        await state.clear()

        if export_lock.locked():
            await message.answer(
                "Выгрузка уже выполняется. "
                "Повторите команду немного позже."
            )
            return

        async with export_lock:
            result = ""

            try:
                if not await is_closed_chat(
                    bot,
                    settings,
                ):
                    result = (
                        "ADMIN_CHAT_ID не прошёл проверку.\n"
                        "Проверьте, что это личный чат администратора "
                        "или закрытая группа без публичного username."
                    )

                else:
                    rows = await db.export_rows()

                    csv_data = await asyncio.to_thread(
                        build_csv,
                        rows,
                    )

                    xlsx_data = await asyncio.to_thread(
                        build_xlsx,
                        rows,
                    )

                    files = (
                        (
                            "payments.csv",
                            csv_data,
                        ),
                        (
                            "payments.xlsx",
                            xlsx_data,
                        ),
                    )

                    for filename, content in files:
                        document = BufferedInputFile(
                            file=content,
                            filename=filename,
                        )

                        await bot.send_document(
                            chat_id=settings.admin_chat_id,
                            document=document,
                            caption=filename,
                        )

                    result = (
                        "Выгрузка успешно отправлена "
                        "в административный чат.\n"
                        f"Количество записей: {len(rows)}."
                    )

            except Exception as error:
                logger.error(
                    "Ошибка экспорта: %s",
                    type(error).__name__,
                )

                result = (
                    "Не удалось завершить выгрузку.\n"
                    "Проверьте настройки ADMIN_CHAT_ID "
                    "и права бота в административном чате."
                )

        await message.answer(
            result,
        )

    @router.message(
        AdminUpload.waiting_qr,
        F.photo | F.document,
    )
    async def qr_file(
        message: Message,
        bot: Bot,
        state: FSMContext,
        settings: Settings,
        db: Database,
    ) -> None:
        """Принимает QR-код после команды /setqr."""

        await process_qr(
            message,
            bot,
            state,
            settings,
            db,
        )

    @router.message(AdminUpload.waiting_qr)
    async def qr_wrong(
        message: Message,
    ) -> None:
        """Сообщает о неправильном типе загруженного файла."""

        await message.answer(
            "Ожидаю фотографию или файл JPG/PNG.\n"
            "Максимальный размер: 2 МБ.\n"
            "Для отмены отправьте /cancel."
        )

    return router