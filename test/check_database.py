"""Проверка работы базы данных Telegram-бота."""

import asyncio
import sys

from pathlib import Path

# Добавляем корневую папку проекта в пути поиска Python.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.config import BASE_DIR
from app.database import Database


async def main() -> None:
    """Выполняет проверку SQLite."""

    test_path = (
        BASE_DIR
        / "data"
        / "_database_smoke_test.sqlite3"
    )

    test_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    # Удаляем остатки предыдущей тестовой базы.
    for suffix in ("", "-wal", "-shm"):
        file_path = Path(str(test_path) + suffix)
        file_path.unlink(missing_ok=True)

    db = Database(
        test_path,
        qr_filename="assets/payment_qr.jpg",
    )

    try:
        # 1. Подключение и создание таблиц.
        await db.connect()

        print("[OK] SQLite подключена")

        # 2. Проверка отсутствующей настройки.
        missing = await db.get_setting(
            "test_missing_setting"
        )

        assert missing == ""

        print("[OK] Пустая настройка возвращается как ''")

        # 3. Проверка сохранения настройки.
        await db.set_setting(
            "link_sbp",
            "https://example.ru/pay",
        )

        saved_link = await db.get_setting(
            "link_sbp"
        )

        assert saved_link == "https://example.ru/pay"

        print("[OK] Настройки успешно сохраняются")

        # 4. Регистрация тестового пользователя.
        test_tg_id = 987654321012

        await db.register(
            tg_id=test_tg_id,
            last_name="Тестов",
            first_name="Тест",
            email="test@example.ru",
            source="direct",
            consent_version="test-1",
            amount_rub=500,
        )

        assert await db.has_user(test_tg_id)

        print("[OK] Пользователь зарегистрирован")

        # 5. Проверка платежа.
        rows = await db.export_rows()

        assert len(rows) == 1
        assert rows[0][7] == "pending"
        assert rows[0][6] == 500

        print("[OK] Создан платеж pending на 500 рублей")

        # 6. Проверка повторной регистрации.
        await db.register(
            tg_id=test_tg_id,
            last_name="Тестов",
            first_name="Тест",
            email="test@example.ru",
            source="direct",
            consent_version="test-1",
            amount_rub=500,
        )

        rows = await db.export_rows()

        assert len(rows) == 1

        print("[OK] Повторная регистрация не создаёт дубликат pending")

        # 7. Проверка удаления.
        await db.delete_user(test_tg_id)

        assert not await db.has_user(test_tg_id)

        rows = await db.export_rows()

        assert len(rows) == 0

        print("[OK] Пользователь и связанные платежи удалены")

        print("\nDATABASE_OK")

    finally:
        await db.close()

        # Удаляем тестовую БД и файлы SQLite WAL.
        for suffix in ("", "-wal", "-shm"):
            file_path = Path(str(test_path) + suffix)
            file_path.unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(main())