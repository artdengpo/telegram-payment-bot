"""Проверка безопасности административных функций."""

import io
import sys
import tempfile

from pathlib import Path

from PIL import Image, UnidentifiedImageError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.admin import (
    LINK_ALIASES,
    MAX_QR_BYTES,
    _save_qr_image,
    _validate_link_for_admin,
)


def create_test_image() -> bytes:
    """Создаёт тестовое PNG-изображение в памяти."""

    buffer = io.BytesIO()

    image = Image.new(
        "RGB",
        (300, 300),
        "white",
    )

    image.save(
        buffer,
        format="PNG",
    )

    image.close()

    return buffer.getvalue()


def test_payment_urls() -> None:
    """Проверяет допустимые и запрещённые URL."""

    assert _validate_link_for_admin(
        "https://bank.example/pay"
    )

    assert _validate_link_for_admin(
        "https://bank.example/pay?order=123"
    )

    assert not _validate_link_for_admin(
        "http://bank.example/pay"
    )

    assert not _validate_link_for_admin(
        "javascript:alert(1)"
    )

    assert not _validate_link_for_admin(
        "data:text/html,test"
    )

    assert not _validate_link_for_admin(
        "https://user:password@bank.example/pay"
    )

    assert not _validate_link_for_admin(
        "https://bank example/pay"
    )

    assert not _validate_link_for_admin("")

    print("[OK] Проверка HTTPS-ссылок")


def test_bank_keys() -> None:
    """Проверяет единые ключи банковских ссылок."""

    expected = {
        "sbp": "link_sbp",
        "tbank": "link_tbank",
        "alfa": "link_alfa",
        "vtb": "link_vtb",
    }

    assert LINK_ALIASES == expected

    print("[OK] Единые ключи банков")


def test_qr_image() -> None:
    """Проверяет безопасное сохранение QR-изображения."""

    data_directory = PROJECT_ROOT / "data"

    data_directory.mkdir(
        parents=True,
        exist_ok=True,
    )

    raw_image = create_test_image()

    with tempfile.TemporaryDirectory(
        prefix="qr-test-",
        dir=data_directory,
    ) as temporary_directory:

        target = Path(temporary_directory) / "test.png"

        # Проверяем сохранение корректной картинки.
        _save_qr_image(
            raw_image,
            target,
        )

        assert target.is_file()

        with Image.open(target) as saved_image:
            assert saved_image.format == "PNG"
            assert saved_image.size == (300, 300)

        print("[OK] Сохранение PNG")

        # Проверяем отклонение слишком большого файла.
        try:
            _save_qr_image(
                b"x" * (MAX_QR_BYTES + 1),
                target,
            )
        except ValueError:
            pass
        else:
            raise AssertionError(
                "Слишком большой файл не был отклонён"
            )

        print("[OK] Ограничение размера QR")

        # Проверяем отклонение повреждённого изображения.
        try:
            _save_qr_image(
                b"this is not an image",
                target,
            )
        except (UnidentifiedImageError, OSError):
            pass
        else:
            raise AssertionError(
                "Повреждённое изображение не было отклонено"
            )

        print("[OK] Отклонение повреждённого изображения")


def main() -> None:
    """Запускает административные проверки."""

    test_payment_urls()
    test_bank_keys()
    test_qr_image()

    print("\nADMIN_TESTS_OK")


if __name__ == "__main__":
    main()