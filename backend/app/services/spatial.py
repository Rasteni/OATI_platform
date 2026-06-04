"""
Сервис пространственной и пространственно-временной аналитики.

Покрывает:
- H3 индексация (3 уровня для иерархического зума)
- DBSCAN-кластеризация для inferred objects (виртуальные объекты)
- Нормализация улиц через regex (для группировки нарушений по улицам)
- Getis-Ord Gi* для spatial hot-spots
- Co-occurrence patterns между типами нарушений
"""
import re
import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Iterable

import h3
import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session


# ───────────────────────── H3 ─────────────────────────

H3_LEVELS = [8, 9, 10]  # ~460м, ~170м, ~65м


def coords_to_h3(lat: float, lon: float, level: int = 9) -> str:
    """Возвращает H3-индекс для координат."""
    return h3.latlng_to_cell(lat, lon, level)


def h3_to_polygon(h3_index: str) -> list[list[float]]:
    """Возвращает полигон гекс-ячейки как [[lon, lat], ...]."""
    boundary = h3.cell_to_boundary(h3_index)  # [(lat, lon), ...]
    return [[lon, lat] for lat, lon in boundary]


def h3_neighbors(h3_index: str, k: int = 1) -> list[str]:
    """Соседи (для Getis-Ord)."""
    return list(h3.grid_disk(h3_index, k))


# ───────────────────── Нормализация улиц ─────────────────────

STREET_TYPES_RE = re.compile(
    r"\b(ул(?:ица)?|улица|пр(?:оспект)?|проспект|пер(?:еулок)?|переулок|"
    r"ш(?:оссе)?|шоссе|пл(?:ощадь)?|площадь|наб(?:ережная)?|набережная|"
    r"б-р|бульвар|пр-д|проезд|тупик|аллея|туп\.|тер\.|кв-л|квартал)\b\.?",
    re.IGNORECASE,
)
HOUSE_RE = re.compile(r"\b(?:д\.?|дом|корп\.?|к\.?|стр\.?|с\.?|вл\.?|зд\.?)\s*\d+\w*", re.IGNORECASE)
EXTRA_PUNCT_RE = re.compile(r"[,;:.()\"«»]")
MULTIWHITESPACE_RE = re.compile(r"\s+")


def normalize_street(address: str | None) -> str | None:
    """
    Извлекает «улицу» из адреса для группировки.
    «г Москва, округ Южный, р-н Донской, ш Загородное, д. 15 к. 2» → «Загородное шоссе»
    """
    if not address:
        return None
    s = str(address).strip()

    # Убираем «г Москва»
    s = re.sub(r"^г\.?\s*Москва,?\s*", "", s, flags=re.IGNORECASE)
    # Убираем «округ ...»
    s = re.sub(r"округ\s+\S+,?\s*", "", s, flags=re.IGNORECASE)
    # Убираем «р-н ...»
    s = re.sub(r"р-н\s+\S+,?\s*", "", s, flags=re.IGNORECASE)
    # Убираем номера домов
    s = HOUSE_RE.sub("", s)
    # Чистим лишние знаки
    s = EXTRA_PUNCT_RE.sub(" ", s)
    s = MULTIWHITESPACE_RE.sub(" ", s).strip()

    if not s or len(s) < 3:
        return None

    # Нормализуем тип улицы (ш → шоссе, ул → улица и т.д.)
    type_mapping = {
        r"\bш\b": "шоссе", r"\bул\b": "улица", r"\bпр\b": "проспект",
        r"\bпер\b": "переулок", r"\bпл\b": "площадь",
        r"\bнаб\b": "набережная", r"\bбул\b|\bб-р\b": "бульвар",
        r"\bпр-д\b": "проезд",
    }
    for pat, repl in type_mapping.items():
        s = re.sub(pat, repl, s, flags=re.IGNORECASE)

    # Capitalize первую букву
    s = s.strip().rstrip(",").strip()
    if s:
        s = s[0].upper() + s[1:]
    return s[:200] if s else None


# ───────────────────── DBSCAN inferred objects ─────────────────────

def compute_inferred_clusters(
    points: list[tuple[float, float]],
    eps_meters: float = 30.0,
    min_samples: int = 3,
) -> list[int]:
    """
    Кластеризует точки нарушений → возвращает cluster_id для каждой
    (-1 если шум/одиночка).

    eps_meters: радиус «близости» (для контейнерной площадки ~30м)
    min_samples: минимум событий чтобы признать «виртуальным объектом»
    """
    if not points:
        return []
    try:
        from sklearn.cluster import DBSCAN
    except ImportError:
        return [-1] * len(points)

    # Грубый перевод метров в градусы (для Москвы)
    # 1° lat ≈ 111000м, 1° lon на широте Москвы ≈ 62000м
    coords = np.array(points)
    # Используем haversine: переводим в радианы
    coords_rad = np.radians(coords)
    eps_rad = eps_meters / 6_371_000.0  # радиус Земли в метрах

    db = DBSCAN(eps=eps_rad, min_samples=min_samples, metric="haversine").fit(coords_rad)
    return [int(x) for x in db.labels_]


# ───────────────────── Getis-Ord Gi* ─────────────────────

def compute_hotspots_getis_ord(
    cells: dict[str, int],
    h3_level: int = 9,
) -> dict[str, dict]:
    """
    Considers each H3 cell with neighbors → returns z-score (Gi*).
    cells = {h3_index: count}

    Возвращает {h3_index: {z_score, p_value, is_hotspot}}.
    Положительный z с p<0.05 = горячая точка, отрицательный = холодная.
    """
    if not cells:
        return {}

    values = list(cells.values())
    n = len(values)
    if n < 5:
        return {k: {"z_score": 0.0, "p_value": 1.0, "is_hotspot": False} for k in cells}

    mean = sum(values) / n
    variance = sum((v - mean) ** 2 for v in values) / n
    std = math.sqrt(variance) if variance > 0 else 1.0

    out = {}
    for h3_idx, val in cells.items():
        # Сосед-уровень 1 (стандартно)
        neighbors = h3_neighbors(h3_idx, k=1)
        neighbor_sum = sum(cells.get(nb, 0) for nb in neighbors)
        w_sum = len(neighbors)

        if w_sum == 0 or std == 0:
            z = 0.0
        else:
            expected = w_sum * mean
            # Стандартизированный Gi* score
            numerator = neighbor_sum - expected
            denom_factor = math.sqrt((n * w_sum - w_sum ** 2) / max(1, n - 1))
            denominator = std * denom_factor
            z = numerator / denominator if denominator > 0 else 0.0

        # Двусторонний p-value через нормальное распределение
        # Используем простую аппроксимацию: p ≈ 2 * (1 - Φ(|z|))
        # Через erfc (стандартная функция Python)
        p = math.erfc(abs(z) / math.sqrt(2))
        out[h3_idx] = {
            "z_score": round(z, 3),
            "p_value": round(p, 4),
            "is_hotspot": z > 1.96 and p < 0.05,
            "is_coldspot": z < -1.96 and p < 0.05,
        }
    return out


# ───────────────────── Co-occurrence ─────────────────────

def compute_cooccurrence(
    db: Session,
    h3_level: int = 9,
    min_pair_count: int = 5,
) -> list[dict]:
    """
    Находит пары типов нарушений, которые чаще всего встречаются
    в одной H3-ячейке (за всю историю).

    Возвращает топ-30 пар с lift > 1.5 (т.е. встречаются вместе
    значимо чаще чем по случайности).
    """
    h3_col = f"h3_{h3_level}"
    sql = text(f"""
        SELECT {h3_col} AS h3, violation_name_ekn AS v_type
        FROM violations
        WHERE {h3_col} IS NOT NULL
          AND violation_name_ekn IS NOT NULL
    """)
    rows = db.execute(sql).all()

    # Группируем по гексу
    by_cell: dict[str, set] = defaultdict(set)
    type_count: Counter = Counter()
    total_cells = 0
    for r in rows:
        by_cell[r.h3].add(r.v_type)
        type_count[r.v_type] += 1

    total_cells = len(by_cell)
    if total_cells < 10:
        return []

    # Считаем пары
    pair_count: Counter = Counter()
    type_in_cells: Counter = Counter()  # в скольких ячейках встретился тип
    for cell_types in by_cell.values():
        types_list = sorted(cell_types)
        for t in types_list:
            type_in_cells[t] += 1
        for i in range(len(types_list)):
            for j in range(i + 1, len(types_list)):
                pair_count[(types_list[i], types_list[j])] += 1

    # Рассчитываем lift
    results = []
    for (a, b), c in pair_count.items():
        if c < min_pair_count:
            continue
        p_a = type_in_cells[a] / total_cells
        p_b = type_in_cells[b] / total_cells
        p_ab = c / total_cells
        if p_a * p_b == 0:
            continue
        lift = p_ab / (p_a * p_b)
        if lift < 1.5:
            continue
        results.append({
            "type_a": a, "type_b": b,
            "cells_with_both": c,
            "lift": round(lift, 2),
            "support": round(p_ab, 4),
        })

    results.sort(key=lambda x: -x["lift"])
    return results[:30]
