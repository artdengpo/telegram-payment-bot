"""Загрузка и проверка конфигурации приложения."""

import ipaddress
import os

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent


def resolve_project_path(
    raw_path: str | Path,
    *,
    variable_name: str = "PATH",
) -> Path:
    """Возвращает безопасный абсолютный путь внутри проекта."""

    try:
        raw_value = os.fspath(raw_path)
    except TypeError:
        raise RuntimeError(
            f"{variable_name} должен содержать корректный путь"
        ) from None

    if not raw_value or not raw_value.strip():
        raise RuntimeError(
            f"{variable_name} не может быть пустым"
        )

    if "\x00" in raw_value:
        raise RuntimeError(
            f"{variable_name} содержит недопустимый символ"
        )

    if raw_value.startswith("~"):
        raise RuntimeError(
            f"{variable_name}: использование ~ запрещено"
        )

    candidate = Path(raw_value)

    if not candidate.is_absolute():
        candidate = BASE_DIR / candidate

    try:
        resolved = candidate.resolve(strict=False)
        project_root = BASE_DIR.resolve(strict=True)
        relative = resolved.relative_to(project_root)
    except (OSError, ValueError, RuntimeError):
        raise RuntimeError(
            f"{variable_name} должен находиться внутри папки проекта"
        ) from None

    if not relative.parts:
        raise RuntimeError(
            f"{variable_name} не может указывать на корень проекта"
        )

    return resolved


def _required(name: str) -> str:
    """Получает обязательную переменную окружения."""

    value = os.getenv(name, "").strip()

    if not value:
        raise RuntimeError(
            f"Не задана обязательная переменная окружения: {name}"
        )

    return value


def _parse_integer(name: str, value: str) -> int:
    """Преобразует строку в целое число."""

    try:
        return int(value.strip())
    except (TypeError, ValueError):
        raise RuntimeError(
            f"Переменная {name} должна содержать целое число"
        ) from None


def _parse_admin_ids(value: str) -> frozenset[int]:
    """Проверяет числовые ID администраторов."""

    parts = value.split(",")

    if not parts or any(not item.strip() for item in parts):
        raise RuntimeError(
            "ADMIN_IDS должен содержать числовые ID через запятую"
        )

    admin_ids = set()

    for item in parts:
        admin_id = _parse_integer("ADMIN_IDS", item)

        if admin_id <= 0:
            raise RuntimeError(
                "ADMIN_IDS должен содержать положительные ID"
            )

        admin_ids.add(admin_id)

    if not admin_ids:
        raise RuntimeError(
            "ADMIN_IDS не содержит администраторов"
        )

    return frozenset(admin_ids)


def _validate_https_url(
    value: str,
    *,
    variable_name: str,
) -> str:
    """Проверяет HTTPS-ссылку."""

    if len(value) > 2048:
        raise RuntimeError(
            f"{variable_name} превышает допустимую длину"
        )

    if any(
        character.isspace() or ord(character) < 33
        for character in value
    ):
        raise RuntimeError(
            f"{variable_name} содержит пробелы или управляющие символы"
        )

    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        _ = parts.port
    except ValueError:
        raise RuntimeError(
            f"{variable_name} содержит некорректный URL"
        ) from None

    if parts.scheme.lower() != "https":
        raise RuntimeError(
            f"{variable_name} должна использовать HTTPS"
        )

    if not hostname:
        raise RuntimeError(
            f"{variable_name} должна содержать имя хоста"
        )

    if parts.username is not None or parts.password is not None:
        raise RuntimeError(
            f"{variable_name} не должна содержать логин или пароль"
        )

    try:
        ipaddress.ip_address(hostname)
        is_ip_address = True
    except ValueError:
        is_ip_address = False

    if not is_ip_address:
        try:
            hostname = hostname.encode("idna").decode("ascii")
        except UnicodeError:
            raise RuntimeError(
                f"{variable_name} содержит некорректное имя хоста"
            ) from None

        labels = hostname.rstrip(".").split(".")

        if len(labels) < 2:
            raise RuntimeError(
                f"{variable_name} должна содержать полноценный домен"
            )

        for label in labels:
            if (
                not label
                or len(label) > 63
                or label.startswith("-")
                or label.endswith("-")
                or not all(
                    character.isalnum() or character == "-"
                    for character in label
                )
            ):
                raise RuntimeError(
                    f"{variable_name} содержит некорректное имя хоста"
                )

    return value


def _validate_proxy_url(value: str) -> str:
    """Проверяет необязательный адрес прокси."""

    if not value:
        return ""

    if len(value) > 2048:
        raise RuntimeError(
            "TELEGRAM_PROXY_URL слишком длинный"
        )

    if any(
        character.isspace() or ord(character) < 33
        for character in value
    ):
        raise RuntimeError(
            "TELEGRAM_PROXY_URL содержит недопустимые символы"
        )

    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        _ = parts.port
    except ValueError:
        raise RuntimeError(
            "TELEGRAM_PROXY_URL содержит некорректный адрес"
        ) from None

    if parts.scheme.lower() not in {
        "http",
        "https",
        "socks5",
        "socks5h",
    }:
        raise RuntimeError(
            "TELEGRAM_PROXY_URL использует неподдерживаемую схему"
        )

    if not hostname:
        raise RuntimeError(
            "TELEGRAM_PROXY_URL должен содержать имя хоста"
        )

    return value


@dataclass(frozen=True, slots=True)
class Settings:
    """Неизменяемые настройки Telegram-бота."""

    bot_token: str = field(repr=False)

    admin_ids: frozenset[int]

    admin_chat_id: int

    price_rub: int

    payment_qr_number: str

    payment_qr_valid_days: int

    operator_name: str

    privacy_policy_url: str

    consent_version: str

    db_path: Path

    qr_filename: str

    proxy_url: str = field(
        default="",
        repr=False,
    )

    @property
    def qr_path(self) -> Path:
        """Возвращает абсолютный путь к QR-коду."""

        return resolve_project_path(
            self.qr_filename,
            variable_name="QR_FILENAME",
        )


def load_settings() -> Settings:
    """Загружает настройки из локального .env."""

    env_path = BASE_DIR / ".env"

    load_dotenv(
        dotenv_path=env_path,
        override=False,
    )

    bot_token = _required("BOT_TOKEN")

    admin_ids = _parse_admin_ids(
        _required("ADMIN_IDS")
    )

    admin_chat_id = _parse_integer(
        "ADMIN_CHAT_ID",
        _required("ADMIN_CHAT_ID"),
    )

    if admin_chat_id == 0:
        raise RuntimeError(
            "ADMIN_CHAT_ID не может быть равен нулю"
        )

    price_raw = (
        os.getenv("PRICE_RUB", "500").strip() or "500"
    )

    price_rub = _parse_integer(
        "PRICE_RUB",
        price_raw,
    )

    if not 1 <= price_rub <= 1_000_000:
        raise RuntimeError(
            "PRICE_RUB должна быть от 1 до 1000000"
        )

    qr_number = os.getenv(
        "PAYMENT_QR_NUMBER",
        "",
    ).strip()

    if (
        len(qr_number) > 32
        or (
            qr_number
            and not qr_number.isdigit()
        )
    ):
        raise RuntimeError(
            "PAYMENT_QR_NUMBER должен содержать только цифры"
        )

    qr_days_raw = (
        os.getenv("PAYMENT_QR_VALID_DAYS", "90").strip() or "90"
    )

    qr_valid_days = _parse_integer(
        "PAYMENT_QR_VALID_DAYS",
        qr_days_raw,
    )

    if not 1 <= qr_valid_days <= 3650:
        raise RuntimeError(
            "PAYMENT_QR_VALID_DAYS должен быть от 1 до 3650"
        )

    operator_name = _required("OPERATOR_NAME")

    if len(operator_name) > 200:
        raise RuntimeError(
            "OPERATOR_NAME не должен превышать 200 символов"
        )

    if any(
        ord(character) < 32
        for character in operator_name
    ):
        raise RuntimeError(
            "OPERATOR_NAME содержит управляющие символы"
        )

    privacy_policy_url = _validate_https_url(
        _required("PRIVACY_POLICY_URL"),
        variable_name="PRIVACY_POLICY_URL",
    )

    consent_version = (
        os.getenv("CONSENT_VERSION", "").strip() or "1"
    )

    if len(consent_version) > 50:
        raise RuntimeError(
            "CONSENT_VERSION не должен превышать 50 символов"
        )

    db_path = resolve_project_path(
        os.getenv(
            "DB_PATH",
            "data/bot.sqlite3",
        ).strip() or "data/bot.sqlite3",
        variable_name="DB_PATH",
    )

    qr_path = resolve_project_path(
        os.getenv(
            "QR_FILENAME",
            "assets/payment_qr.jpg",
        ).strip() or "assets/payment_qr.jpg",
        variable_name="QR_FILENAME",
    )

    if qr_path.suffix.lower() not in {
        ".jpg",
        ".jpeg",
        ".png",
    }:
        raise RuntimeError(
            "QR_FILENAME должен иметь расширение JPG, JPEG или PNG"
        )

    if db_path == qr_path:
        raise RuntimeError(
            "DB_PATH и QR_FILENAME не должны указывать на один файл"
        )

    if db_path.exists() and db_path.is_dir():
        raise RuntimeError(
            "DB_PATH должен указывать на файл"
        )

    if qr_path.exists() and qr_path.is_dir():
        raise RuntimeError(
            "QR_FILENAME должен указывать на файл"
        )

    qr_filename = qr_path.relative_to(
        BASE_DIR
    ).as_posix()

    proxy_url = _validate_proxy_url(
        os.getenv("TELEGRAM_PROXY_URL", "").strip()
    )

    return Settings(
        bot_token=bot_token,
        admin_ids=admin_ids,
        admin_chat_id=admin_chat_id,
        price_rub=price_rub,
        payment_qr_number=qr_number,
        payment_qr_valid_days=qr_valid_days,
        operator_name=operator_name,
        privacy_policy_url=privacy_policy_url,
        consent_version=consent_version,
        db_path=db_path,
        qr_filename=qr_filename,
        proxy_url=proxy_url,
    )