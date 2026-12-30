"""Безопасное формирование CSV и XLSX."""

import csv
import io

from collections.abc import Sequence
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font


HEADERS = (
    "payment_id",
    "telegram_id",
    "last_name",
    "first_name",
    "email",
    "source",
    "amount_rub",
    "status",
    "created_at_utc",
    "consent_version",
    "consent_at_utc",
)


DANGEROUS_PREFIXES = (
    "=",
    "+",
    "-",
    "@",
    "\uff1d",
    "\uff0b",
    "\uff0d",
    "\uff20",
)


LEADING_WHITESPACE = (
    " \t\r\n\v\f"
    "\u00a0"
    "\u200b"
    "\u2028"
    "\u2029"
    "\ufeff"
)


def safe_cell(value: Any) -> Any:
    """
    Подготавливает значение ячейки к безопасному экспорту.

    Защита:
    - удаление недопустимых XML-символов;
    - нейтрализация строк, начинающихся с формул;
    - обработка пробелов и управляющих символов перед формулой.

    Числовые значения остаются числовыми.
    """

    if not isinstance(value, str):
        return value

    value = ILLEGAL_CHARACTERS_RE.sub(
        "",
        value,
    )

    normalized = value.lstrip(
        LEADING_WHITESPACE,
    )

    starts_with_control = value.startswith(
        ("\t", "\r", "\n"),
    )

    starts_with_formula = normalized.startswith(
        DANGEROUS_PREFIXES,
    )

    if starts_with_control or starts_with_formula:
        return f"'{value}"

    return value


def _validate_rows(
    rows: Sequence[Sequence[Any]],
) -> None:
    """Проверяет структуру записей перед экспортом."""

    for row_number, row in enumerate(rows, start=1):
        if len(row) != len(HEADERS):
            raise ValueError(
                f"Некорректное количество столбцов "
                f"в записи {row_number}"
            )


def build_csv(
    rows: Sequence[Sequence[Any]],
) -> bytes:
    """
    Формирует CSV в памяти.

    Разделитель: ;
    Кодировка: UTF-8 BOM.
    Все поля заключаются в кавычки.
    """

    _validate_rows(rows)

    buffer = io.StringIO(
        newline="",
    )

    writer = csv.writer(
        buffer,
        delimiter=";",
        quoting=csv.QUOTE_ALL,
        lineterminator="\n",
    )

    writer.writerow(
        HEADERS,
    )

    for row in rows:
        safe_row = [
            safe_cell(value)
            for value in row
        ]

        writer.writerow(
            safe_row,
        )

    return buffer.getvalue().encode(
        "utf-8-sig",
    )


def build_xlsx(
    rows: Sequence[Sequence[Any]],
) -> bytes:
    """
    Формирует Excel XLSX в оперативной памяти.

    Пользовательские строки принудительно записываются
    как текстовые ячейки, чтобы исключить выполнение формул.
    """

    _validate_rows(rows)

    workbook = Workbook()

    sheet = workbook.active

    if sheet is None:
        raise RuntimeError(
            "Не удалось создать лист Excel"
        )

    sheet.title = "payments"

    sheet.append(
        list(HEADERS),
    )

    for row in rows:
        sheet.append(
            [
                safe_cell(value)
                for value in row
            ],
        )

    # Все текстовые ячейки принудительно обозначаем как строки.
    for worksheet_row in sheet.iter_rows():
        for cell in worksheet_row:
            if isinstance(cell.value, str):
                cell.data_type = "s"

    # Форматирование заголовков.
    for cell in sheet[1]:
        cell.font = Font(
            bold=True,
        )

        sheet.column_dimensions[
            cell.column_letter
        ].width = 22

    # Удобство просмотра.
    sheet.freeze_panes = "A2"

    sheet.auto_filter.ref = sheet.dimensions

    sheet.sheet_view.showGridLines = False

    # Создание файла непосредственно в памяти.
    buffer = io.BytesIO()

    workbook.save(
        buffer,
    )

    workbook.close()

    return buffer.getvalue()