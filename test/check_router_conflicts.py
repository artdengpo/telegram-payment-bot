"""Проверки, предотвращающие повторное объявление конфликтующих роутов."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


class RouterConflictTests(unittest.TestCase):
    def test_testpay_has_one_owner(self) -> None:
        receipt = source("app/receipt_admin.py")
        delivery = source("app/ticket_delivery.py")

        self.assertEqual(receipt.count('Command("testpay")'), 1)
        self.assertNotIn('Command("testpay")', delivery)

    def test_payment_approval_has_one_owner(self) -> None:
        receipt = source("app/receipt_admin.py")
        delivery = source("app/ticket_delivery.py")

        self.assertEqual(
            receipt.count('F.data.startswith("admin:payment:approve:")'),
            1,
        )
        self.assertNotIn(
            'F.data.startswith("admin:payment:approve:")',
            delivery,
        )

    def test_ticket_delivery_is_the_only_ticket_command_handler(self) -> None:
        delivery = source("app/ticket_delivery.py")
        handlers = source("app/handlers.py")

        self.assertEqual(delivery.count('Command("tickets")'), 1)
        self.assertNotIn('Command("tickets")', handlers)

    def test_ticket_button_has_one_handler(self) -> None:
        delivery = source("app/ticket_delivery.py")
        menu = source("app/menu.py")

        self.assertEqual(
            delivery.count("F.data == CALLBACK_MY_TICKETS"),
            1,
        )
        self.assertNotIn("CALLBACK_MY_TICKETS", menu)


if __name__ == "__main__":
    unittest.main(verbosity=2)
