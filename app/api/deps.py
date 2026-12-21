"""Зависимости FastAPI."""

from functools import cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine

from app.db.session import make_engine


@cache
def get_engine() -> Engine:
    """Движок прикладной роли — один на процесс. Тесты подменяют его зависимостью."""
    return make_engine()


EngineDep = Annotated[Engine, Depends(get_engine)]
