"""Контракт API: файл docs/openapi.json не разошёлся с приложением."""

import json
from pathlib import Path

from app.main import app

CONTRACT = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"


def test_contract_file_matches_the_application():
    """Изменились роутеры или схемы — выполни `python -m app.cli openapi`."""
    assert json.loads(CONTRACT.read_text(encoding="utf-8")) == app.openapi()
