"""FSM-состояния пользовательских и административных сценариев."""

from aiogram.fsm.state import State, StatesGroup


class Registration(StatesGroup):
    """Сбор данных для оформления заявки."""

    last_name = State()

    first_name = State()

    email = State()

    consent = State()


class AdminUpload(StatesGroup):
    """Состояния загрузки административных файлов."""

    waiting_qr = State()