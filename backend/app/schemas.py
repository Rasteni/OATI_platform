"""Pydantic-схемы и нормализация под реальные данные ОАТИ."""
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


# === Нормализованные группы статусов для карты/heatmap ===
# violation — активное нарушение (на устранении / на контроле)
# critical  — критичное (по полю Критичность=Да)
# closed    — снято с контроля (устранено)
# pending   — новое / черновик / требует распределения
# unknown   — нет статуса
NormStatus = Literal["violation", "critical", "closed", "pending", "unknown"]

# Маппинг реальных статусов ОАТИ → нормализованный
RAW_STATUS_TO_NORM = {
    "снят с контроля": "closed",
    "на устранении": "violation",
    "на контроле инспектора оати": "violation",
    "новое": "pending",
    "черновик": "pending",
    "требует распределения": "pending",
    "удалено": "unknown",
    "ошибка передачи данных в цафап": "unknown",
}

NORM_STATUS_LABELS = {
    "violation": "На устранении",
    "critical":  "Критическое",
    "closed":    "Снято с контроля",
    "pending":   "Новое / в работе",
    "unknown":   "Без статуса",
}

# Цвета адаптированы под DataLens-палитру
NORM_STATUS_COLORS = {
    "violation": "#ef4444",  # красный
    "critical":  "#ec4899",  # розовый
    "closed":    "#22c55e",  # зелёный (устранено)
    "pending":   "#3b82f6",  # синий
    "unknown":   "#9ca3af",  # серый
}


def normalize_status(raw_status: str | None, criticality: str | None = None) -> str:
    """
    Возвращает один из NormStatus.
    Если в выгрузке Критичность=Да и нарушение не закрыто — переводим в critical.
    """
    norm = "unknown"
    if raw_status:
        key = str(raw_status).strip().lower()
        norm = RAW_STATUS_TO_NORM.get(key, "violation")
    # Критичность поверх — но только для активных
    if norm in ("violation", "pending") and criticality:
        if str(criticality).strip().lower() in ("да", "yes", "true", "1"):
            return "critical"
    return norm


def normalize_violation_type(raw: str | None) -> str | None:
    """
    Приводит «Простое»/«Грубое»/«ПРОСТОЕ»/«грубое нарушение» к одной из двух канонических форм.
    Невалидные значения (—, н/д, прочерк) → None.
    """
    if not raw:
        return None
    s = str(raw).strip().lower()
    if not s or s in ("—", "-", "н/д", "нет", "отсутствует"):
        return None
    if "груб" in s:
        return "Грубое"
    if "прост" in s:
        return "Простое"
    return str(raw).strip()  # неизвестное значение — оставляем как есть


def normalize_violation_kind(raw: str | None) -> str | None:
    """
    Приводит «Устранимое»/«Неустранимое» в каноническую форму.
    Внимание: «неустранимое» содержит «устранимое» как подстроку, поэтому проверяем «неустран» первым.
    """
    if not raw:
        return None
    s = str(raw).strip().lower()
    if not s or s in ("—", "-", "н/д", "нет", "отсутствует"):
        return None
    if "неустран" in s:
        return "Неустранимое"
    if "устран" in s:
        return "Устранимое"
    return str(raw).strip()


# Регулярки для нормализации балансодержателей
import re as _re

_BH_QUOTES = str.maketrans({"«": '"', "»": '"', "\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"})
_BH_FORMS = [
    (_re.compile(r"^государственное\s+бюджетное\s+учреждение\s+", _re.IGNORECASE), "ГБУ "),
    (_re.compile(r"^государственное\s+казённое\s+учреждение\s+", _re.IGNORECASE), "ГКУ "),
    (_re.compile(r"^государственное\s+казенное\s+учреждение\s+", _re.IGNORECASE), "ГКУ "),
    (_re.compile(r"^общество\s+с\s+ограниченной\s+ответственностью\s+", _re.IGNORECASE), "ООО "),
    (_re.compile(r"^индивидуальный\s+предприниматель\s+", _re.IGNORECASE), "ИП "),
    (_re.compile(r"^открытое\s+акционерное\s+общество\s+", _re.IGNORECASE), "ОАО "),
    (_re.compile(r"^публичное\s+акционерное\s+общество\s+", _re.IGNORECASE), "ПАО "),
    (_re.compile(r"^акционерное\s+общество\s+", _re.IGNORECASE), "АО "),
]
_BH_PREFIX_UPPERCASE = _re.compile(r"^(гбу|гку|ооо|оао|пао|ао|ип|зао|нко)\s+", _re.IGNORECASE)


def normalize_balance_holder(raw: str | None) -> str | None:
    """
    Приводит балансодержателей к канонической форме.
    Решает проблему дублей вида:
      ГБУ "Жилищник района X" / ГБУ «Жилищник района X» / ГБУ  "Жилищник  района  X"
      Государственное бюджетное учреждение "Жилищник района X"
      гбу жилищник района X
    После нормализации все эти варианты дают одну строку с правильным регистром
    в названии (Title Case для остатка после префикса формы собственности).
    """
    if not raw:
        return None
    s = str(raw).strip()
    if not s or s.lower() in ("—", "-", "н/д", "нет", "отсутствует", "не указан"):
        return None
    # Унифицируем кавычки
    s = s.translate(_BH_QUOTES)
    # Множественные пробелы → одинарный
    s = _re.sub(r"\s+", " ", s)
    # Расшифровка полных форм собственности в аббревиатуры
    for pattern, repl in _BH_FORMS:
        s = pattern.sub(repl, s)
    # Префикс в верхний регистр (гбу → ГБУ) + сохраняем пробел после
    m = _BH_PREFIX_UPPERCASE.match(s)
    if m:
        rest = s[m.end():].strip()
        # Если остаток без кавычек — обернём в кавычки для единообразия,
        # но только если в нём есть хотя бы 2 слова (значит это название)
        if rest and not rest.startswith('"') and not rest.startswith("'"):
            words = rest.split()
            if len(words) >= 2:
                # Преобразование к виду «Жилищник района Кунцево»:
                # - первое слово с заглавной
                # - служебные слова (района, центра, отдел) — строчные
                # - собственные имена (Кунцево, ВАО) — оставляем как есть если уже с заглавной,
                #   иначе capitalize
                LOWERCASE_SERVICE_WORDS = {
                    'района', 'район', 'центра', 'центр', 'отдела', 'отдел',
                    'управления', 'дирекции', 'округа', 'и', 'в', 'на', 'по',
                    'для', 'от', 'до', 'с', 'к', 'о', 'у',
                }
                normalized_words = []
                for i, w in enumerate(words):
                    lower_w = w.lower()
                    if i == 0:
                        # Первое слово всегда с заглавной
                        normalized_words.append(lower_w.capitalize())
                    elif lower_w in LOWERCASE_SERVICE_WORDS:
                        normalized_words.append(lower_w)
                    elif w.isupper() and len(w) <= 4:
                        # Аббревиатуры (ВАО, ЦАО, ЖКХиБ) — оставляем
                        normalized_words.append(w)
                    else:
                        normalized_words.append(lower_w.capitalize())
                rest = ' '.join(normalized_words)
                rest = f'"{rest}"'
        s = m.group(1).upper() + " " + rest
    # Финальная обрезка пробелов вокруг кавычек, НО оставляем пробел перед открывающей
    s = _re.sub(r'"\s+', '"', s)   # «" Жилищник» → «"Жилищник»
    s = _re.sub(r'\s+"', '"', s)   # «Жилищник "» → «Жилищник"» (закрывающая)
    # Восстанавливаем пробел между префиксом и открывающей кавычкой
    s = _re.sub(r'^(ГБУ|ГКУ|ООО|ОАО|ПАО|АО|ИП|ЗАО|НКО)"', r'\1 "', s)
    return s.strip()


def normalize_person_name(raw: str | None) -> str | None:
    """
    Приводит ФИО к канонической форме:
      «Иванов И.И.» / «Иванов И. И.» / «Иванов И.И ' (хвост пробелов) → «Иванов И.И.»
    Не разворачивает полное ФИО — это требует знания контекста.
    """
    if not raw:
        return None
    s = str(raw).strip()
    if not s or s.lower() in ("—", "-", "н/д"):
        return None
    s = _re.sub(r"\s+", " ", s)
    # «И. И.» → «И.И.»
    s = _re.sub(r"([А-ЯЁA-Z])\.\s+([А-ЯЁA-Z])\.", r"\1.\2.", s)
    # «И.И» (без точки на конце) → «И.И.»
    s = _re.sub(r"([А-ЯЁA-Z])\.([А-ЯЁA-Z])(?=\s|$)", r"\1.\2.", s)
    return s.strip()


def normalize_org_name(raw: str | None) -> str | None:
    """Универсальная нормализация для contractor/department — те же правила что у балансодержателя."""
    return normalize_balance_holder(raw)


# === Совместимость со старым кодом (STATUS_LABELS / STATUS_COLORS) ===
STATUS_LABELS = NORM_STATUS_LABELS
STATUS_COLORS = NORM_STATUS_COLORS


# === GeoJSON ===
class GeoJSONFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: dict
    properties: dict


class GeoJSONFeatureCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[GeoJSONFeature]


# === Статистика для дашборда ===
class StatsResponse(BaseModel):
    total: int
    visible: int
    by_status: dict[str, int]
    by_district: list[dict]
    by_violation_name: dict[str, int]    # топ нарушений по ЕКН
    by_department: dict[str, int]        # по структурным подразделениям
    by_balance_holder: dict[str, int]    # топ балансодержателей
    by_object_kind: dict[str, int]       # по видам объектов
    by_responsible: dict[str, int]       # топ ответственных
    by_violation_type: dict[str, int] = Field(default_factory=dict)        # простое/грубое
    by_violation_kind: dict[str, int] = Field(default_factory=dict)        # устранимое/неустранимое
    by_violation_type_split: dict[str, dict] = Field(default_factory=dict) # {тип: {active, closed}}
    by_violation_kind_split: dict[str, dict] = Field(default_factory=dict) # {вид: {active, closed}}
    cross_by_district_type: dict[str, dict] = Field(default_factory=dict)  # округ × тип
    cross_by_district_kind: dict[str, dict] = Field(default_factory=dict)  # округ × вид
    overdue_count: int                   # просроченных
    critical_count: int                  # критичных


# === Импорт ===
class ImportResult(BaseModel):
    imported: int
    inspections: int = 0
    skipped: int
    no_gps_count: int = 0  # сохранены без координат (не пропущены)
    geocoded: int = 0
    errors: list[str] = Field(default_factory=list)
    message: str


# === Округа ===
class DistrictOut(BaseModel):
    id: int
    code: str
    name: str
    full_name: str
    objects_count: int = 0
