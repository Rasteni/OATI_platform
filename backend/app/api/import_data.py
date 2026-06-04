"""API импорта данных ОАТИ."""
import random
from datetime import date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.deps import require_user
from app.database import get_db
from app.models import Violation, User
from app.schemas import (
    ImportResult, normalize_status,
    normalize_violation_type, normalize_violation_kind,
    normalize_balance_holder, normalize_person_name,
)
from app.services.importer import parse_file, import_dataframe
from app.services.geo import (
    load_districts_cache, find_district_id,
    load_raions_cache, find_raion_id,
)

router = APIRouter(prefix="/api/import", tags=["import"])
settings = get_settings()


def _h3_index(lat: float, lon: float, level: int) -> str | None:
    """Хелпер: H3 индекс с обработкой ошибок."""
    try:
        from app.services.spatial import coords_to_h3
        return coords_to_h3(lat, lon, level)
    except Exception:
        return None


@router.post("/file", response_model=ImportResult)
async def import_file(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated["User", Depends(require_user)],
    request: Request,
    file: UploadFile = File(...),
    replace: bool = False,
):
    """Импорт CSV/XLSX в формате ОАТИ. Только для администраторов."""
    content = await file.read()
    if len(content) > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"Файл больше {settings.MAX_UPLOAD_MB} МБ")
    try:
        df = parse_file(content, file.filename)
    except Exception as e:
        raise HTTPException(400, f"Ошибка парсинга: {e}")
    if replace:
        # Изоляция: «заменить» удаляет только СВОИ нарушения, не чужие кабинеты
        db.query(Violation).filter(Violation.owner_id == _user.id).delete()
        db.commit()
    try:
        result = import_dataframe(db, df, owner_id=_user.id)
    except ValueError as e:
        raise HTTPException(400, str(e))

    # Post-import: запустить DBSCAN-кластеризацию виртуальных объектов
    try:
        clusters_found = _recompute_clusters(db, owner_id=_user.id)
        result["clusters_found"] = clusters_found
    except Exception as e:
        result["clusters_found"] = 0

    no_gps = result.get("no_gps_count", 0)
    msg_parts = [f"Импортировано {result['imported']} нарушений"]
    if no_gps:
        msg_parts.append(f"без координат: {no_gps} (не на карте, но в статистике)")
    if result.get("skipped"):
        msg_parts.append(f"пропущено: {result['skipped']}")
    if result.get('clusters_found'):
        msg_parts.append(f"виртуальных объектов: {result['clusters_found']}")

    # Аудит
    from app.services.audit import log_action, Actions
    log_action(
        db, _user, Actions.IMPORT_FILE,
        f"Импорт файла: {result['imported']} нарушений" + (" (с заменой)" if replace else ""),
        details={
            "imported": result["imported"],
            "skipped": result.get("skipped", 0),
            "no_gps_count": no_gps,
            "replace": replace,
            "filename": file.filename,
        },
        request=request,
    )

    return {
        **result,
        "message": " · ".join(msg_parts),
    }


def _recompute_clusters(db: Session, owner_id: int | None = None) -> int:
    """DBSCAN по нарушениям владельца → пишет inferred_cluster_id в БД."""
    from app.services.spatial import compute_inferred_clusters

    # Только свои нарушения с координатами (изоляция кабинетов)
    q = db.query(Violation.id, Violation.lat, Violation.lon).filter(
        Violation.lat.isnot(None), Violation.lon.isnot(None)
    )
    if owner_id is not None:
        q = q.filter(Violation.owner_id == owner_id)
    violations = q.all()
    if not violations:
        return 0

    points = [(v.lat, v.lon) for v in violations]
    labels = compute_inferred_clusters(points, eps_meters=30, min_samples=3)

    # Сбросить старые — только у своих
    reset_q = db.query(Violation)
    if owner_id is not None:
        reset_q = reset_q.filter(Violation.owner_id == owner_id)
    reset_q.update({Violation.inferred_cluster_id: None})

    # Записать новые
    updates = 0
    clusters = set()
    for vio, label in zip(violations, labels):
        if label >= 0:
            db.query(Violation).filter_by(id=vio.id).update(
                {Violation.inferred_cluster_id: int(label)}
            )
            clusters.add(label)
            updates += 1
    db.commit()
    return len(clusters)


@router.post("/demo", response_model=ImportResult)
def generate_demo(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_user)],
    count: int = 500,
    replace: bool = False,
):
    """Демо-данные в формате реальных нарушений ОАТИ. Только для администраторов."""
    if replace:
        db.query(Violation).delete()
        db.commit()

    # Реалистичные словари из настоящей выгрузки
    violations_ekn = [
        "Переполнен контейнер", "Переполнена урна",
        "Не убрана дворовая территория", "Не убрана контейнерная площадка",
        "Стертая дорожная разметка", "Переполнен бункер-накопитель",
        "Не убран объект дорожного хозяйства", "Отсутствует/повреждён бортовой камень",
        "Грязная опора освещения", "Ямы и выбоины в асфальтобетонном покрытии",
        "Неудовлетворительное содержание газона (непокос)", "Не окрашен МАФ",
        "Сломан МАФ", "Повреждено ограждение", "Пни на дворовой территории",
        "Подтопление территории",
    ]
    object_kinds = [
        "ВК_Дворовые территории", "ВК_Контейнерные площадки",
        "ВК_Объекты дорожного хозяйства", "ВК_Парковые территории",
    ]
    object_elements = [
        "КП", "Тротуар", "Проезжая часть", "Газон", "Детская площадка",
        "Проезд", "Гостевая парковка", "Обочина", "Спортивная площадка",
    ]
    statuses_raw = (
        ["Снят с контроля"] * 7 +
        ["На устранении"] * 2 +
        ["На контроле инспектора ОАТИ"] * 1
    )
    departments = [
        "ОАТИ г. Москвы", "Дорожная инспекция",
        "АТИ по ЮАО и ЮЗАО", "АТИ по САО, СВАО и ЗелАО",
        "АТИ по ТиНАО", "АТИ по ВАО и ЮВАО",
        "АТИ по ЦАО", "АТИ по ЗАО и СЗАО",
    ]
    responsible = [
        "Иванов А.Н.", "Петров С.В.", "Сидорова О.М.",
        "Кузнецов Д.Е.", "Морозова Е.А.", "Александров Е.Е.",
        "Степанов А.А.", "Волков И.П.",
    ]
    balance_holders = [
        'ГБУ "АВТОМОБИЛЬНЫЕ ДОРОГИ"', 'ГБУ "ЖИЛИЩНИК БАСМАННОГО РАЙОНА"',
        'ГБУ "ЖИЛИЩНИК РАЙОНА КУНЦЕВО"', 'ГБУ "АВТОМОБИЛЬНЫЕ ДОРОГИ ЦАО"',
        'ГБУ "ЖИЛИЩНИК ПРЕСНЕНСКОГО РАЙОНА"', 'ГКУ "ДИРЕКЦИЯ ЖКХИБ ВАО"',
    ]
    streets = ["Тверская", "Арбат", "Лубянка", "Якиманка", "Пресня",
               "Кутузовский пр.", "Ленинский пр.", "Профсоюзная"]

    cache = load_districts_cache(db)
    raions_cache = load_raions_cache(db)
    today = date.today()

    for i in range(count):
        lat = 55.7558 + (random.random() - 0.5) * 0.42
        lon = 37.6173 + (random.random() - 0.5) * 0.62
        survey_d = datetime.now() - timedelta(days=random.randint(0, 180))
        deadline = survey_d.date() + timedelta(days=random.randint(1, 30))
        status = random.choice(statuses_raw)
        criticality = "Да" if random.random() < 0.05 else "Нет"

        # Геопривязка: сначала округ, потом район внутри него
        d_id = find_district_id(lat, lon, cache)
        r_id = find_raion_id(lat, lon, raions_cache, d_id)

        v = Violation(
            violation_number=f"26-65-A14-{i:05d}/ВК",
            cafap_number=str(100000000 + i),
            survey_result="Нарушение выявлено",
            violation_name_ekn=random.choice(violations_ekn),
            survey_date=survey_d,
            status=status,
            norm_status=normalize_status(status, criticality),
            department=random.choice(departments),
            responsible_person=normalize_person_name(random.choice(responsible)),
            object_name=f"Объект на {random.choice(streets)} {random.randint(1,199)}",
            object_kind=random.choice(object_kinds),
            object_element=random.choice(object_elements),
            address=f"г Москва, ул. {random.choice(streets)} д. {random.randint(1,199)}",
            balance_holder=normalize_balance_holder(random.choice(balance_holders)),
            data_source=random.choice(["ЦАФАП", "ОАТИ"]),
            violation_kind=normalize_violation_kind(random.choice(["Устранимое", "Неустранимое"])),
            violation_type=normalize_violation_type(random.choice(["Простое"] * 9 + ["Грубое"])),
            criticality=criticality,
            fix_deadline=deadline,
            control_deadline=deadline,
            lat=lat, lon=lon,
            district_id=d_id,
            raion_id=r_id,
            h3_8=_h3_index(lat, lon, 8),
            h3_9=_h3_index(lat, lon, 9),
            h3_10=_h3_index(lat, lon, 10),
            # Демо-фото — заглушки picsum (бесплатный сервис случайных картинок)
            photo_violation_url=f"https://picsum.photos/seed/v{i}/800/600",
            photo_fix_url=f"https://picsum.photos/seed/f{i}/800/600" if random.random() < 0.3 else None,
            technical_id=f"demo-{i}-{random.randint(1000,9999)}",
        )
        db.add(v)
        if (i + 1) % 200 == 0:
            db.commit()
    db.commit()

    # DBSCAN
    try:
        clusters_found = _recompute_clusters(db, owner_id=_user.id)
    except Exception:
        clusters_found = 0

    return {
        "imported": count, "inspections": 0, "skipped": 0,
        "no_gps_count": 0, "geocoded": 0,
        "errors": [],
        "message": f"Сгенерировано {count} демо-нарушений · виртуальных объектов: {clusters_found}",
    }


# ════════════════════════════════════════════════════════════
# Интеграция с порталом открытых данных Москвы (apidata.mos.ru)
# ════════════════════════════════════════════════════════════

@router.get("/mos/datasets")
def list_mos_datasets():
    """Каталог доступных датасетов с data.mos.ru, подходящих для импорта."""
    from app.services.mos_loader import KNOWN_DATASETS
    return [
        {"id": did, **{k: v for k, v in meta.items() if k != "supports_bbox"}}
        for did, meta in KNOWN_DATASETS.items()
    ]


@router.get("/mos/count")
def get_mos_count(dataset_id: str, api_key: str | None = None):
    """Узнать количество записей в датасете."""
    from app.services.mos_loader import fetch_count
    cnt = fetch_count(dataset_id, api_key=api_key)
    return {"dataset_id": dataset_id, "count": cnt}


@router.post("/mos", response_model=ImportResult)
def import_from_mos(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated[User, Depends(require_user)],
    dataset_id: str,
    limit: int = 500,
    api_key: str | None = None,
    bbox: str | None = None,
    replace: bool = False,
):
    """
    Импорт датасета с портала открытых данных Москвы (data.mos.ru).

    Параметры:
    - dataset_id: ID датасета (например, 1786 для ордеров ОАТИ)
    - limit: максимум записей (0 = всё, но осторожно с большими)
    - api_key: опциональный ключ data.mos.ru
    - bbox: "lon1,lat1,lon2,lat2" — для больших датасетов (>10000 записей)
    - replace: True — очистить базу перед импортом

    Полезные датасеты:
    - 1786: ордера ОАТИ (импортируются как активные нарушения)
    - 619: дворовые территории (демо-нарушения)
    - 623: контейнерные площадки (демо-нарушения)
    """
    from app.services.mos_loader import load_to_violations

    try:
        records = load_to_violations(dataset_id, limit=limit, api_key=api_key, bbox=bbox)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Ошибка загрузки с data.mos.ru: {e}")

    if not records:
        return {
            "imported": 0, "inspections": 0, "skipped": 0,
            "no_gps_count": 0, "geocoded": 0,
            "errors": [], "message": "Датасет пуст или нет записей с геопривязкой",
        }

    if replace:
        # Изоляция: удаляем только свои данные
        db.query(Violation).filter(Violation.owner_id == _user.id).delete()
        db.commit()

    # Дедупликация — в рамках своего кабинета
    existing = {
        r[0] for r in db.query(Violation.technical_id).filter(
            Violation.technical_id.isnot(None),
            Violation.owner_id == _user.id,
        ).all()
    }

    cache = load_districts_cache(db)
    raions_cache = load_raions_cache(db)
    imported = 0
    skipped = 0
    for r in records:
        if r.get("technical_id") and r["technical_id"] in existing:
            skipped += 1
            continue
        # Нормализация статуса
        norm = normalize_status(r.get("status"), r.get("criticality"))
        r["norm_status"] = norm
        # Привязка к округу и району
        r["district_id"] = find_district_id(r["lat"], r["lon"], cache)
        r["raion_id"] = find_raion_id(r["lat"], r["lon"], raions_cache, r["district_id"])
        r["owner_id"] = _user.id  # владелец (изоляция кабинетов)
        try:
            v = Violation(**r)
            db.add(v)
            if r.get("technical_id"):
                existing.add(r["technical_id"])
            imported += 1
            if imported % 200 == 0:
                db.commit()
        except Exception as e:
            skipped += 1
    db.commit()

    return {
        "imported": imported,
        "inspections": 0,
        "skipped": skipped,
        "no_gps_count": 0,  # mos.ru endpoint требует bbox/координаты в записях
        "geocoded": 0,
        "errors": [],
        "message": f"Импортировано {imported} записей с data.mos.ru (датасет {dataset_id})",
    }
