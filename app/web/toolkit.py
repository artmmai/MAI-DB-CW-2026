"""Инструменты страниц: шаблоны, сообщение после перенаправления, разбор форм.

Формы отправляются POST, а в ответ приходит перенаправление (POST → Redirect → GET):
обновление страницы не повторяет действие. Сообщение о результате живёт в одноразовом
cookie до следующей страницы. Отказ показывается на самой форме — с введёнными данными.
"""

import base64
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ValidationError

from app.db.errors import DomainError, InvalidInput
from app.web.labels import COLUMNS, KINDS, LABELS, MONEY, PERCENT

FLASH = "flash"  # cookie с одноразовым сообщением: живёт одну минуту
MOSCOW = timezone(timedelta(hours=3))  # московское время: перехода на летнее нет
templates = Jinja2Templates(directory=Path(__file__).resolve().parents[1] / "templates")


def money(value) -> str:
    """Сумма в рублях: «5 000 ₽» или «4 500,50 ₽». Из базы деньги приходят строками или Decimal."""
    if value is None:
        return "—"
    rubles, kopecks = f"{Decimal(str(value)):,.2f}".replace(",", " ").split(".")
    return f"{rubles} ₽" if kopecks == "00" else f"{rubles},{kopecks} ₽"


def when(value: datetime | None) -> str:
    """Дата и время по Москве: «13.12.2026 14:30»."""
    return "—" if value is None else value.astimezone(MOSCOW).strftime("%d.%m.%Y %H:%M")


def day(value) -> str:
    """Дата в виде, которого ждёт поле input[type=date]: «2026-12-13»."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.astimezone(MOSCOW).date().isoformat()
    return value.isoformat() if isinstance(value, date) else str(value)


def kind(value) -> str:
    """Цвет статуса в интерфейсе: ok, wait или off."""
    return KINDS.get(str(value), "")


def cell(value, column: str, row: dict | None = None) -> str:
    """Значение в таблице: деньги, проценты, время и словарные коды — в привычном виде."""
    if value is None:
        return "—"
    if isinstance(value, datetime):
        return when(value)
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, bool):
        return "да" if value else "нет"
    if column == "discount_value" and row is not None:
        return f"{value} %" if row.get("discount_type") == "percent" else money(value)
    if column in MONEY:
        return money(value)
    if column in PERCENT:
        return f"{value} %"
    return LABELS.get(str(value), str(value))


class Form:
    """Поля формы или адресной строки: у одного имени может быть несколько значений."""

    def __init__(self, pairs: list[tuple[str, str]]) -> None:
        self.pairs = pairs

    def get(self, name: str, default: str | None = None) -> str | None:
        return next((value for key, value in self.pairs if key == name), default)

    def getlist(self, name: str) -> list[str]:
        """Все значения имени — в порядке отправки: так собираются строки таблицы."""
        return [value for key, value in self.pairs if key == name]

    def values(self) -> dict[str, str]:
        """По одному значению на имя. Пустые отбрасываются: пустое необязательное
        поле — это «не задано», а не пустая строка."""
        return {name: value for name, value in self.pairs if value != ""}


def page(request: Request, template: str, status_code: int = 200, **context) -> HTMLResponse:
    """Страница. Если перед ней было перенаправление с сообщением — показывает его один раз."""
    flash = request.cookies.get(FLASH)
    response = templates.TemplateResponse(
        request=request,
        name=template,
        context={"flash": _unbox(flash) if flash else None, **context},
        status_code=status_code,
    )
    if flash:
        response.delete_cookie(FLASH)
    return response


def redirected(message: str, url: str) -> RedirectResponse:
    """Перенаправление после POST с сообщением: обновление страницы его не повторит."""
    response = RedirectResponse(url, status.HTTP_303_SEE_OTHER)
    response.set_cookie(FLASH, _box(message), max_age=60, httponly=True, samesite="lax")
    return response


async def submitted(request: Request) -> Form:
    """Поля отправленной формы. Обычная форма (без enctype) шлёт тело в виде
    application/x-www-form-urlencoded — его разбирает стандартная функция Python,
    и отдельная библиотека для форм не нужна."""
    return Form(parse_qsl((await request.body()).decode("utf-8"), keep_blank_values=True))


def query(request: Request) -> dict[str, str]:
    """Параметры адресной строки — по тем же правилам, что и поля формы."""
    return Form(request.query_params.multi_items()).values()


def validated(model: type[BaseModel], data: dict) -> tuple[BaseModel | None, dict[str, str]]:
    """Проверяет данные схемой: либо модель без ошибок, либо None и ошибки по полям."""
    try:
        return model.model_validate(data), {}
    except ValidationError as error:
        return None, phrases(error.errors())


def phrases(errors: list[dict]) -> dict[str, str]:
    """Ошибки проверки по-русски: адрес поля (путь через точку) → фраза."""
    found = {}
    for item in errors:
        # Тело или query — это адрес в API; на форме у поля есть только собственное имя.
        path = [str(part) for part in item["loc"] if part not in ("body", "query")]
        found[".".join(path)] = phrase(item)
    return found


def refused(error: DomainError | InvalidInput) -> tuple[str, int, dict[str, str]]:
    """Отказ сервиса для страницы: сообщение, статус HTTP и ошибки полей."""
    if isinstance(error, InvalidInput):
        return "Проверьте поля формы", status.HTTP_422_UNPROCESSABLE_CONTENT, phrases(error.errors)
    return error.message, error.status_code, {}


PHRASES = {
    "missing": "Заполните это поле",
    "int_parsing": "Ожидается целое число",
    "decimal_parsing": "Ожидается число",
    "date_parsing": "Ожидается дата",
    "datetime_parsing": "Ожидается дата и время",
    "literal_error": "Выберите значение из списка",
    "extra_forbidden": "Неизвестное поле",
}


def phrase(item: dict) -> str:
    """Фраза для поля: сообщения наших проверок уже по-русски, типовые — переводим."""
    if item["type"] == "string_pattern_mismatch" and item["loc"][-1:] == ("passport_number",):
        return "Введите серию и номер паспорта без пробелов — 10 цифр"
    if item["type"] == "value_error":
        return item["msg"].removeprefix("Value error, ")
    return PHRASES.get(item["type"], "Недопустимое значение")


def _box(message: str) -> str:
    return base64.urlsafe_b64encode(message.encode()).decode()


def _unbox(cookie: str) -> str:
    return base64.urlsafe_b64decode(cookie).decode()


templates.env.filters.update(money=money, when=when, day=day, kind=kind)
templates.env.globals.update(
    cell=cell,
    column=lambda name: COLUMNS.get(name, name),
    label=lambda value: LABELS.get(str(value), str(value)),
)
