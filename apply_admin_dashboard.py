
from pathlib import Path
from datetime import datetime
import re
import shutil
import sys


ROOT = Path(__file__).resolve().parent
ADMIN_FILE = ROOT / "app" / "admin.py"
MAIN_FILE = ROOT / "app" / "main.py"
DASHBOARD_FILE = ROOT / "app" / "admin_dashboard.py"


DASHBOARD_CODE = r'''"""Интерактивная справочная панель администратора."""

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from app.config import Settings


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
        "Показывает список добавленных сотрудников и их роли.\n\n"
        "/staff_add TELEGRAM_ID checker\n"
        "Добавляет проверяющего.\n"
        "Пример: /staff_add 123456789 checker\n\n"
        "/staff_add TELEGRAM_ID admin\n"
        "Добавляет администратора.\n"
        "Пример: /staff_add 123456789 admin\n\n"
        "/staff_remove TELEGRAM_ID\n"
        "Удаляет сотруднику доступ.\n"
        "Пример: /staff_remove 123456789\n\n"
        "Telegram ID — числовой идентификатор аккаунта. "
        "Его нужно проверить перед выдачей доступа.\n\n"
        "Основные администраторы, указанные в ADMIN_IDS, "
        "не должны удаляться через список сотрудников.\n\n"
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
        "/staff_add ID checker — добавить проверяющего.\n"
        "/staff_add ID admin — добавить администратора.\n"
        "/staff_remove ID — удалить доступ сотрудника.\n\n"
        "Команды доступны только тем ролям, которым выданы "
        "соответствующие права. Некоторые функции могут зависеть "
        "от настроек проекта и тестового режима."
    ),
}


def admin_dashboard_keyboard() -> InlineKeyboardMarkup:
    """Главное меню справочной панели."""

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
        ],
        [
            InlineKeyboardButton(
                text="📚 Все команды",
                callback_data="adminhub:all",
            ),
        ],
    ]

    return InlineKeyboardMarkup(inline_keyboard=rows)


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


class AdminDashboardAccess:
    """Проверка владельца панели и личного чата."""

    async def __call__(
        self,
        callback: CallbackQuery,
        settings: Settings,
    ) -> bool:
        return (
            callback.from_user.id in settings.admin_ids
            and isinstance(callback.message, Message)
            and callback.message.chat.type == ChatType.PRIVATE
        )


def create_admin_dashboard_router() -> Router:
    router = Router(name="admin_dashboard")
    router.callback_query.filter(AdminDashboardAccess())

    @router.callback_query(F.data.startswith("adminhub:"))
    async def show_dashboard_page(callback: CallbackQuery) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer(
                "Сообщение недоступно.",
                show_alert=True,
            )
            return

        action = (callback.data or "").split(":", 1)[1]

        if action == "home":
            await callback.message.edit_text(
                "АДМИНИСТРАТИВНАЯ ПАНЕЛЬ\n\n"
                "Выберите нужный раздел. Внутри каждого раздела "
                "есть описание команд и примеры их использования.",
                reply_markup=admin_dashboard_keyboard(),
            )
            await callback.answer()
            return

        page = PAGES.get(action)

        if page is None:
            await callback.answer(
                "Раздел не найден.",
                show_alert=True,
            )
            return

        await callback.message.edit_text(
            page,
            reply_markup=_page_keyboard(),
        )
        await callback.answer()

    return router
'''


def backup_file(path: Path, backup_dir: Path) -> None:
    if path.exists():
        target = backup_dir / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def patch_admin_file() -> None:
    source = ADMIN_FILE.read_text(encoding="utf-8")

    import_line = "from app.admin_dashboard import admin_dashboard_keyboard"

    if import_line not in source:
        anchor = "from app.database import Database"
        if anchor not in source:
            raise RuntimeError("Не найден импорт Database в app/admin.py")
        source = source.replace(
            anchor,
            anchor + "\n" + import_line,
            1,
        )

    pattern = re.compile(
        r'    @router\.message\(Command\("admin"\)\)\n'
        r'    async def admin_menu\(.*?'
        r'(?=    @router\.message\(Command\("stats"\)\))',
        re.DOTALL,
    )

    replacement = '''    @router.message(Command("admin"))
    async def admin_menu(
        message: Message,
        state: FSMContext,
    ) -> None:
        """Главное меню администратора."""

        await state.clear()

        await message.answer(
            "АДМИНИСТРАТИВНАЯ ПАНЕЛЬ\\\\n\\\\n"
            "Выберите раздел, чтобы посмотреть функции бота, "
            "команды и примеры их использования.",
            reply_markup=admin_dashboard_keyboard(),
        )

'''

    updated, count = pattern.subn(replacement, source, count=1)

    if count != 1:
        raise RuntimeError(
            "Не удалось безопасно найти обработчик /admin. "
            "Файл не изменён. Нужна проверка локальной версии app/admin.py."
        )

    ADMIN_FILE.write_text(updated, encoding="utf-8")


def patch_main_file() -> None:
    source = MAIN_FILE.read_text(encoding="utf-8")

    import_line = (
        "from app.admin_dashboard import create_admin_dashboard_router"
    )

    if import_line not in source:
        anchor = "from app.admin import create_admin_router"
        if anchor not in source:
            raise RuntimeError("Не найден импорт create_admin_router в app/main.py")
        source = source.replace(
            anchor,
            anchor + "\n" + import_line,
            1,
        )

    include_line = "dispatcher.include_router(create_admin_dashboard_router())"

    if include_line not in source:
        anchor = "dispatcher.include_router(create_admin_router())"
        if anchor not in source:
            raise RuntimeError("Не найдено подключение админ-роутера в app/main.py")
        source = source.replace(
            anchor,
            anchor + "\n    " + include_line,
            1,
        )

    MAIN_FILE.write_text(source, encoding="utf-8")


def main() -> int:
    required = [ADMIN_FILE, MAIN_FILE]

    for path in required:
        if not path.exists():
            print(f"ОШИБКА: не найден файл {path.relative_to(ROOT)}")
            return 1

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = ROOT / f"backup_before_admin_dashboard_{timestamp}"

    try:
        backup_file(ADMIN_FILE, backup_dir)
        backup_file(MAIN_FILE, backup_dir)

        DASHBOARD_FILE.write_text(
            DASHBOARD_CODE,
            encoding="utf-8",
        )

        patch_admin_file()
        patch_main_file()

    except Exception as error:
        print("\nОШИБКА УСТАНОВКИ:")
        print(error)
        print("\nРезервная копия, если она была создана:")
        print(backup_dir)
        return 1

    print("\nГОТОВО!")
    print("Интерактивная административная панель установлена.")
    print(f"Резервная копия: {backup_dir}")
    print("\nСоздан файл:")
    print(" app/admin_dashboard.py")
    print("\nОбновлены файлы:")
    print(" app/admin.py")
    print(" app/main.py")
    print("\nСледующий шаг:")
    print(" python -m compileall app")
    print(" python -c \"import app.main\"")
    return 0


if __name__ == "__main__":
    sys.exit(main())
