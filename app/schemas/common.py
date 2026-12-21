"""Общие схемы: страница списка и производные схемы «с ключом» и «частичного обновления»."""

from copy import copy

from pydantic import BaseModel, ConfigDict, create_model


class Input(BaseModel):
    """Базовая схема запроса: неизвестные поля запрещены, пробелы по краям срезаются."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Page[T](BaseModel):
    """Страница списка: элементы, общее число и параметры страницы."""

    items: list[T]
    total: int
    page: int
    limit: int


class ErrorResponse(BaseModel):
    """Тело ответа при отказе: машинный код и сообщение для человека."""

    code: str
    detail: str


def with_id(schema: type[BaseModel], id_name: str) -> type[BaseModel]:
    """Схема ответа: данные записи и её суррогатный ключ."""
    return create_model(f"{schema.__name__}Out", __base__=schema, **{id_name: (int, ...)})


def partial(schema: type[BaseModel]) -> type[BaseModel]:
    """Схема частичного обновления: каждое поле необязательно, ограничения прежние."""
    fields = {}
    for name, field in schema.model_fields.items():
        optional = copy(field)
        optional.default = None
        fields[name] = (field.annotation | None, optional)
    return create_model(f"{schema.__name__}Update", __config__=schema.model_config, **fields)
