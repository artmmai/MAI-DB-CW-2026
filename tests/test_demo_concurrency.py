"""Демонстрационный скрипт: воспроизводит ли он те же исходы, что и тесты гонок."""

from app.settings import Settings
from scripts.demo_concurrency import Outcome, run


def codes(outcomes: tuple[Outcome, Outcome]) -> list[str | None]:
    return [outcome.sqlstate for outcome in outcomes]


def test_demo_reproduces_every_race(mig_engine, app_settings: Settings, db_name: str):
    lines: list[str] = []
    url = app_settings.model_copy(update={"db_name": db_name}).db_url

    report = run(mig_engine, url, lines.append)

    assert report.naive_sold == 2  # 1а: без блокировок одно место продано дважды
    assert codes(report.last_seat_committed) == [None, "U0001"]
    assert codes(report.last_seat_rolled_back) == [None, None]
    assert [outcome.committed for outcome in report.last_seat_rolled_back] == [False, True]
    assert report.naive_same_seat == 2  # 2а: без уникального индекса — два билета на место
    assert codes(report.same_seat) == [None, "23505"]
    assert set(codes(report.naive_deadlock)) == {None, "40P01"}
    assert codes(report.ordered_seats) == [None, "23505"]
    assert lines[0].startswith("PostgreSQL")  # сценарий поясняет каждый шаг
