"""Перевод отказов базы в ответы API.

База сообщает о бизнес-отказах кодом SQLSTATE: бизнес-функции — собственными
кодами U0001…U0010, нарушения целостности — стандартными. Приложение не повторяет
эти проверки: оно переводит код в статус HTTP и понятное сообщение.
"""

from sqlalchemy.exc import DBAPIError

CONFLICT = 409
INVALID = 422


class DomainError(Exception):
    """Отказ, который приложение возвращает клиенту как есть."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def not_found(message: str) -> DomainError:
    return DomainError(404, "not_found", message)


class InvalidInput(Exception):
    """Запрос не прошёл проверку связей полей.

    errors — в формате pydantic ValidationError; API отдаёт их как стандартный 422,
    а веб-формы показывает у полей.
    """

    def __init__(self, errors: list[dict]) -> None:
        super().__init__("Запрос не прошёл проверку")
        self.errors = errors


# SQLSTATE → (статус HTTP, код в теле ответа). Сообщение берём у базы: оно называет
# тариф, бронь и причину. U0009 (данные рассогласованы) сюда не входит: это ошибка
# сервера, а не запроса клиента, и она остаётся исключением с ответом 500.
BUSINESS = {
    "U0001": (CONFLICT, "seats_unavailable"),
    "U0002": (INVALID, "discount_not_applicable"),
    "U0003": (CONFLICT, "booking_not_pending"),
    "U0004": (CONFLICT, "booking_already_cancelled"),
    "U0005": (CONFLICT, "fare_non_refundable"),
    "U0006": (INVALID, "malformed_booking"),
    "U0008": (INVALID, "seat_not_in_cabin"),
    "U0010": (CONFLICT, "flight_departed"),
    "P0002": (404, "not_found"),
}

# Ограничения, чьё имя говорит клиенту больше, чем общий код нарушения.
CONSTRAINTS = {
    "tickets_active_seat_uq": (CONFLICT, "seat_taken", "Место уже занято действующим билетом"),
    "flights_aircraft_no_overlap_ex": (
        CONFLICT,
        "aircraft_busy",
        "Самолёт уже назначен на пересекающийся по времени рейс",
    ),
    "flights_flight_number_departure_time_uq": (
        CONFLICT,
        "already_exists",
        "Рейс с таким номером и временем вылета уже существует",
    ),
    "flight_fares_flight_id_template_id_uq": (
        CONFLICT,
        "already_exists",
        "Тариф этого шаблона у рейса уже есть",
    ),
    "airports_iata_code_uq": (
        CONFLICT,
        "already_exists",
        "Аэропорт с таким кодом ИАТА уже существует",
    ),
    "aircraft_registration_number_uq": (
        CONFLICT,
        "already_exists",
        "Самолёт с таким бортовым номером уже существует",
    ),
    "service_classes_name_uq": (
        CONFLICT,
        "already_exists",
        "Класс обслуживания с таким названием уже существует",
    ),
    "ticket_templates_service_class_id_template_name_uq": (
        CONFLICT,
        "already_exists",
        "Шаблон тарифа с таким названием в этом классе уже существует",
    ),
}

INTEGRITY = {
    "23502": (INVALID, "invalid_value"),  # NOT NULL
    "23505": (CONFLICT, "already_exists"),  # уникальность
    "23514": (INVALID, "invalid_value"),  # CHECK
    "23P01": (CONFLICT, "conflict"),  # exclusion
    "40001": (CONFLICT, "retry"),  # ошибка сериализации
    "40P01": (CONFLICT, "retry"),  # взаимоблокировка
    "55P03": (503, "busy"),  # блокировка не получена за lock_timeout
}


def translate(error: DBAPIError) -> DomainError | None:
    """Отказ базы → DomainError; None, если код не описан (ошибка сервера)."""
    sqlstate = error.orig.sqlstate
    if sqlstate is None:
        return None
    diagnostic = error.orig.diag
    name = diagnostic.constraint_name

    if sqlstate == "23503":  # внешний ключ: нет родителя либо удаляют то, на что ссылаются
        if "update or delete on table" in diagnostic.message_primary:
            return DomainError(
                CONFLICT, "in_use", "На эту запись ссылаются другие: удалите сначала их"
            )
        return DomainError(INVALID, "related_not_found", f"Связанная запись не найдена ({name})")

    if sqlstate in BUSINESS:
        status_code, code = BUSINESS[sqlstate]
        return DomainError(status_code, code, diagnostic.message_primary)
    if name in CONSTRAINTS:
        return DomainError(*CONSTRAINTS[name])
    if sqlstate in INTEGRITY:
        status_code, code = INTEGRITY[sqlstate]
        return DomainError(
            status_code, code, f"Запрос отклонён ограничением базы ({name or sqlstate})"
        )
    return None
