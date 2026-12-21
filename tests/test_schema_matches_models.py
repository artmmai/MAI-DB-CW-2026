"""Модели SQLAlchemy и миграции описывают одну и ту же схему."""

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext

from app.db.models import Base

# Комментарии к таблицам и столбцам живут только в миграциях (SQL): модели их
# не повторяют, иначе один текст пришлось бы править в двух местах.
COMMENT_OPS = {
    "add_table_comment",
    "remove_table_comment",
    "modify_comment",
    "add_column_comment",
    "remove_column_comment",
}


def structural_diffs(diffs: list) -> list:
    """Расхождения без операций с комментариями."""
    kept = []
    for diff in diffs:
        operations = diff if isinstance(diff, list) else [diff]
        operations = [
            operation
            for operation in operations
            if not (isinstance(operation, tuple) and operation[0] in COMMENT_OPS)
        ]
        if operations:
            kept.append(operations)
    return kept


def test_models_match_database(mig_engine):
    """Типы, ключи, индексы и значения по умолчанию в базе совпадают с моделями."""
    with mig_engine.connect() as connection:
        context = MigrationContext.configure(
            connection,
            opts={
                "target_metadata": Base.metadata,
                "compare_type": True,
                "compare_server_default": True,
                "include_object": lambda obj, name, type_, reflected, compare_to: not (
                    type_ == "table" and name == "alembic_version"
                ),
            },
        )
        diffs = compare_metadata(context, Base.metadata)

    assert structural_diffs(diffs) == []
