"""Генератор электронных билетов в PNG и PDF.

Угольный фон, известняковая типографика, красные акценты,
деликатные потёртости и контрастный QR-код.
"""

from __future__ import annotations

import io
import os
import random
import re
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

import qrcode
from PIL import Image, ImageDraw, ImageFont
from qrcode.constants import ERROR_CORRECT_Q
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


WIDTH, HEIGHT = 1200, 2100
PAGE_WIDTH_MM, PAGE_HEIGHT_MM = 100, 175

COAL = (13, 13, 13)
STONE = (200, 195, 184)
STONE_DIM = (137, 133, 125)
RED = (217, 43, 43)
WHITE = (255, 255, 255)
INK = (13, 13, 13)
MUTED = (151, 148, 140)

FONT_ENV = "TICKET_FONT_PATH"
FONT_BOLD_ENV = "TICKET_FONT_BOLD_PATH"

_FONT_PATHS: tuple[Path, Path] | None = None
_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _font_pairs() -> list[tuple[Path, Path]]:
    """Возвращает пары локальных TTF: обычный и полужирный."""

    root = _project_root()
    pairs: list[tuple[Path, Path]] = []

    regular_env = os.getenv(FONT_ENV, "").strip()
    bold_env = os.getenv(FONT_BOLD_ENV, "").strip()

    if regular_env:
        regular = Path(regular_env).expanduser()
        bold = Path(bold_env).expanduser() if bold_env else regular

        if not regular.is_absolute():
            regular = root / regular

        if not bold.is_absolute():
            bold = root / bold

        pairs.append((regular, bold))

    local = root / "assets" / "fonts"

    pairs.extend([
        (
            local / "DejaVuSans.ttf",
            local / "DejaVuSans-Bold.ttf",
        ),
        (
            local / "NotoSans-Regular.ttf",
            local / "NotoSans-Bold.ttf",
        ),
    ])

    windows = Path(
        os.environ.get("WINDIR", r"C:\Windows")
    ) / "Fonts"

    pairs.extend([
        (
            windows / "segoeui.ttf",
            windows / "segoeuib.ttf",
        ),
        (
            windows / "arial.ttf",
            windows / "arialbd.ttf",
        ),
        (
            windows / "calibri.ttf",
            windows / "calibrib.ttf",
        ),
    ])

    pairs.extend([
        (
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ),
        (
            Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"),
            Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
        ),
    ])

    return pairs


def _get_font_paths() -> tuple[Path, Path]:
    """Подключает локальные TTF с кириллицей и знаком рубля."""

    global _FONT_PATHS

    if _FONT_PATHS is not None:
        return _FONT_PATHS

    for regular, bold in _font_pairs():
        if not regular.is_file() or not bold.is_file():
            continue

        try:
            regular_test = ImageFont.truetype(str(regular), 28)
            bold_test = ImageFont.truetype(str(bold), 28)

            for font in (regular_test, bold_test):
                for char in "АЯЁ₽":
                    if font.getmask(char).getbbox() is None:
                        raise ValueError(
                            "В TTF отсутствует обязательный символ"
                        )

        except (OSError, ValueError):
            continue

        _FONT_PATHS = (regular, bold)
        return _FONT_PATHS

    raise RuntimeError(
        "Не найден TTF со знаками кириллицы и ₽. "
        "Укажите TICKET_FONT_PATH и TICKET_FONT_BOLD_PATH в .env "
        "или установите DejaVu Sans в assets/fonts/."
    )


def _font(
    size: int,
    bold: bool = False,
) -> ImageFont.FreeTypeFont:
    regular, bold_path = _get_font_paths()

    path = bold_path if bold else regular
    key = (str(path), size)

    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(
            str(path),
            size,
        )

    return _FONT_CACHE[key]


def _width(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
) -> int:
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0]


def _wrap(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    max_lines: int,
) -> list[str]:
    words = str(text).split()

    if not words:
        return [""]

    lines: list[str] = []
    line = words[0]

    for word in words[1:]:
        candidate = f"{line} {word}"

        if _width(draw, candidate, font) <= max_width:
            line = candidate
        else:
            lines.append(line)
            line = word

    lines.append(line)

    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]

        while last and _width(draw, last + "…", font) > max_width:
            last = last[:-1]

        lines[-1] = last.rstrip() + "…"

    return lines


def _paragraph(
    draw: ImageDraw.ImageDraw,
    text: str,
    x: int,
    y: int,
    font: ImageFont.FreeTypeFont,
    color: tuple[int, int, int],
    width: int,
    *,
    gap: int = 8,
    max_lines: int = 3,
) -> int:
    for line in _wrap(draw, text, font, width, max_lines):
        draw.text(
            (x, y),
            line,
            font=font,
            fill=color,
        )

        box = draw.textbbox(
            (x, y),
            line or "А",
            font=font,
        )

        y += box[3] - box[1] + gap

    return y


def _label(
    draw: ImageDraw.ImageDraw,
    text: str,
    x: int,
    y: int,
    size: int = 20,
) -> None:
    draw.text(
        (x, y),
        text.upper(),
        font=_font(size, True),
        fill=RED,
    )


def _texture(
    image: Image.Image,
    seed: str,
) -> None:
    """Рисует мелкое плёночное зерно и потёртости по краям."""

    draw = ImageDraw.Draw(image)
    rng = random.Random(seed)

    for _ in range(12500):
        x = rng.randrange(WIDTH)
        y = rng.randrange(HEIGHT)

        shade = rng.choice((18, 19, 20, 21, 22, 23, 24))

        if (
            x < 42
            or x > WIDTH - 42
            or y < 42
            or y > HEIGHT - 42
        ):
            shade += rng.randrange(3, 10)

        draw.point(
            (x, y),
            fill=(shade, shade, shade),
        )

    for _ in range(220):
        side = rng.choice((
            "left",
            "right",
            "top",
            "bottom",
        ))

        length = rng.randrange(5, 42)

        if side == "left":
            x = rng.randrange(0, 48)
            y = rng.randrange(50, HEIGHT - 50)
            end = (
                min(65, x + length),
                y + rng.randrange(-8, 9),
            )

        elif side == "right":
            x = rng.randrange(WIDTH - 48, WIDTH)
            y = rng.randrange(50, HEIGHT - 50)
            end = (
                max(WIDTH - 65, x - length),
                y + rng.randrange(-8, 9),
            )

        elif side == "top":
            x = rng.randrange(50, WIDTH - 50)
            y = rng.randrange(0, 42)
            end = (
                x + rng.randrange(-8, 9),
                y + length,
            )

        else:
            x = rng.randrange(50, WIDTH - 50)
            y = rng.randrange(HEIGHT - 42, HEIGHT)
            end = (
                x + rng.randrange(-8, 9),
                y - length,
            )

        shade = rng.choice((42, 48, 55, 66))

        draw.line(
            (x, y, *end),
            fill=(shade, shade, shade),
            width=1,
        )

    # Неброские трещины известняковой кромки.
    for side in (0, 1):
        x_base = 72 if side == 0 else WIDTH - 72
        direction = 1 if side == 0 else -1

        for _ in range(18):
            y = rng.randrange(100, HEIGHT - 100)

            points = [
                (x_base, y),
                (
                    x_base + direction * rng.randrange(5, 18),
                    y + rng.randrange(8, 24),
                ),
                (
                    x_base + direction * rng.randrange(10, 25),
                    y + rng.randrange(25, 45),
                ),
            ]

            draw.line(
                points,
                fill=(67, 65, 60),
                width=2,
            )


def _qr_image(ticket_code: str) -> Image.Image:
    """QR с уровнем коррекции Q и тихой зоной минимум в четыре модуля."""

    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_Q,
        box_size=12,
        border=4,
    )

    qr.add_data(ticket_code)
    qr.make(fit=True)

    image = qr.make_image(
        fill_color="#0D0D0D",
        back_color="#FFFFFF",
    ).convert("RGB")

    return image.resize(
        (360, 360),
        resample=Image.Resampling.NEAREST,
    )


def _money(value: Any) -> str:
    try:
        amount = int(value)
    except (TypeError, ValueError):
        raise ValueError(
            "У билета отсутствует корректная стоимость"
        ) from None

    if amount <= 0:
        raise ValueError(
            "Стоимость билета должна быть больше нуля"
        )

    return f"{amount:,}".replace(",", " ") + " ₽"


def _config(
    ticket: Mapping[str, Any],
) -> dict[str, str]:
    def get(
        key: str,
        env: str,
        default: str,
    ) -> str:
        return str(
            ticket.get(key)
            or os.getenv(env, "")
            or default
        ).strip()

    operator = get(
        "operator_name",
        "OPERATOR_NAME",
        "",
    )

    policy = get(
        "privacy_policy_url",
        "PRIVACY_POLICY_URL",
        "",
    )

    if not operator:
        raise ValueError(
            "Задайте OPERATOR_NAME в .env: "
            "билет должен содержать оператора персональных данных."
        )

    if not policy:
        raise ValueError(
            "Задайте PRIVACY_POLICY_URL в .env: "
            "билет должен содержать ссылку на политику."
        )

    parsed = urlsplit(policy)

    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError(
            "PRIVACY_POLICY_URL должна быть действительной HTTPS-ссылкой."
        )

    return {
        "event_name": get(
            "event_name",
            "TICKET_EVENT_NAME",
            "МЕРОПРИЯТИЕ УТОЧНЯЕТСЯ",
        ),
        "event_datetime": get(
            "event_datetime",
            "TICKET_EVENT_DATE",
            "ДАТА И ВРЕМЯ УТОЧНЯЮТСЯ",
        ),
        "event_location": get(
            "event_location",
            "TICKET_EVENT_LOCATION",
            "УТОЧНЯЕТСЯ",
        ),
        "entry_rules": get(
            "entry_rules",
            "TICKET_ENTRY_RULES",
            "Предъявите PDF-билет на входе в цифровом "
            "или распечатанном виде. Сохраните файл "
            "до посещения мероприятия.",
        ),
        "support_contact": get(
            "support_contact",
            "TICKET_SUPPORT_CONTACT",
            "По вопросам билета обратитесь "
            "в поддержку через Telegram-бота.",
        ),
        "operator_name": operator,
        "privacy_policy_url": policy,
    }


def _validate(
    ticket: Mapping[str, Any],
) -> dict[str, Any]:
    if not isinstance(ticket, Mapping):
        raise TypeError(
            "Данные билета должны быть словарём"
        )

    code = str(
        ticket.get("ticket_code") or ""
    ).strip().upper()

    if not re.fullmatch(
        r"(?:TKT|TEST)-[A-F0-9]{10}",
        code,
    ):
        raise ValueError(
            "Билет должен иметь выданный уникальный код "
            "формата TKT-XXXXXXXXXX или TEST-XXXXXXXXXX."
        )

    try:
        order_id = int(ticket["order_id"])
        position = int(ticket["position"])
        count = int(
            ticket.get("ticket_count")
            or ticket.get("total_tickets")
            or 0
        )
        amount = int(ticket["amount_rub"])

    except (KeyError, TypeError, ValueError):
        raise ValueError(
            "Для билета нужны order_id, position, "
            "ticket_count и amount_rub."
        ) from None

    if (
        order_id <= 0
        or position <= 0
        or count <= 0
        or amount <= 0
        or position > count
    ):
        raise ValueError(
            "Номера заказа, билета, количество и стоимость "
            "должны быть корректными."
        )

    name = " ".join(
        str(value).strip()
        for value in (
            ticket.get("last_name"),
            ticket.get("first_name"),
            ticket.get("patronymic"),
        )
        if value and str(value).strip()
    )

    if not name:
        raise ValueError(
            "Не указано ФИО участника."
        )

    result = dict(ticket)

    result.update({
        "ticket_code": code,
        "order_id": order_id,
        "position": position,
        "ticket_count": count,
        "amount_rub": amount,
        "full_name": name,
        "is_test": code.startswith("TEST-"),
    })

    return result


def _render(
    ticket: Mapping[str, Any],
) -> tuple[Image.Image, str]:
    data = _validate(ticket)
    cfg = _config(data)

    image = Image.new(
        "RGB",
        (WIDTH, HEIGHT),
        COAL,
    )

    _texture(
        image,
        data["ticket_code"],
    )

    draw = ImageDraw.Draw(image)

    margin = 96
    content = WIDTH - 2 * margin

    # Внешняя рамка.
    draw.rectangle(
        (48, 48, WIDTH - 49, HEIGHT - 49),
        outline=(76, 73, 67),
        width=2,
    )

    draw.line(
        (margin, 95, margin + 170, 95),
        fill=RED,
        width=7,
    )

    draw.text(
        (margin, 125),
        "ЭЛЕКТРОННЫЙ ПРОПУСК / EVENT ENTRY",
        font=_font(23, True),
        fill=STONE_DIM,
    )

    # Заголовок.
    title_end = _paragraph(
        draw,
        "БИЛЕТ НА СОБЫТИЕ",
        margin,
        190,
        _font(66, True),
        STONE,
        content,
        gap=8,
        max_lines=1,
    )

    draw.line(
        (
            margin,
            title_end + 18,
            WIDTH - margin,
            title_end + 18,
        ),
        fill=(88, 83, 75),
        width=2,
    )

    # Статус. TKT создаётся только после подтверждения,
    # TEST — исключительно в тестовом режиме.
    status_y = title_end + 58
    is_test = data["is_test"]

    status = (
        "ТЕСТОВЫЙ / НЕ ДЕЙСТВИТЕЛЕН"
        if is_test
        else "ОПЛАЧЕН / ПРОВЕРЕН"
    )

    status_color = RED if is_test else STONE
    status_outline = RED if is_test else (105, 99, 88)

    draw.rounded_rectangle(
        (
            margin,
            status_y,
            WIDTH - margin,
            status_y + 76,
        ),
        radius=8,
        outline=status_outline,
        width=3,
        fill=(20, 19, 19),
    )

    draw.rectangle(
        (
            margin,
            status_y,
            margin + 10,
            status_y + 76,
        ),
        fill=RED,
    )

    status_font = _font(30, True)

    draw.text(
        (
            (WIDTH - _width(draw, status, status_font)) // 2,
            status_y + 19,
        ),
        status,
        font=status_font,
        fill=status_color,
    )

    # Информация о событии.
    y = status_y + 125

    _label(
        draw,
        "СОБЫТИЕ",
        margin,
        y,
    )

    y = _paragraph(
        draw,
        cfg["event_name"],
        margin,
        y + 34,
        _font(42, True),
        STONE,
        content,
        gap=7,
        max_lines=2,
    )

    date_y = y + 20

    # Дата и площадка.
    draw.rounded_rectangle(
        (
            margin,
            date_y,
            575,
            date_y + 118,
        ),
        radius=7,
        outline=(72, 69, 63),
        width=2,
    )

    draw.rounded_rectangle(
        (
            605,
            date_y,
            WIDTH - margin,
            date_y + 118,
        ),
        radius=7,
        outline=(72, 69, 63),
        width=2,
    )

    _label(
        draw,
        "ДАТА И ВРЕМЯ",
        margin + 22,
        date_y + 17,
        17,
    )

    _paragraph(
        draw,
        cfg["event_datetime"],
        margin + 22,
        date_y + 52,
        _font(25, True),
        STONE,
        425,
        gap=3,
        max_lines=2,
    )

    _label(
        draw,
        "ПЛОЩАДКА",
        627,
        date_y + 17,
        17,
    )

    _paragraph(
        draw,
        cfg["event_location"],
        627,
        date_y + 52,
        _font(25, True),
        STONE,
        410,
        gap=3,
        max_lines=2,
    )

    # Участник.
    participant_y = date_y + 165

    _label(
        draw,
        "БИЛЕТ ВЫДАН НА ИМЯ",
        margin,
        participant_y,
    )

    name_end = _paragraph(
        draw,
        data["full_name"],
        margin,
        participant_y + 39,
        _font(47, True),
        STONE,
        content,
        gap=5,
        max_lines=2,
    )

    # Заказ, билет и стоимость.
    cards_y = name_end + 35
    gap = 18
    card_width = (content - 2 * gap) // 3
    card_height = 142

    cards = [
        ("ЗАКАЗ", f"#{data['order_id']}"),
        (
            "БИЛЕТ",
            f"№ {data['position']} из {data['ticket_count']}",
        ),
        (
            "СТОИМОСТЬ",
            _money(data["amount_rub"]),
        ),
    ]

    for index, (label, value) in enumerate(cards):
        x = margin + index * (card_width + gap)

        draw.rounded_rectangle(
            (
                x,
                cards_y,
                x + card_width,
                cards_y + card_height,
            ),
            radius=7,
            outline=(77, 73, 66),
            width=2,
            fill=(17, 17, 17),
        )

        _label(
            draw,
            label,
            x + 18,
            cards_y + 19,
            16,
        )

        _paragraph(
            draw,
            value,
            x + 18,
            cards_y + 62,
            _font(29 if index != 2 else 27, True),
            STONE,
            card_width - 36,
            gap=4,
            max_lines=2,
        )

    # Светлая панель QR-кода.
    # Четыре модуля тихой зоны заданы параметром border=4.
    qr_y = cards_y + card_height + 55
    panel_x = 690
    panel_size = 410

    draw.rounded_rectangle(
        (
            panel_x,
            qr_y,
            panel_x + panel_size,
            qr_y + 448,
        ),
        radius=12,
        fill=WHITE,
        outline=STONE,
        width=3,
    )

    qr = _qr_image(
        data["ticket_code"],
    )

    image.paste(
        qr,
        (
            panel_x + (panel_size - qr.width) // 2,
            qr_y + 17,
        ),
    )

    qr_label = "QR-КОД БИЛЕТА"
    qr_font = _font(19, True)

    draw.text(
        (
            panel_x + (
                panel_size - _width(draw, qr_label, qr_font)
            ) // 2,
            qr_y + 390,
        ),
        qr_label,
        font=qr_font,
        fill=INK,
    )

    # Уникальный код билета.
    _label(
        draw,
        "УНИКАЛЬНЫЙ КОД",
        margin,
        qr_y + 22,
    )

    code_end = _paragraph(
        draw,
        data["ticket_code"],
        margin,
        qr_y + 68,
        _font(32, True),
        RED,
        540,
        gap=5,
        max_lines=2,
    )

    draw.line(
        (
            margin,
            code_end + 28,
            margin + 500,
            code_end + 28,
        ),
        fill=(87, 82, 74),
        width=2,
    )

    _paragraph(
        draw,
        "Покажите этот QR-код контролёру на входе. "
        "Код содержит уникальный номер билета.",
        margin,
        code_end + 55,
        _font(23),
        STONE,
        510,
        gap=9,
        max_lines=5,
    )

    # Правила прохода и поддержка.
    footer_y = qr_y + 510

    draw.line(
        (
            margin,
            footer_y,
            WIDTH - margin,
            footer_y,
        ),
        fill=(92, 85, 75),
        width=2,
    )

    _label(
        draw,
        "ПРАВИЛА ПРОХОДА",
        margin,
        footer_y + 28,
    )

    rules_end = _paragraph(
        draw,
        cfg["entry_rules"],
        margin,
        footer_y + 65,
        _font(22),
        STONE,
        content,
        gap=7,
        max_lines=3,
    )

    _label(
        draw,
        "ПОДДЕРЖКА",
        margin,
        rules_end + 18,
        17,
    )

    support_end = _paragraph(
        draw,
        cfg["support_contact"],
        margin,
        rules_end + 50,
        _font(20),
        STONE,
        content,
        gap=5,
        max_lines=2,
    )

    # Оператор персональных данных и политика.
    legal_y = support_end + 22

    draw.line(
        (
            margin,
            legal_y,
            WIDTH - margin,
            legal_y,
        ),
        fill=(72, 69, 63),
        width=2,
    )

    operator_end = _paragraph(
        draw,
        f"Оператор персональных данных: {cfg['operator_name']}",
        margin,
        legal_y + 22,
        _font(17),
        MUTED,
        content,
        gap=4,
        max_lines=2,
    )

    _paragraph(
        draw,
        f"Политика обработки персональных данных: "
        f"{cfg['privacy_policy_url']}",
        margin,
        operator_end + 7,
        _font(15),
        STONE_DIM,
        content,
        gap=3,
        max_lines=2,
    )

    return image, cfg["privacy_policy_url"]


def build_ticket_png(
    ticket: Mapping[str, Any],
) -> bytes:
    """Возвращает PNG-билет с разрешением 300 dpi."""

    image, _ = _render(ticket)

    output = io.BytesIO()

    image.save(
        output,
        format="PNG",
        optimize=True,
        dpi=(300, 300),
    )

    return output.getvalue()


def build_ticket_pdf(
    ticket: Mapping[str, Any],
) -> bytes:
    """Возвращает одностраничный PDF-билет."""

    image, policy_url = _render(ticket)

    buffer = io.BytesIO()

    image.save(
        buffer,
        format="PNG",
        optimize=True,
        dpi=(300, 300),
    )

    buffer.seek(0)

    output = io.BytesIO()

    page_width = PAGE_WIDTH_MM * mm
    page_height = PAGE_HEIGHT_MM * mm

    pdf = canvas.Canvas(
        output,
        pagesize=(page_width, page_height),
        pageCompression=1,
    )

    pdf.setTitle(
        f"Электронный билет {ticket.get('ticket_code', '')}"
    )

    pdf.setSubject(
        "Электронный билет на мероприятие"
    )

    pdf.setAuthor(
        str(
            ticket.get("operator_name")
            or os.getenv("OPERATOR_NAME", "Организатор")
        )
    )

    pdf.drawImage(
        ImageReader(buffer),
        0,
        0,
        width=page_width,
        height=page_height,
        preserveAspectRatio=False,
        mask="auto",
    )

    # Ссылка на политику обработки персональных данных в PDF.
    pdf.linkURL(
        policy_url,
        rect=(
            8 * mm,
            18 * mm,
            92 * mm,
            29 * mm,
        ),
        relative=0,
        thickness=0,
    )

    pdf.showPage()
    pdf.save()

    return output.getvalue()


def save_ticket_files(
    ticket: Mapping[str, Any],
    pdf_path: str | Path,
    png_path: str | Path | None = None,
) -> tuple[Path, Path | None]:
    """Сохраняет PDF и, если указан путь, PNG на диск."""

    pdf_target = Path(pdf_path)
    pdf_target.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    pdf_target.write_bytes(
        build_ticket_pdf(ticket)
    )

    png_target = None

    if png_path is not None:
        png_target = Path(png_path)
        png_target.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        png_target.write_bytes(
            build_ticket_png(ticket)
        )

    return pdf_target, png_target