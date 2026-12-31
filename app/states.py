"""Состояния пользовательских и административных сценариев."""

from aiogram.fsm.state import State, StatesGroup


class Registration(StatesGroup):
    """Первичная регистрация покупателя."""

    consent = State()
    last_name = State()
    first_name = State()
    patronymic = State()
    phone = State()
    email = State()


class OrderFlow(StatesGroup):
    """Оформление заказов и отправка чеков."""

    waiting_ticket_count = State()
    waiting_participant_type = State()
    waiting_last_name = State()
    waiting_first_name = State()
    waiting_patronymic = State()
    waiting_confirmation = State()
    waiting_receipt = State()


class AdminUpload(StatesGroup):
    """Состояния загрузки административных файлов."""

    waiting_qr = State()