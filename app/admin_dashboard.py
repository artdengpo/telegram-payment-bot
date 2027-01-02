"""Интерактивная справочная панель администратора."""

from html import escape

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from app.config import Settings
from app.database import Database
from app.staff_access import (
    add_staff,
    list_staff,
    remove_staff,
    resolve_telegram_user,
    has_admin_access,
)


PAGES = {
    "orders": (
        "📋 ЗАЯВКИ И ПОЛЬЗОВАТЕЛИ\n\n"
        "/users\n"
        "Показывает список зарегистрированных пользователей. "
        "Можно открыть карточку пользователя и посмотреть его данные, "
        "последний платёж и историю платежей.\n\n"
        "В карточке отображаются Telegram ID, контактные данные, "
        "источник регистрации и информация о согласии на обработку данных.\n\n"
        "Доступ: администратор."
    ),
    "payments": (
        "💳 ПЛАТЕЖИ И ЧЕКИ\n\n"
        "/receipts\n"
        "Повторно показывает чеки, которые ожидают проверки. "
        "Под каждым чеком доступны кнопки подтверждения и отклонения.\n\n"
        "/pendingpayments\n"
        "Показывает платежи, ожидающие оплаты или обработки. "
        "В списке указаны ID платежа, заказа, сумма и покупатель.\n\n"
        "/testpay ID\n"
        "Тестовое подтверждение платежа без реального перевода.\n"
        "Пример: /testpay 125\n"
        "Вместо 125 указывается ID платежа.\n"
        "Работает только при BOT_TEST_MODE=true. "
        "Не использовать для подтверждения реальной оплаты.\n\n"
        "Важно: обычное подтверждение чека выполняется кнопками "
        "под самим чеком. Перед подтверждением необходимо проверить "
        "фактическое поступление денег.\n\n"
        "Доступ: администратор."
    ),
    "tickets": (
        "🎟 БИЛЕТЫ И ПРОВЕРКА ВХОДА\n\n"
        "/checkin\n"
        "Открывает меню проверки билетов. Доступны три способа:\n"
        "• камера телефона через веб-сканер;\n"
        "• распознавание QR-кода по фотографии;\n"
        "• ручной ввод кода билета.\n\n"
        "/checkticket CODE\n"
        "Проверяет билет по коду.\n"
        "Пример: /checkticket TKT-XXXXXXXXXX\n\n"
        "При проверке система контролирует состояние билета "
        "и фиксирует проход. Повторно использованный билет "
        "не должен проходить повторную проверку.\n\n"
        "Для работы камеры необходим настроенный HTTPS-адрес "
        "в SCANNER_PUBLIC_URL.\n\n"
        "Доступ: сотрудник с правом проверки билетов и администратор."
    ),
    "staff": (
        "👥 СОТРУДНИКИ И ДОСТУПЫ\n\n"
        "/staff\n"
        "Показывает список сотрудников, их username, Telegram ID и роли.\n\n"
        "Добавить проверяющего по username:\n"
        "/staff_add @username checker\n\n"
        "Добавить администратора по username:\n"
        "/staff_add @username admin\n\n"
        "Вместо @username можно указать числовой Telegram ID.\n\n"
        "Удалить доступ по username:\n"
        "/staff_remove @username\n"
        "Или по числовому ID:\n"
        "/staff_remove 123456789\n\n"
        "Важно: поиск по username работает только для зарегистрированных "
        "покупателей и сотрудников, чьи профили уже есть в реестре. "
        "Нового сотрудника сначала добавь по числовому Telegram ID. "
        "После того как он откроет бота, бот обновит его username. "
        "Telegram не позволяет искать произвольных пользователей по нику.\n\n"
        "Если у человека нет username, используй числовой ID.\n\n"
        "Основные администраторы из ADMIN_IDS защищены от удаления.\n\n"
        "Доступ к управлению сотрудниками: владелец проекта."
    ),
    "settings": (
        "⚙️ НАСТРОЙКИ ОПЛАТЫ И ПОДДЕРЖКИ\n\n"
        "/setqr\n"
        "Начинает загрузку QR-кода для оплаты. После команды "
        "отправьте изображение JPG или PNG. Максимальный размер — 2 МБ.\n\n"
        "/setlink sbp https://...\n"
        "Устанавливает платёжную ссылку. Вместо sbp можно указать "
        "tbank, alfa или vtb.\n"
        "Пример: /setlink tbank https://example.ru\n"
        "Чтобы удалить ссылку, вместо адреса укажите дефис:\n"
        "/setlink tbank -\n\n"
        "/setcontact @support\n"
        "Меняет контакт поддержки. Вместо @support укажите нужный контакт.\n\n"
        "/setdetails Текст реквизитов\n"
        "Меняет текст платёжных реквизитов.\n"
        "После команды укажите новые реквизиты.\n\n"
        "/cancel\n"
        "Отменяет текущее административное действие, например "
        "загрузку QR-кода.\n\n"
        "После изменения настроек рекомендуется проверить "
        "пользовательский экран оплаты."
    ),
    "reports": (
        "📊 СТАТИСТИКА И ОТЧЁТЫ\n\n"
        "/stats\n"
        "Показывает количество пользователей и платежей, "
        "число ожидающих, оплаченных и отклонённых платежей, "
        "а также суммы ожидающих и оплаченных платежей.\n\n"
        "/export\n"
        "Формирует и отправляет CSV- и XLSX-выгрузки "
        "в административный чат ADMIN_CHAT_ID.\n\n"
        "Если выгрузка не отправляется, проверьте ADMIN_CHAT_ID "
        "и доступ бота к закрытому административному чату.\n\n"
        "Выгрузки могут содержать персональные данные. "
        "Не пересылайте их посторонним и храните в защищённом месте.\n\n"
        "Доступ: администратор."
    ),
    "all": (
        "📚 ПОЛНЫЙ СПРАВОЧНИК КОМАНД\n\n"
        "ПОЛЬЗОВАТЕЛЬСКИЕ КОМАНДЫ\n"
        "/start — начать работу, открыть приветствие и регистрацию.\n"
        "/pay — открыть свои заказы и оплату.\n"
        "/tickets — посмотреть выданные билеты.\n"
        "/delete — запросить удаление своих данных.\n"
        "/cancel — отменить текущее действие.\n\n"
        "АДМИНИСТРАТИВНЫЕ КОМАНДЫ\n"
        "/admin — открыть эту панель.\n"
        "/users — список заявок и карточки пользователей.\n"
        "/stats — статистика.\n"
        "/export — экспорт CSV и XLSX.\n"
        "/receipts — чеки на проверку.\n"
        "/pendingpayments — список ожидающих платежей.\n"
        "/testpay ID — тестовое подтверждение платежа.\n"
        "/setqr — заменить платёжный QR-код.\n"
        "/setlink — изменить банковскую ссылку.\n"
        "/setcontact — изменить контакт поддержки.\n"
        "/setdetails — изменить платёжные реквизиты.\n"
        "/checkin — меню проверки билетов.\n"
        "/checkticket CODE — проверить билет по коду.\n\n"
        "КОМАНДЫ УПРАВЛЕНИЯ СОТРУДНИКАМИ\n"
        "/staff — список сотрудников.\n"
        "/staff_add @username checker — добавить проверяющего.\n"
        "/staff_add @username admin — добавить администратора.\n"
        "/staff_remove @username — удалить доступ.\n"
        "Вместо @username можно указывать числовой ID.\n\n"
        "Чтобы добавить человека по username, после обновления он должен "
        "отправить боту /start. Если он уже запускал бота раньше, "
        "попроси отправить /start ещё раз.\n\n"
        "Команды доступны только тем ролям, которым выданы "
        "соответствующие права. Некоторые функции могут зависеть "
        "от настроек проекта и тестового режима."
    ),
}


def admin_dashboard_keyboard(
    *,
    include_staff: bool = True,
) -> InlineKeyboardMarkup:
    """Главное меню панели с учётом права управления сотрудниками."""

    rows = [
        [
            InlineKeyboardButton(
                text="📋 Заявки и пользователи",
                callback_data="adminhub:orders",
            ),
            InlineKeyboardButton(
                text="💳 Платежи и чеки",
                callback_data="adminhub:payments",
            ),
        ],
        [
            InlineKeyboardButton(
                text="🎟 Билеты и вход",
                callback_data="adminhub:tickets",
            ),
            InlineKeyboardButton(
                text="👥 Сотрудники",
                callback_data="adminhub:staff",
            ),
        ] if include_staff else [
            InlineKeyboardButton(
                text="🎟 Билеты и вход",
                callback_data="adminhub:tickets",
            ),
            InlineKeyboardButton(
                text="⚙️ Настройки",
                callback_data="adminhub:settings",
            ),
        ],
        [
            InlineKeyboardButton(
                text="⚙️ Настройки",
                callback_data="adminhub:settings",
            ),
            InlineKeyboardButton(
                text="📊 Статистика и отчёты",
                callback_data="adminhub:reports",
            ),
        ] if include_staff else [
            InlineKeyboardButton(
                text="📊 Статистика и отчёты",
                callback_data="adminhub:reports",
            ),
        ],
        [
            InlineKeyboardButton(
                text="📚 Все команды",
                callback_data="adminhub:all",
            ),
        ],
    ]

    return InlineKeyboardMarkup(
        inline_keyboard=rows,
    )


def _page_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⬅️ К разделам",
                    callback_data="adminhub:home",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📚 Все команды",
                    callback_data="adminhub:all",
                )
            ],
        ]
    )


def _staff_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📋 Список сотрудников",
                    callback_data="adminhub:staff:list",
                )
            ],
            [
                InlineKeyboardButton(
                    text="➕ Добавить проверяющего",
                    callback_data="adminhub:staff:add:checker",
                )
            ],
            [
                InlineKeyboardButton(
                    text="➕ Добавить администратора",
                    callback_data="adminhub:staff:add:admin",
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ К разделам",
                    callback_data="adminhub:home",
                )
            ],
        ]
    )


def _staff_list_keyboard(
    staff: list[dict],
) -> InlineKeyboardMarkup:
    rows = []

    for item in staff:
        if item.get("from_env"):
            continue

        username = item.get("username")

        title = (
            f"@{username}"
            if username
            else str(item["tg_id"])
        )

        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🗑 Удалить {title}",
                    callback_data=(
                        f"adminhub:staff:remove:{item['tg_id']}"
                    ),
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="adminhub:staff",
            ),
            InlineKeyboardButton(
                text="🏠 Разделы",
                callback_data="adminhub:home",
            ),
        ]
    )

    return InlineKeyboardMarkup(
        inline_keyboard=rows,
    )


def _staff_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✖️ Отмена",
                    callback_data="adminhub:staff:cancel",
                )
            ]
        ]
    )


def _staff_remove_confirmation_keyboard(
    tg_id: int,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, удалить",
                    callback_data=f"adminhub:staff:confirm:{tg_id}",
                ),
                InlineKeyboardButton(
                    text="✖️ Отмена",
                    callback_data="adminhub:staff:list",
                ),
            ]
        ]
    )


class StaffInput(StatesGroup):
    waiting_identifier = State()


class AdminDashboardAccess:
    """Проверка административной роли и личного чата."""

    async def __call__(
        self,
        callback: CallbackQuery,
        settings: Settings,
        db: Database,
    ) -> bool:
        return (
            isinstance(callback.message, Message)
            and callback.message.chat.type == ChatType.PRIVATE
            and await has_admin_access(
                db,
                callback.from_user.id,
                settings,
            )
        )


def _is_owner_message(
    message: Message,
    settings: Settings,
) -> bool:
    return (
        message.from_user is not None
        and message.from_user.id in settings.admin_ids
        and message.chat.type == ChatType.PRIVATE
    )


async def _show_staff_menu(
    message: Message,
) -> None:
    await message.edit_text(
        "👥 УПРАВЛЕНИЕ СОТРУДНИКАМИ\n\n"
        "Здесь можно посмотреть сотрудников, выдать роль проверяющего "
        "или администратора и отозвать доступ.\n\n"
        "Для добавления подойдёт числовой Telegram ID или @username.\n"
        "Поиск по username доступен для зарегистрированных покупателей "
        "и сотрудников, которые уже взаимодействовали с ботом. "
        "Для нового человека используй числовой Telegram ID; после "
        "назначения роли его username появится при следующем обращении "
        "к боту.",
        reply_markup=_staff_keyboard(),
    )


async def _show_staff_list(
    message: Message,
    db: Database,
    settings: Settings,
) -> None:
    staff = await list_staff(
        db,
        settings,
    )

    if not staff:
        text = (
            "📋 СПИСОК СОТРУДНИКОВ\n\n"
            "Пока никого не добавили."
        )

    else:
        lines = [
            "📋 СПИСОК СОТРУДНИКОВ",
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
                else "username пока неизвестен"
            )

            first_name = " ".join(
                filter(
                    None,
                    [
                        item.get("first_name"),
                        item.get("last_name"),
                    ],
                )
            )

            first_name = escape(first_name)

            display_name = (
                f"\nИмя: {first_name}"
                if first_name
                else ""
            )

            source = (
                "\nИсточник: .env (удаление здесь недоступно)"
                if item.get("from_env")
                else ""
            )

            lines.append(
                f"• {role}\n"
                f"{username}\n"
                f"ID: <code>{item['tg_id']}</code>"
                f"{display_name}{source}"
            )

        text = "\n\n".join(lines)

    await message.edit_text(
        text,
        reply_markup=_staff_list_keyboard(staff),
        parse_mode="HTML",
    )


def create_admin_dashboard_router() -> Router:
    router = Router(name="admin_dashboard")

    router.callback_query.filter(
        AdminDashboardAccess()
    )

    @router.callback_query(
        F.data.startswith("adminhub:")
    )
    async def show_dashboard_page(
        callback: CallbackQuery,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        action = (
            callback.data or ""
        ).split(":", 1)[1]

        if (
            action == "staff"
            or action.startswith("staff:")
        ) and callback.from_user.id not in settings.admin_ids:
            await callback.answer(
                "Управлять сотрудниками может только владелец проекта.",
                show_alert=True,
            )
            return

        message = callback.message

        if action == "home":
            await state.clear()

            await message.edit_text(
                "АДМИНИСТРАТИВНАЯ ПАНЕЛЬ\n\n"
                "Выберите нужный раздел. Внутри каждого раздела "
                "есть описание команд и инструменты управления.",
                reply_markup=admin_dashboard_keyboard(
                    include_staff=callback.from_user.id in settings.admin_ids,
                ),
            )

            await callback.answer()
            return

        if action == "staff":
            await state.clear()

            await _show_staff_menu(message)

            await callback.answer()
            return

        if action == "staff:list":
            await state.clear()

            await _show_staff_list(
                message,
                db,
                settings,
            )

            await callback.answer()
            return

        if action in {
            "staff:add:checker",
            "staff:add:admin",
        }:
            role = action.rsplit(":", 1)[1]

            await state.clear()
            await state.update_data(
                staff_role=role,
            )

            await state.set_state(
                StaffInput.waiting_identifier,
            )

            role_name = (
                "проверяющего"
                if role == "checker"
                else "администратора"
            )

            await message.edit_text(
                f"➕ ДОБАВЛЕНИЕ: {role_name.upper()}\n\n"
                "Отправь числовой Telegram ID или @username.\n\n"
                "Пример: @sgghasuhg\n"
                "Или: 123456789\n\n"
                "Чтобы найти человека по username, он должен предварительно "
                "открыть бота и нажать /start. Telegram не предоставляет "
                "поиск произвольных пользователей по username.",
                reply_markup=_staff_cancel_keyboard(),
            )

            await callback.answer()
            return

        if action == "staff:cancel":
            await state.clear()

            await _show_staff_menu(message)

            await callback.answer(
                "Добавление отменено."
            )
            return

        if action.startswith("staff:remove:"):
            try:
                tg_id = int(
                    action.rsplit(":", 1)[1]
                )

            except ValueError:
                await callback.answer(
                    "Некорректный ID.",
                    show_alert=True,
                )
                return

            staff = await list_staff(
                db,
                settings,
            )

            target = next(
                (
                    item
                    for item in staff
                    if item["tg_id"] == tg_id
                ),
                None,
            )

            if target is None or target.get("from_env"):
                await callback.answer(
                    "Сотрудник не найден или управляется через .env.",
                    show_alert=True,
                )
                return

            label = (
                f"@{target['username']}"
                if target.get("username")
                else str(tg_id)
            )

            await message.edit_text(
                f"Удалить доступ сотрудника {label}?\n\n"
                f"Telegram ID: <code>{tg_id}</code>",
                reply_markup=(
                    _staff_remove_confirmation_keyboard(tg_id)
                ),
                parse_mode="HTML",
            )

            await callback.answer()
            return

        if action.startswith("staff:confirm:"):
            try:
                tg_id = int(
                    action.rsplit(":", 1)[1]
                )

                deleted = await remove_staff(
                    db,
                    tg_id,
                    settings,
                )

            except (ValueError, TypeError) as error:
                await callback.answer(
                    str(error),
                    show_alert=True,
                )
                return

            await _show_staff_list(
                message,
                db,
                settings,
            )

            await callback.answer(
                "Доступ удалён."
                if deleted
                else "Сотрудник уже отсутствует."
            )
            return

        page = PAGES.get(action)

        if page is None:
            await callback.answer(
                "Раздел не найден.",
                show_alert=True,
            )
            return

        await state.clear()

        await message.edit_text(
            page,
            reply_markup=_page_keyboard(),
        )

        await callback.answer()

    @router.message(
        StaffInput.waiting_identifier,
        F.text,
    )
    async def finish_staff_add(
        message: Message,
        state: FSMContext,
        db: Database,
        settings: Settings,
    ) -> None:
        if not _is_owner_message(message, settings):
            await state.clear()
            return

        data = await state.get_data()

        role = data.get("staff_role")
        identifier = (message.text or "").strip()

        if role not in {"checker", "admin"}:
            await state.clear()

            await message.answer(
                "Состояние добавления устарело. "
                "Открой раздел «Сотрудники» заново."
            )
            return

        resolved = await resolve_telegram_user(
            db,
            identifier,
        )

        if resolved is None:
            await message.answer(
                "Не нашёл этот username или он давно не обновлялся.\n\n"
                "Попроси человека открыть нашего бота и нажать /start, "
                "затем повтори ввод. Если у него нет username, "
                "отправь его числовой ID.",
                reply_markup=_staff_cancel_keyboard(),
            )
            return

        tg_id = int(resolved["tg_id"])

        try:
            await add_staff(
                db,
                tg_id,
                role,
                message.from_user.id,
                settings,
            )

        except ValueError as error:
            await message.answer(
                str(error),
                reply_markup=_staff_cancel_keyboard(),
            )
            return

        await state.clear()

        role_name = (
            "администратор"
            if role == "admin"
            else "проверяющий"
        )

        username = (
            f"@{resolved['username']}"
            if resolved.get("username")
            else "username не указан"
        )

        name = " ".join(
            filter(
                None,
                [
                    resolved.get("first_name"),
                    resolved.get("last_name"),
                ],
            )
        )

        name = escape(name)

        name_line = (
            f"\nИмя: {name}"
            if name
            else ""
        )

        await message.answer(
            f"✅ Сотрудник добавлен.\n\n"
            f"Роль: {role_name}\n"
            f"Пользователь: {username}{name_line}\n"
            f"Telegram ID: <code>{tg_id}</code>",
            reply_markup=_staff_keyboard(),
            parse_mode="HTML",
        )

    @router.message(
        StaffInput.waiting_identifier
    )
    async def staff_add_wrong_input(
        message: Message,
        settings: Settings,
    ) -> None:
        if _is_owner_message(message, settings):
            await message.answer(
                "Отправь username текстом (например, @name) "
                "или числовой ID."
            )

    return router