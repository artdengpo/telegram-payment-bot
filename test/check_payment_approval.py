"""Регрессионные проверки атомарного подтверждения платежей.

Запуск из корня проекта:
    python test/check_payment_approval.py
"""

import asyncio
import tempfile
import unittest
from pathlib import Path

from app.database import Database
from app.staff_access import ensure_staff_table


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class PaymentApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=PROJECT_ROOT / "test",
            prefix="payment_approval_",
        )
        self.db = Database(
            Path(self.temp_dir.name) / "test.sqlite3",
        )
        await self.db.connect()
        await ensure_staff_table(self.db)

        await self.db.register(
            tg_id=987654321,
            last_name="Тестов",
            first_name="Тест",
            email="test@example.com",
            source="direct",
            consent_version="test-1",
            consent_at="2027-01-02T00:00:00+00:00",
            phone="+79990000000",
        )

        self.order_id = await self.db.create_order(
            tg_id=987654321,
            participants=[
                {
                    "last_name": "Участник",
                    "first_name": "Тестовый",
                    "patronymic": None,
                }
            ],
            price_per_ticket_rub=500,
        )

        async with self.db.conn.execute(
            "SELECT id FROM payments WHERE order_id = ?",
            (self.order_id,),
        ) as cursor:
            row = await cursor.fetchone()

        self.payment_id = int(row["id"])

    async def asyncTearDown(self) -> None:
        await self.db.close()
        self.temp_dir.cleanup()

    async def _payment_status(self) -> str:
        async with self.db.conn.execute(
            "SELECT status FROM payments WHERE id = ?",
            (self.payment_id,),
        ) as cursor:
            row = await cursor.fetchone()
        return str(row["status"])

    async def test_consent_version_is_updated_transactionally(self) -> None:
        updated = await self.db.update_user_consent(
            987654321,
            "policy-2",
            "2027-01-02T01:00:00+00:00",
        )

        self.assertTrue(updated)

        user = await self.db.get_user(987654321)
        self.assertEqual(user["consent_version"], "policy-2")
        self.assertEqual(
            user["consent_at"],
            "2027-01-02T01:00:00+00:00",
        )

    async def test_delete_user_removes_non_staff_telegram_profile(self) -> None:
        cursor = await self.db.conn.execute(
            "INSERT INTO telegram_users "
            "(tg_id, username, first_name, last_name, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                987654321,
                "test_user",
                "Тест",
                "Тестов",
                "2027-01-02T00:00:00+00:00",
            ),
        )
        await cursor.close()
        await self.db.conn.commit()

        await self.db.delete_user(987654321)

        self.assertIsNone(await self.db.get_user(987654321))
        async with self.db.conn.execute(
            "SELECT 1 FROM telegram_users WHERE tg_id = ?",
            (987654321,),
        ) as cursor:
            self.assertIsNone(await cursor.fetchone())

    async def test_delete_user_preserves_staff_registry_profile(self) -> None:
        cursor = await self.db.conn.execute(
            "INSERT INTO telegram_users "
            "(tg_id, username, first_name, last_name, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                987654321,
                "staff_user",
                "Сотрудник",
                "Тестовый",
                "2027-01-02T00:00:00+00:00",
            ),
        )
        await cursor.close()

        cursor = await self.db.conn.execute(
            "INSERT INTO staff (tg_id, role, added_by, created_at) "
            "VALUES (?, 'checker', ?, ?)",
            (
                987654321,
                111111111,
                "2027-01-02T00:00:00+00:00",
            ),
        )
        await cursor.close()
        await self.db.conn.commit()

        await self.db.delete_user(987654321)

        self.assertIsNone(await self.db.get_user(987654321))
        async with self.db.conn.execute(
            "SELECT username FROM telegram_users WHERE tg_id = ?",
            (987654321,),
        ) as cursor:
            row = await cursor.fetchone()

        self.assertIsNotNone(row)
        self.assertEqual(row["username"], "staff_user")

    async def test_manual_approval_requires_receipt(self) -> None:
        ticket = await self.db.approve_payment(
            self.payment_id,
            test_mode=False,
        )

        self.assertIsNone(ticket)
        self.assertEqual(await self._payment_status(), "pending")

        saved = await self.db.save_receipt(
            self.payment_id,
            987654321,
            "test-receipt-file-id",
            "photo",
        )
        self.assertTrue(saved)

        ticket = await self.db.approve_payment(
            self.payment_id,
            test_mode=False,
        )

        self.assertIsNotNone(ticket)
        self.assertTrue(str(ticket["ticket_code"]).startswith("TKT-"))
        self.assertEqual(await self._payment_status(), "paid")

    async def test_concurrent_approval_is_idempotent(self) -> None:
        results = await asyncio.gather(
            self.db.approve_payment(self.payment_id, test_mode=True),
            self.db.approve_payment(self.payment_id, test_mode=True),
        )

        successful = [item for item in results if item is not None]
        self.assertEqual(len(successful), 1)
        self.assertTrue(
            str(successful[0]["ticket_code"]).startswith("TEST-")
        )
        self.assertEqual(await self._payment_status(), "paid")

        async with self.db.conn.execute(
            "SELECT COUNT(*) AS total FROM participants "
            "WHERE order_id = ? AND ticket_status = 'issued'",
            (self.order_id,),
        ) as cursor:
            row = await cursor.fetchone()

        self.assertEqual(int(row["total"]), 1)

    async def test_existing_ticket_prevents_payment_approval(self) -> None:
        cursor = await self.db.conn.execute(
            "UPDATE participants SET "
            "ticket_status = 'issued', ticket_code = ? "
            "WHERE order_id = ?",
            ("TKT-AAAAAAAAAA", self.order_id),
        )
        await cursor.close()
        await self.db.conn.commit()

        ticket = await self.db.approve_payment(
            self.payment_id,
            test_mode=True,
        )

        self.assertIsNone(ticket)
        self.assertEqual(await self._payment_status(), "pending")

        async with self.db.conn.execute(
            "SELECT ticket_code FROM participants WHERE order_id = ?",
            (self.order_id,),
        ) as cursor:
            row = await cursor.fetchone()

        self.assertEqual(row["ticket_code"], "TKT-AAAAAAAAAA")


if __name__ == "__main__":
    unittest.main(verbosity=2)
