"""Импорт реальных выгрузок ОАТИ (CSV/XLSX, 42 колонки)."""
import io
import logging
import re
from datetime import date, datetime
from typing import Any

import pandas as pd
from sqlalchemy.orm import Session

from app.models import Violation
from app.schemas import (
    normalize_status,
    normalize_violation_type,
    normalize_violation_kind,
    normalize_balance_holder,
    normalize_person_name,
    normalize_org_name,
)
from app.services.geo import (
    load_districts_cache, find_district_id,
    load_raions_cache, find_raion_id,
)

log = logging.getLogger(__name__)


# Маппинг колонок выгрузки → поля модели.
# Ключи — нормализованные имена (lowercase без пунктуации).
COL_MAP = {
    "номер нарушения": "violation_number",
    "номер цафап": "cafap_number",
    "результат обследования": "survey_result",
    "наименование нарушения по екн": "violation_name_ekn",
    "наименование нарушения не екн": "violation_name_other",
    "дата обследования": "survey_date",
    "статус нарушения": "status",
    "структурное подразделение": "department",
    "фио ответственного": "responsible_person",
    "наименование объекта": "object_name",
    "вид объекта": "object_kind",
    "элемент объекта": "object_element",
    "адрес": "address",
    "округ": "okrug_text",
    "район": "raion",
    "id объекта": "object_external_id",
    "unom": "unom",
    "балансодержатель": "balance_holder",
    "заказчик": "customer",
    "подрядчик": "contractor",
    "грбс": "grbs",
    "источник данных": "data_source",
    "вид нарушения": "violation_kind",
    "тип нарушения": "violation_type",
    "статья коап": "koap_article",
    "срок устранения": "fix_deadline",
    "контрольный срок устранения": "control_deadline",
    "критичность": "criticality",
    "дополнительный признак нарушения": "additional_feature",
    "количество контролей устранения оати": "control_count",
    "дата последнего контроля устранения оати": "last_control_date",
    "дата последней отметки об устранении": "last_fix_mark_date",
    "комментарий нарушителя": "violator_comment",
    "рапорт": "report_text",
    "описание нарушения": "description",
    "комментарий": "comment",
    "признак выявления нарушения с помощью камер гис ецхд (скриншот)": "by_camera_eczcd",
    "координаты gps": "_gps",
    "фото нарушения": "photo_violation_url",
    "фото нарушителя об устранении": "photo_fix_url",
    "фото контроля устранения": "photo_control_url",
    "техническое поле (идентификатор нарушения)": "technical_id",
}

# Поля-даты для отдельного парсинга
DATE_FIELDS = {
    "survey_date", "fix_deadline", "control_deadline",
    "last_control_date", "last_fix_mark_date",
}
# Поля-числа
INT_FIELDS = {"control_count"}


def _norm_header(s: Any) -> str:
    """Нормализация заголовка для маппинга."""
    s = str(s or "").strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


def _parse_date(v: Any) -> date | datetime | None:
    """Парсит дату из самых разных форматов."""
    if v is None or (isinstance(v, float) and pd.isna(v)) or v == "":
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) and 25000 < v < 70000:
        try:
            return (datetime(1899, 12, 30) + pd.Timedelta(days=v))
        except Exception:
            return None
    s = str(v).strip()
    for fmt in (
        "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d",
        "%d/%m/%Y", "%Y.%m.%d", "%d-%m-%Y",
    ):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        return pd.to_datetime(s, dayfirst=True).to_pydatetime()
    except Exception:
        return None


def _parse_gps(v: Any) -> tuple[float, float] | None:
    """
    Парсит координаты "55.846558, 37.575321" → (lat, lon).
    Также поддерживает обратный порядок если первое число > 90.
    """
    if v is None or v == "":
        return None
    s = str(v).strip()
    # Числа с точкой или запятой, разделены запятой/пробелом/точкой с запятой
    m = re.findall(r"-?\d+\.?\d*", s.replace(",", ".").replace(";", " "))
    if len(m) < 2:
        # Может быть формат "55,846558, 37,575321" — запятая как разделитель десятичных и пар
        # Пробуем заново
        m2 = re.findall(r"\d+", s)
        if len(m2) >= 4:
            # Склеиваем по парам: первая часть . остальные
            try:
                lat = float(f"{m2[0]}.{m2[1]}")
                lon = float(f"{m2[2]}.{m2[3]}")
                return (lat, lon)
            except (ValueError, IndexError):
                return None
        return None
    try:
        a, b = float(m[0]), float(m[1])
        # Москва: lat ~55-56, lon ~36-38
        if -90 <= a <= 90 and -180 <= b <= 180:
            # если первый похож на lon — меняем
            if abs(a) > 60 and abs(b) < 60:
                return (b, a)
            return (a, b)
    except (ValueError, IndexError):
        pass
    return None


def _cell(row: dict, col: str | None):
    if col is None:
        return None
    v = row.get(col)
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, str) and not v.strip():
        return None
    return v


def parse_file(content: bytes, filename: str) -> pd.DataFrame:
    """Парсим CSV или XLSX в DataFrame."""
    ext = filename.lower().rsplit(".", 1)[-1]
    bio = io.BytesIO(content)
    if ext == "csv":
        for enc in ("utf-8-sig", "utf-8", "cp1251"):
            try:
                bio.seek(0)
                return pd.read_csv(bio, encoding=enc, sep=None, engine="python")
            except (UnicodeDecodeError, pd.errors.ParserError):
                continue
        raise ValueError("Не удалось прочитать CSV")
    elif ext in ("xlsx", "xls"):
        return pd.read_excel(bio)
    else:
        raise ValueError(f"Неподдерживаемый формат: {ext}")


def import_dataframe(db: Session, df: pd.DataFrame, owner_id: int | None = None) -> dict:
    """
    Импорт нарушений ОАТИ из DataFrame.
    Каждая строка = одно нарушение.

    owner_id — владелец нарушений (мультитенантность). Проставляется в каждую
    запись, чтобы пользователь видел только свои данные.
    """
    # Маппим колонки файла → имена в COL_MAP
    file_cols = {_norm_header(c): c for c in df.columns}
    resolved: dict[str, str] = {}
    for nice_name, model_field in COL_MAP.items():
        if nice_name in file_cols:
            resolved[model_field] = file_cols[nice_name]

    if "_gps" not in resolved:
        raise ValueError("В файле не найдена колонка 'Координаты GPS'. "
                         "Это обязательная колонка для размещения объектов на карте.")

    districts_cache = load_districts_cache(db)
    raions_cache = load_raions_cache(db)
    log.info("Geo cache: %d округов, %d районов", len(districts_cache), len(raions_cache))
    imported = 0
    skipped = 0
    no_gps_count = 0   # сохранённые без координат (не пропущенные)
    errors: list[str] = []

    # Дедупликация по technical_id (если есть)
    existing_tech_ids = set()
    if "technical_id" in resolved:
        existing_tech_ids = {
            r[0] for r in db.query(Violation.technical_id).filter(
                Violation.technical_id.isnot(None)
            ).all()
        }

    for idx, row in df.iterrows():
        row_dict = row.to_dict() if hasattr(row, "to_dict") else dict(row)

        # GPS — теперь опциональное.
        # Раньше строки без координат пропускались, и до трети данных терялось.
        # Теперь сохраняем без координат — на карте их нет, но во всех
        # негеографических виджетах (статусы, балансодержатели, типы) они учитываются.
        gps = _parse_gps(_cell(row_dict, resolved.get("_gps")))
        if gps:
            lat, lon = gps
        else:
            lat, lon = None, None
            no_gps_count += 1

        # Технический ID — для дедупликации
        tech_id = _cell(row_dict, resolved.get("technical_id"))
        if tech_id and str(tech_id) in existing_tech_ids:
            skipped += 1
            continue

        # Базовые поля
        kwargs: dict[str, Any] = {"lat": lat, "lon": lon}
        for field, col in resolved.items():
            if field == "_gps":
                continue
            v = _cell(row_dict, col)
            if v is None:
                continue
            if field in DATE_FIELDS:
                parsed = _parse_date(v)
                if parsed is None:
                    continue
                # fix_deadline, control_deadline и т.п. — это date
                if field != "survey_date":
                    parsed = parsed.date() if isinstance(parsed, datetime) else parsed
                kwargs[field] = parsed
            elif field in INT_FIELDS:
                try:
                    kwargs[field] = int(float(v))
                except (ValueError, TypeError):
                    pass
            else:
                # обрезка строк по длине поля (защита от падений)
                s = str(v).strip()
                kwargs[field] = s[:500] if len(s) > 500 else s

        # Если нет статуса — ставим пустой "без статуса"
        if "status" not in kwargs:
            kwargs["status"] = "Без статуса"

        # Нормализация классификации (приводим простое/грубое, устранимое/неустранимое
        # к единому регистру и канонической форме)
        if "violation_type" in kwargs:
            normalized = normalize_violation_type(kwargs["violation_type"])
            if normalized:
                kwargs["violation_type"] = normalized
            else:
                kwargs.pop("violation_type", None)

        if "violation_kind" in kwargs:
            normalized = normalize_violation_kind(kwargs["violation_kind"])
            if normalized:
                kwargs["violation_kind"] = normalized
            else:
                kwargs.pop("violation_kind", None)

        # Нормализация организаций (балансодержатели, подрядчики, отделы) —
        # убирает дубли из-за разных кавычек, регистров, формы собственности
        if "balance_holder" in kwargs:
            normalized = normalize_balance_holder(kwargs["balance_holder"])
            if normalized:
                kwargs["balance_holder"] = normalized
            else:
                kwargs.pop("balance_holder", None)

        if "contractor" in kwargs:
            normalized = normalize_org_name(kwargs["contractor"])
            if normalized:
                kwargs["contractor"] = normalized
            else:
                kwargs.pop("contractor", None)

        if "department" in kwargs:
            normalized = normalize_org_name(kwargs["department"])
            if normalized:
                kwargs["department"] = normalized
            else:
                kwargs.pop("department", None)

        # Нормализация ФИО — убирает разные написания пробелов в инициалах
        if "responsible_person" in kwargs:
            normalized = normalize_person_name(kwargs["responsible_person"])
            if normalized:
                kwargs["responsible_person"] = normalized
            else:
                kwargs.pop("responsible_person", None)

        # Нормализованный статус
        kwargs["norm_status"] = normalize_status(
            kwargs.get("status"), kwargs.get("criticality"),
        )

        # Округ и район — только если есть координаты
        if lat is not None and lon is not None:
            kwargs["district_id"] = find_district_id(lat, lon, districts_cache)
            kwargs["raion_id"] = find_raion_id(lat, lon, raions_cache, kwargs["district_id"])

            # Пространственные агрегаты (H3 на 3 уровнях)
            try:
                from app.services.spatial import coords_to_h3
                kwargs["h3_8"] = coords_to_h3(lat, lon, 8)
                kwargs["h3_9"] = coords_to_h3(lat, lon, 9)
                kwargs["h3_10"] = coords_to_h3(lat, lon, 10)
            except Exception as e:
                log.warning("Spatial enrich failed for row %d: %s", idx, e)

        # Нормализация улицы — работает по адресу, не нужны координаты
        if kwargs.get("address"):
            try:
                from app.services.spatial import normalize_street
                kwargs["street_norm"] = normalize_street(kwargs["address"])
            except Exception as e:
                log.warning("Street normalization failed for row %d: %s", idx, e)

        # Владелец нарушения (мультитенантность / изоляция кабинетов)
        if owner_id is not None:
            kwargs["owner_id"] = owner_id

        try:
            v = Violation(**kwargs)
            db.add(v)
            if tech_id:
                existing_tech_ids.add(str(tech_id))
            imported += 1
            if imported % 500 == 0:
                db.commit()
        except Exception as e:
            errors.append(f"Строка {idx+2}: {e}")
            skipped += 1

    db.commit()
    log.info("Imported %d violations (skipped %d, without GPS %d)", imported, skipped, no_gps_count)

    return {
        "imported": imported,
        "inspections": 0,
        "skipped": skipped,
        "no_gps_count": no_gps_count,
        "geocoded": 0,
        "errors": errors[:20],
    }
