"""Как база называет значения и столбцы — и как они звучат в интерфейсе.

Статусы и типы хранятся словарными кодами (pending, percent): в таблицах и формах
они не должны показываться подряд с русским текстом.
"""

from app.db import models

LABELS = {
    "pending": "ожидает",
    "paid": "оплачено",
    "cancelled": "отменено",
    "reserved": "зарезервировано",
    "issued": "выдано",
    "refunded": "возвращено",
    "succeeded": "успешно",
    "card": "карта",
    "sbp": "СБП",
    "percent": "процент",
    "fixed": "сумма",
    "INSERT": "создание",
    "UPDATE": "изменение",
    # Строки журнала: с записью какой таблицы произошло действие
    "bookings": "бронь",
    "tickets": "билет",
    "payments": "платёж",
}

# Цвет статуса в интерфейсе: норма, требует внимания, уже не действует.
KINDS = {
    "pending": "wait",
    "reserved": "wait",
    "paid": "ok",
    "issued": "ok",
    "succeeded": "ok",
    "cancelled": "off",
    "refunded": "off",
}

COLUMNS = {
    "flight_id": "Рейс №",
    "flight_number": "Номер рейса",
    "departure_iata": "Вылет",
    "arrival_iata": "Прилёт",
    "departure_time": "Время вылета",
    "arrival_time": "Время прилёта",
    "flight_fare_id": "Тариф №",
    "service_class": "Класс",
    "service_class_id": "Класс №",
    "template_id": "Шаблон №",
    "template_name": "Шаблон тарифа",
    "price": "Цена",
    "available_seats": "Осталось мест",
    "seats_available": "Осталось мест с ней",
    "capacity": "Мест в самолёте",
    "seats_taken": "Занято",
    "load_factor": "Загрузка, %",
    "month": "Месяц",
    "route_rank": "Место",
    "tickets_sold": "Продано билетов",
    "flights": "Перелётов",
    "revenue": "Выручка",
    "prev_revenue": "Выручка прошлого месяца",
    "revenue_change_pct": "К прошлому месяцу, %",
    "revenue_share": "Доля выручки, %",
    "tickets_share": "Доля билетов, %",
    "avg_ticket_price": "Средний чек",
    "running_total": "Нарастающим итогом",
    "dep_date": "Дата вылета",
    "booking_code": "Код брони",
    "booking_status": "Бронь",
    "created_at": "Создана",
    "ticket_count": "Билетов",
    "total_amount": "Сумма",
    "flight_numbers": "Рейсы",
    "payment_status": "Платёж",
    "first_name": "Имя",
    "last_name": "Фамилия",
    "passport_number": "Паспорт",
    "total_spent": "Потрачено",
    "seat_number": "Место",
    "ticket_status": "Билет",
    "discount_id": "Скидка №",
    "discount_amount": "Скидка",
    "discount_type": "Тип скидки",
    "discount_value": "Размер",
    "name": "Название",
    "linked_fares": "Привязана к тарифам",
    "price_history_id": "Запись №",
    "changed_at": "Изменена",
    "previous_price": "Прежняя цена",
    "price_change": "Изменение цены",
    "change_percent": "Изменение, %",
    "airport_id": "№",
    "iata_code": "Код",
    "city": "Город",
    "aircraft_id": "№",
    "model": "Модель",
    "registration_number": "Бортовой номер",
    "description": "Описание",
    "baggage_kg": "Багаж, кг",
    "refundable": "Возвратный",
    "changeable": "Обмен",
    "start_date": "Действует с",
    "end_date": "Действует до",
}

# Какие столбцы показывать как деньги, а какие — как проценты: отчёты присылают
# деньги строками, и вид значения узнаётся только по имени столбца.
MONEY = frozenset(
    {
        "price",
        "previous_price",
        "price_change",
        "total_amount",
        "revenue",
        "prev_revenue",
        "running_total",
        "avg_ticket_price",
        "total_spent",
        "discount_amount",
    }
)
PERCENT = frozenset(
    {"load_factor", "revenue_change_pct", "revenue_share", "tickets_share", "change_percent"}
)

# Справочники — в порядке, привычном для чтения: от аэропортов к скидкам.
CATALOGS = (
    (models.Airport.__table__, "Аэропорты"),
    (models.Aircraft.__table__, "Самолёты"),
    (models.ServiceClass.__table__, "Классы обслуживания"),
    (models.TicketTemplate.__table__, "Шаблоны тарифов"),
    (models.Discount.__table__, "Скидки"),
)
