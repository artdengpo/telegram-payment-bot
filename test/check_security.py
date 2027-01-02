"""Регрессионные проверки экспорта и Telegram Mini App.

Запуск из корня проекта:
    python test/check_security.py
"""

import csv
import hashlib
import hmac
import io
import json
import time
import unittest
from urllib.parse import urlencode

from openpyxl import load_workbook

from app.reports import HEADERS, build_csv, build_xlsx, safe_cell
from app.web_scanner import validate_telegram_init_data


BOT_TOKEN = "123456:TEST_TOKEN_FOR_UNIT_TESTS"


def make_init_data(\n    *,\n    auth_date: int | None = None,\n    user_id: int = 123456789,\n) -> str:
    values = {
        "auth_date": str(auth_date or int(time.time())),
        "query_id": "AAEAAExample",
        "user": json.dumps(
            {"id": user_id, "first_name": "Test"},
            separators=(",", ":"),
        ),
    }
    data_check_string = "\n".join(
        f"{key}={value}"
        for key, value in sorted(values.items())
    )
    secret_key = hmac.new(
        b"WebAppData",
        BOT_TOKEN.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    signature = hmac.new(
        secret_key,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    values["hash"] = signature
    return urlencode(values)


class ExportSecurityTests(unittest.TestCase):
    def test_formula_prefixes_are_neutralized(self) -> None:
        dangerous = (
            "=1+1",
            "+1+1",
            "-1+1",
            "@SUM(A1:A2)",
            "   =1+1",
            "\t=1+1",
            "\n=1+1",
            "\r=1+1",
        )

        for value in dangerous:
            with self.subTest(value=repr(value)):
                self.assertTrue(safe_cell(value).startswith("'"))

    def test_csv_export_neutralizes_formula_cells(self) -> None:
        row = ["=1+1"] + ["safe"] * (len(HEADERS) - 1)
        exported = build_csv([row]).decode("utf-8-sig")
        parsed = list(csv.reader(io.StringIO(exported), delimiter=";"))

        self.assertEqual(parsed[1][0], "'=1+1")

    def test_xlsx_export_writes_formula_like_values_as_text(self) -> None:
        row = ["=1+1"] + ["safe"] * (len(HEADERS) - 1)
        exported = build_xlsx([row])
        workbook = load_workbook(io.BytesIO(exported), data_only=False)

        try:
            cell = workbook.active["A2"]
            self.assertEqual(cell.value, "'=1+1")
            self.assertEqual(cell.data_type, "s")
        finally:
            workbook.close()


class MiniAppSecurityTests(unittest.TestCase):
    def test_valid_signed_init_data_is_accepted(self) -> None:
        init_data = make_init_data()
        self.assertEqual(
            validate_telegram_init_data(init_data, BOT_TOKEN),
            123456789,
        )

    def test_future_auth_date_is_rejected(self) -> None:
        init_data = make_init_data(
            auth_date=int(time.time()) + 120,
        )
        self.assertIsNone(
            validate_telegram_init_data(init_data, BOT_TOKEN)
        )

    def test_non_positive_user_id_is_rejected(self) -> None:
        init_data = make_init_data(user_id=0)
        self.assertIsNone(
            validate_telegram_init_data(init_data, BOT_TOKEN)
        )

    def test_duplicate_init_data_keys_are_rejected(self) -> None:
        init_data = make_init_data() + "&auth_date=1"
        self.assertIsNone(
            validate_telegram_init_data(init_data, BOT_TOKEN)
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
