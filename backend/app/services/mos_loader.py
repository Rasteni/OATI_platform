"""
Загрузка данных с портала открытых данных Москвы (apidata.mos.ru).

Документация: https://apidata.mos.ru/Docs
Базовый URL: https://apidata.mos.ru/v1/

Особенности:
- 500 записей за запрос ($top, $skip)
- Большие датасеты (>10000) требуют bbox-параметр (статус 413 без него)
- api_key опционален для маленьких выгрузок
- Ответ всегда GeoJSON

Стратегия наполнения базы:
1. Ордера ОАТИ (1786) — это активные ордера ОАТИ, очень близко к нарушениям,
   их можно импортировать как нарушения со статусом "На контроле инспектора ОАТИ".
2. Контейнерные площадки (623) и Дворовые территории (619) — это объекты-справочники,
   они могут быть импортированы как условные нарушения со статусом "Снят с контроля"
   для демонстрационных целей (или подключены как отдельный слой).

Реальный пайплайн в production выглядел бы иначе:
- API ОАТИ напрямую (не публичное API)
- ETL-процесс из их БД с заглушкой через FastAPI
- Сейчас как proxy — открытые данные Москвы.
"""
import logging
import json
import urllib.parse
import urllib.request
from typing import Any
from datetime import datetime, date, timedelta
import random

log = logging.getLogger(__name__)

BASE_URL = "https://apidata.mos.ru/v1"


# Каталог датасетов под наш проект.
# Поля в каждом отличаются — используем индивидуальную логику маппинга.
KNOWN_DATASETS = {
    "1786": {
        "name": "Ордера ОАТИ (действующие)",
        "description": "Активные ордера на производство работ по линии ОАТИ. Импортируются как нарушения со статусом 'На контроле инспектора ОАТИ'.",
        "import_as": "violation",  # как тип записи
        "default_status": "На контроле инспектора ОАТИ",
        "object_kind_default": "ВК_Объекты дорожного хозяйства",
        "supports_bbox": True,
    },
    "619": {
        "name": "Дворовые территории",
        "description": "Справочник дворовых территорий. Импортируются как объекты, на которых случайно генерируются нарушения для демо.",
        "import_as": "demo_objects",
        "object_kind_default": "ВК_Дворовые территории",
        "supports_bbox": True,
    },
    "623": {
        "name": "Контейнерные площадки",
        "description": "Справочник контейнерных площадок. Импортируются как объекты с типовыми нарушениями.",
        "import_as": "demo_objects",
        "object_kind_default": "ВК_Контейнерные площадки",
        "supports_bbox": True,
    },
}


def _fetch_page(dataset_id: str, top: int, skip: int,
                api_key: str | None = None, bbox: str | None = None) -> dict:
    """Один запрос к API. Возвращает FeatureCollection."""
    params = {"$top": top, "$skip": skip}
    if api_key:
        params["api_key"] = api_key
    if bbox:
        params["bbox"] = bbox
    url = f"{BASE_URL}/datasets/{dataset_id}/features?{urllib.parse.urlencode(params)}"
    log.info("Запрос: %s", url if not api_key else url.replace(api_key, "***"))
    req = urllib.request.Request(url, headers={"User-Agent": "OATI-Geoanalytics/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 413:
            raise ValueError(
                f"Датасет {dataset_id} слишком большой. "
                f"Используйте параметр bbox для частичной загрузки."
            )
        raise


def fetch_count(dataset_id: str, api_key: str | None = None) -> int:
    """Получить количество записей в датасете."""
    params = {}
    if api_key:
        params["api_key"] = api_key
    url = f"{BASE_URL}/datasets/{dataset_id}/count"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "OATI-Geoanalytics/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return int(resp.read().decode("utf-8"))
    except Exception:
        return -1


def fetch_dataset_features(
    dataset_id: str,
    limit: int = 500,
    api_key: str | None = None,
    bbox: str | None = None,
) -> list[dict]:
    """
    Загружает features с пагинацией.
    limit — максимальное число записей; если 0, грузит всё (с осторожностью).
    """
    page_size = 500
    all_features = []
    skip = 0
    target = limit if limit > 0 else float("inf")

    while len(all_features) < target:
        try:
            payload = _fetch_page(dataset_id, page_size, skip, api_key, bbox)
        except ValueError as e:
            if "слишком большой" in str(e) and not bbox:
                # Подставим bbox для центра Москвы
                bbox = "37.35,55.55,37.85,55.95"
                log.warning("Используем bbox: %s", bbox)
                continue
            raise
        features = payload.get("features", [])
        if not features:
            break
        all_features.extend(features)
        skip += len(features)
        if len(features) < page_size:
            break
        if len(all_features) >= target:
            all_features = all_features[:int(target)]
            break
    return all_features


def _extract_coords(geom: dict) -> tuple[float, float] | None:
    """Извлекает lat,lon из любой геометрии (Point или центроид Polygon)."""
    if not geom:
        return None
    t = geom.get("type")
    coords = geom.get("coordinates")
    if not coords:
        return None
    if t == "Point":
        lon, lat = coords[0], coords[1]
    elif t == "Polygon":
        ring = coords[0] if coords else None
        if not ring:
            return None
        lat = sum(p[1] for p in ring) / len(ring)
        lon = sum(p[0] for p in ring) / len(ring)
    elif t == "MultiPolygon":
        ring = coords[0][0] if coords and coords[0] else None
        if not ring:
            return None
        lat = sum(p[1] for p in ring) / len(ring)
        lon = sum(p[0] for p in ring) / len(ring)
    else:
        return None
    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return None
    return (lat, lon)


def _safe_str(v: Any, max_len: int = 500) -> str | None:
    if v is None or v == "":
        return None
    s = str(v).strip()
    return s[:max_len] if s else None


def features_to_violations(
    features: list[dict],
    dataset_id: str,
    inject_synthetic_violations: bool = False,
) -> list[dict]:
    """
    Преобразует GeoJSON features в словари, готовые для создания Violation.

    Если inject_synthetic_violations=True (для справочников) —
    генерирует случайный статус и тип нарушения, чтобы наполнить демо.
    """
    meta = KNOWN_DATASETS.get(dataset_id, {})
    default_kind = meta.get("object_kind_default", "ВК_Объекты")
    default_status = meta.get("default_status", "На устранении")

    # Словари для демо-генерации
    demo_violation_names = [
        "Не убрана контейнерная площадка", "Переполнен контейнер",
        "Переполнена урна", "Не убрана дворовая территория",
        "Стертая дорожная разметка", "Грязная опора освещения",
        "Ямы и выбоины в асфальтобетонном покрытии", "Сломан МАФ",
        "Неудовлетворительное содержание газона (непокос)",
    ]
    demo_statuses = (
        ["Снят с контроля"] * 6 +
        ["На устранении"] * 3 +
        ["На контроле инспектора ОАТИ"] * 1
    )
    demo_responsible = [
        "Иванов А.Н.", "Петров С.В.", "Сидорова О.М.",
        "Кузнецов Д.Е.", "Морозова Е.А.",
    ]
    demo_balance_holders = [
        'ГБУ "АВТОМОБИЛЬНЫЕ ДОРОГИ"',
        'ГБУ "ЖИЛИЩНИК БАСМАННОГО РАЙОНА"',
        'ГБУ "ЖИЛИЩНИК РАЙОНА КУНЦЕВО"',
        'ГБУ "АВТОМОБИЛЬНЫЕ ДОРОГИ ЦАО"',
    ]
    demo_departments = [
        "ОАТИ г. Москвы", "Дорожная инспекция",
        "АТИ по ЮАО и ЮЗАО", "АТИ по САО, СВАО и ЗелАО",
        "АТИ по ЦАО", "АТИ по ВАО и ЮВАО",
    ]

    results = []
    for f in features:
        coords = _extract_coords(f.get("geometry"))
        if not coords:
            continue
        lat, lon = coords

        props = f.get("properties", {}) or {}
        attrs = props.get("Attributes") or props
        global_id = props.get("global_id") or attrs.get("global_id")

        # Универсальные эвристики
        name = _safe_str(
            attrs.get("Name") or attrs.get("ObjectName") or
            attrs.get("ContractObject") or attrs.get("ItemName") or
            global_id
        ) or f"Объект {dataset_id}"
        address = _safe_str(attrs.get("Address") or attrs.get("FullAddress"))
        okrug = _safe_str(attrs.get("AdmArea") or attrs.get("AdmAreaName"))
        raion = _safe_str(attrs.get("District") or attrs.get("DistrictName"))

        # Для ордеров ОАТИ
        if dataset_id == "1786":
            kind = _safe_str(attrs.get("OrderType")) or default_kind
            violation_name = _safe_str(attrs.get("WorkType")) or "Работы по ордеру ОАТИ"
            customer = _safe_str(attrs.get("Customer"))
            contractor = _safe_str(attrs.get("Contractor"))
            balance_holder = _safe_str(attrs.get("BalanceHolder")) or customer
            status = default_status
            deadline_str = attrs.get("EndDate") or attrs.get("ExpiryDate")
            deadline = None
            if deadline_str:
                try:
                    deadline = datetime.fromisoformat(str(deadline_str).replace("Z", "")).date()
                except Exception:
                    pass
        else:
            # Для справочников — синтетика
            violation_name = random.choice(demo_violation_names) if inject_synthetic_violations else "Объект под контролем"
            status = random.choice(demo_statuses) if inject_synthetic_violations else "Снят с контроля"
            customer = None
            contractor = None
            balance_holder = random.choice(demo_balance_holders) if inject_synthetic_violations else None
            kind = default_kind
            deadline = (date.today() + timedelta(days=random.randint(-60, 30))) if inject_synthetic_violations else None

        results.append({
            "violation_number": f"DM-{dataset_id}-{(global_id or len(results)+1)}"[:50],
            "technical_id": f"dm-{dataset_id}-{global_id}" if global_id else None,
            "survey_result": "Нарушение выявлено" if inject_synthetic_violations or dataset_id == "1786" else None,
            "violation_name_ekn": violation_name,
            "survey_date": datetime.now() - timedelta(days=random.randint(0, 120)) if inject_synthetic_violations else datetime.now(),
            "status": status,
            "department": random.choice(demo_departments) if inject_synthetic_violations else "ОАТИ г. Москвы",
            "responsible_person": random.choice(demo_responsible) if inject_synthetic_violations else None,
            "object_name": name,
            "object_kind": kind,
            "object_element": None,
            "address": address,
            "raion": raion,
            "okrug_text": okrug,
            "object_external_id": str(global_id) if global_id else None,
            "balance_holder": balance_holder,
            "customer": customer,
            "contractor": contractor,
            "data_source": "data.mos.ru",
            "violation_kind": "Устранимое",
            "violation_type": "простое",
            "criticality": "Да" if random.random() < 0.05 else "Нет",
            "fix_deadline": deadline,
            "lat": lat,
            "lon": lon,
        })
    return results


def load_to_violations(
    dataset_id: str,
    limit: int = 500,
    api_key: str | None = None,
    bbox: str | None = None,
) -> list[dict]:
    """
    High-level: загружает датасет с data.mos.ru и преобразует в записи Violation.
    """
    if dataset_id not in KNOWN_DATASETS:
        raise ValueError(f"Неизвестный датасет: {dataset_id}")

    meta = KNOWN_DATASETS[dataset_id]
    inject = meta.get("import_as") == "demo_objects"

    log.info("Загружаю датасет %s (%s)", dataset_id, meta["name"])
    features = fetch_dataset_features(dataset_id, limit=limit, api_key=api_key, bbox=bbox)
    log.info("Получено %d records", len(features))
    return features_to_violations(features, dataset_id, inject_synthetic_violations=inject)
