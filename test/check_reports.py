"""Проверка безопасности CSV и XLSX."""

import csv
import io
import sys

from pathlib import Path

# Добавляем корень проекта в пути поиска Python.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from openpyxl import load_workbook

from app.reports import (
    HEADERS,
    build_csv,
    build_xlsx,
    safe_cell,
)


def main() -> None:
    """Запускает проверки формирования отчётов."""

    test_rows = [
        (
            1,
            123456789,
            "=1+1",
            "+SUM(1,1)",
            "test@example.ru",
            "direct",
            500,
            "pending",
            "2026-12-30T12:00:00+00:00",
            "dev-1",
            "2026-12-30T12:00:00+00:00",
        ),
    ]

    # Проверка нейтрализации формул.
    assert safe_cell("=1+1") == "'=1+1"
    assert safe_cell("+SUM(1,1)") == "'+SUM(1,1)"
    assert safe_cell(" обычный текст") == " обычный текст"

    print("[OK] Защита формул")

    # Проверка CSV.
    csv_data = build_csv(test_rows)
    csv_text = csv_data.decode("utf-8-sig")

    csv_rows = list(
        csv.reader(
            io.StringIO(csv_text),
            delimiter=";",
        )
    )

    assert tuple(csv_rows[0]) == HEADERS
    assert csv_rows[1][2] == "'=1+1"
    assert csv_rows[1][3] == "'+SUM(1,1)"

    print("[OK] Формирование CSV")
    print("[OK] Защита формул в CSV")

    # Проверка XLSX.
    xlsx_data = build_xlsx(test_rows)

    workbook = load_workbook(
        io.BytesIO(xlsx_data),
        data_only=False,
    )

    try:
        sheet = workbook.active

        assert sheet is not None
        assert sheet["C2"].value == "'=1+1"
        assert sheet["D2"].value == "'+SUM(1,1)"
        assert sheet["C2"].data_type == "s"
        assert sheet["D2"].data_type == "s"
        assert sheet["A1"].value == "payment_id"

    finally:
        workbook.close()

    print("[OK] Формирование XLSX")
    print("[OK] Защита формул в XLSX")

    print("\nREPORTS_OK")


if __name__ == "__main__":
    main()