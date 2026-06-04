"""
Универсальные SQL-конструкции для работы с обеими БД (SQLite и PostgreSQL).

SQLite использует strftime() и julianday(), PostgreSQL — EXTRACT() и интервалы.
Эти хелперы абстрагируют различия — код в endpoints не меняется при смене БД.

Использование:
    from app.sql_helpers import hour_of, dow_of, date_trunc_month, week_start_of, days_diff

    select(hour_of(Violation.survey_date), func.count())
"""
from sqlalchemy import func, cast, Integer, Date, text
from sqlalchemy.sql.elements import ColumnElement

from app.database import is_postgres


def hour_of(column: ColumnElement) -> ColumnElement:
    """Час из datetime (0–23)."""
    if is_postgres():
        return cast(func.extract("hour", column), Integer)
    return cast(func.strftime("%H", column), Integer)


def dow_of(column: ColumnElement) -> ColumnElement:
    """
    День недели из datetime (0=воскресенье, 6=суббота в обоих движках).
    Нормализация в Пн=0 делается на уровне Python после извлечения значения.
    """
    if is_postgres():
        # extract(dow) в Postgres: 0=Sunday, 6=Saturday (как и SQLite)
        return cast(func.extract("dow", column), Integer)
    return cast(func.strftime("%w", column), Integer)


def date_trunc_month(column: ColumnElement) -> ColumnElement:
    """Округление даты к началу месяца (YYYY-MM-01)."""
    if is_postgres():
        # date_trunc возвращает timestamp, кастуем к Date чтобы JSON-сериализация работала единообразно
        return cast(func.date_trunc("month", column), Date)
    return func.strftime("%Y-%m-01", column)


def date_trunc_week(column: ColumnElement) -> ColumnElement:
    """Округление к началу недели (понедельник)."""
    if is_postgres():
        # date_trunc('week', ...) в Postgres даёт понедельник
        return cast(func.date_trunc("week", column), Date)
    # SQLite: date(survey_date, 'weekday 0', '-6 days') — понедельник этой недели
    return func.date(column, "weekday 0", "-6 days")


def date_trunc_day(column: ColumnElement) -> ColumnElement:
    """Округление к дате (без времени)."""
    if is_postgres():
        return cast(func.date_trunc("day", column), Date)
    return func.date(column)


def days_between(date1: ColumnElement, date2: ColumnElement) -> ColumnElement:
    """
    Разница между двумя датами в днях (date1 - date2).
    Возвращает целое число.
    """
    if is_postgres():
        # extract(epoch from interval) / 86400 = дней
        return cast(
            func.extract("epoch", date1 - date2) / 86400,
            Integer,
        )
    return cast(func.julianday(date1) - func.julianday(date2), Integer)


def now() -> ColumnElement:
    """Текущее время. CURRENT_TIMESTAMP работает в обоих движках но возвращает разный тип."""
    if is_postgres():
        return func.now()
    return func.current_timestamp()


# ════════════════════════════════════════════════════════════════
# RAW SQL helpers — для использования внутри строк передаваемых в text()
# Многие endpoints используют сырой SQL для скорости и сложности —
# эти функции возвращают готовые SQL-фрагменты под текущий диалект.
# ════════════════════════════════════════════════════════════════

def sql_hour(column_name: str = "survey_date") -> str:
    """SQL-фрагмент для извлечения часа (0-23)."""
    if is_postgres():
        return f"CAST(EXTRACT(HOUR FROM {column_name}) AS INTEGER)"
    return f"CAST(strftime('%H', {column_name}) AS INTEGER)"


def sql_dow(column_name: str = "survey_date") -> str:
    """SQL-фрагмент: день недели в обоих БД 0=воскресенье...6=суббота."""
    if is_postgres():
        return f"CAST(EXTRACT(DOW FROM {column_name}) AS INTEGER)"
    return f"CAST(strftime('%w', {column_name}) AS INTEGER)"


def sql_dow_monday0(column_name: str = "survey_date") -> str:
    """SQL-фрагмент: день недели с Пн=0, Вс=6."""
    return f"(({sql_dow(column_name)} + 6) % 7)"


def sql_month_start(column_name: str = "survey_date") -> str:
    """SQL-фрагмент для округления к началу месяца (YYYY-MM-01)."""
    if is_postgres():
        return f"to_char(date_trunc('month', {column_name}), 'YYYY-MM-01')"
    return f"strftime('%Y-%m-01', {column_name})"


def sql_year_month(column_name: str = "survey_date") -> str:
    """SQL-фрагмент 'YYYY-MM' (без дня)."""
    if is_postgres():
        return f"to_char({column_name}, 'YYYY-MM')"
    return f"strftime('%Y-%m', {column_name})"


def sql_week_start(column_name: str = "survey_date") -> str:
    """SQL-фрагмент: начало недели (понедельник, как ISO дата)."""
    if is_postgres():
        return f"date_trunc('week', {column_name})::date"
    return f"date({column_name}, 'weekday 0', '-6 days')"


def sql_date_minus_days(date_col: str, days: int) -> str:
    """SQL: дата минус N дней."""
    if is_postgres():
        return f"({date_col} - INTERVAL '{days} days')"
    return f"date({date_col}, '-{days} days')"


def sql_date_plus_days(date_col: str, days: int) -> str:
    """SQL: дата плюс N дней."""
    if is_postgres():
        return f"({date_col} + INTERVAL '{days} days')"
    return f"date({date_col}, '+{days} days')"


def count_if(condition: ColumnElement) -> ColumnElement:
    """
    Условный подсчёт строк, переносимый между SQLite и PostgreSQL.

    Заменяет SQLite-специфичный sum(iif(cond, 1, 0)) на стандартный
    SQL-эквивалент count(CASE WHEN cond THEN 1 END), который работает
    в обоих движках одинаково.

    Использование:
        select(count_if(Violation.norm_status == "closed").label("closed"))
    """
    from sqlalchemy import case
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)
