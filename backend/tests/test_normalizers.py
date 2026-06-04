"""
Тесты нормализаторов из app.schemas.
Это самые важные тесты — нормализаторы критически влияют на корректность дашбордов.
"""
import pytest

from app.schemas import (
    normalize_status,
    normalize_violation_type,
    normalize_violation_kind,
    normalize_balance_holder,
    normalize_person_name,
    normalize_org_name,
)


pytestmark = pytest.mark.unit


# ════════════════════════════════════════════════════════════════
# normalize_violation_type — простое/грубое
# ════════════════════════════════════════════════════════════════
class TestNormalizeViolationType:
    @pytest.mark.parametrize("raw,expected", [
        ("Простое", "Простое"),
        ("простое", "Простое"),
        ("ПРОСТОЕ", "Простое"),
        ("  простое  ", "Простое"),
        ("Простое нарушение", "Простое"),
        ("Грубое", "Грубое"),
        ("грубое", "Грубое"),
        ("ГРУБОЕ", "Грубое"),
        ("Грубое нарушение по КоАП", "Грубое"),
    ])
    def test_canonical_forms(self, raw, expected):
        assert normalize_violation_type(raw) == expected

    @pytest.mark.parametrize("raw", [None, "", "  ", "—", "-", "н/д", "нет", "отсутствует"])
    def test_invalid_values_to_none(self, raw):
        assert normalize_violation_type(raw) is None

    def test_unknown_value_preserved(self):
        # Неизвестная категория сохраняется как есть (мы не выкидываем данные)
        assert normalize_violation_type("Особое") == "Особое"


# ════════════════════════════════════════════════════════════════
# normalize_violation_kind — устранимое/неустранимое
# КРИТИЧНО: "неустранимое" содержит "устранимое" — порядок проверок важен!
# ════════════════════════════════════════════════════════════════
class TestNormalizeViolationKind:
    @pytest.mark.parametrize("raw,expected", [
        ("Устранимое", "Устранимое"),
        ("устранимое", "Устранимое"),
        ("УСТРАНИМОЕ", "Устранимое"),
        ("Устранимое нарушение", "Устранимое"),
    ])
    def test_removable(self, raw, expected):
        assert normalize_violation_kind(raw) == expected

    @pytest.mark.parametrize("raw,expected", [
        ("Неустранимое", "Неустранимое"),
        ("неустранимое", "Неустранимое"),
        ("НЕУСТРАНИМОЕ", "Неустранимое"),
        ("НеУсТрАнИмОе", "Неустранимое"),
        ("Неустранимое нарушение", "Неустранимое"),
    ])
    def test_non_removable(self, raw, expected):
        """КРИТИЧНО: проверка что 'неустранимое' не получает 'Устранимое'."""
        assert normalize_violation_kind(raw) == expected

    def test_invalid_to_none(self):
        for raw in [None, "", "—", "н/д"]:
            assert normalize_violation_kind(raw) is None


# ════════════════════════════════════════════════════════════════
# normalize_status — статусы нарушений
# ════════════════════════════════════════════════════════════════
class TestNormalizeStatus:
    def test_critical_overrides(self):
        """Если criticality=Да и нарушение активное — переводим в critical."""
        assert normalize_status("На устранении", "Да") == "critical"
        assert normalize_status("на устранении", "ДА") == "critical"

    def test_critical_not_applied_to_closed(self):
        """Снято с контроля остаётся closed даже при criticality=Да."""
        assert normalize_status("Снято с контроля", "Да") == "closed"

    def test_unknown_status(self):
        assert normalize_status(None) == "unknown"
        assert normalize_status("") == "unknown"

    def test_known_statuses(self):
        # Базовые статусы (что точно в RAW_STATUS_TO_NORM)
        assert normalize_status("На устранении") == "violation"
        assert normalize_status("снято с контроля") == "closed"


# ════════════════════════════════════════════════════════════════
# normalize_balance_holder — главный нормализатор для дедупликации
# ════════════════════════════════════════════════════════════════
class TestNormalizeBalanceHolder:
    def test_invalid_to_none(self):
        for raw in [None, "", "  ", "—", "-", "н/д", "не указан"]:
            assert normalize_balance_holder(raw) is None

    def test_eloshki_to_quotes(self):
        """Ёлочки «» становятся прямыми кавычками "."""
        result = normalize_balance_holder('ГБУ «Жилищник района Кунцево»')
        assert '«' not in result
        assert '»' not in result
        assert '"' in result

    def test_multiple_spaces_collapsed(self):
        """Множественные пробелы → одинарный."""
        result = normalize_balance_holder('ГБУ  "Жилищник  района  Кунцево"')
        assert '  ' not in result

    def test_full_form_to_abbreviation(self):
        """Полная форма собственности → аббревиатура."""
        result = normalize_balance_holder('Государственное бюджетное учреждение "Жилищник района Кунцево"')
        assert result.startswith('ГБУ ')
        assert 'учреждение' not in result.lower()

    def test_prefix_uppercase(self):
        """Префикс формы собственности → верхний регистр."""
        assert normalize_balance_holder('гбу "Тест"').startswith('ГБУ ')
        assert normalize_balance_holder('ооо "Тест"').startswith('ООО ')

    def test_lowercase_name_title_cased(self):
        """Полностью строчное название получает Title Case с сохранением служебных слов."""
        result = normalize_balance_holder('гбу жилищник района кунцево')
        # Должно быть: Жилищник, района, Кунцево (служебное "района" остаётся строчным)
        assert 'Жилищник' in result
        assert 'Кунцево' in result
        # Проверяем что "района" не получило заглавную букву
        assert 'района' in result
        assert 'Района' not in result

    def test_abbreviations_preserved(self):
        """Аббревиатуры (ВАО, ЦАО) сохраняются в верхнем регистре."""
        result = normalize_balance_holder('гку "Дирекция ЖКХиБ ВАО"')
        assert 'ВАО' in result

    def test_deduplication(self):
        """Главный тест: 6 разных написаний одной организации → одна каноническая форма."""
        variations = [
            'ГБУ "Жилищник района Кунцево"',
            'ГБУ «Жилищник района Кунцево»',
            'ГБУ  "Жилищник  района  Кунцево"',
            'Государственное бюджетное учреждение "Жилищник района Кунцево"',
            'гбу жилищник района кунцево',
            'ГБУ "Жилищник района Кунцево"  ',
        ]
        normalized = {normalize_balance_holder(v) for v in variations}
        assert len(normalized) == 1, f"Ожидалась 1 каноническая форма, получили {len(normalized)}: {normalized}"

    def test_different_organizations_kept_separate(self):
        """Разные организации НЕ должны склеиваться."""
        a = normalize_balance_holder('ГБУ "Жилищник района Кунцево"')
        b = normalize_balance_holder('ГБУ "Жилищник района Тверской"')
        c = normalize_balance_holder('ГКУ "Дирекция ЖКХиБ ВАО"')
        assert a != b
        assert b != c
        assert a != c


# ════════════════════════════════════════════════════════════════
# normalize_person_name — ФИО инспекторов
# ════════════════════════════════════════════════════════════════
class TestNormalizePersonName:
    def test_invalid_to_none(self):
        for raw in [None, "", "—", "н/д"]:
            assert normalize_person_name(raw) is None

    def test_initials_space_removed(self):
        """«Иванов И. И.» → «Иванов И.И.»"""
        assert normalize_person_name('Иванов И. И.') == 'Иванов И.И.'
        assert normalize_person_name('Петров А. А. ') == 'Петров А.А.'

    def test_multiple_spaces(self):
        """Множественные пробелы внутри ФИО → одинарный."""
        assert normalize_person_name('Иванов   И.И.') == 'Иванов И.И.'

    def test_canonical_form_stable(self):
        """Уже канонические формы не должны меняться."""
        assert normalize_person_name('Иванов И.И.') == 'Иванов И.И.'

    def test_deduplication(self):
        """Разные написания одного ФИО → одна каноническая форма."""
        variations = ['Иванов И.И.', 'Иванов И. И.', 'Иванов  И.И.', 'Иванов И.И. ']
        normalized = {normalize_person_name(v) for v in variations}
        assert len(normalized) == 1


# ════════════════════════════════════════════════════════════════
# normalize_org_name — алиас для contractor/department
# ════════════════════════════════════════════════════════════════
class TestNormalizeOrgName:
    def test_same_as_balance_holder(self):
        """normalize_org_name работает так же как normalize_balance_holder."""
        raw = 'ГБУ «Тест»'
        assert normalize_org_name(raw) == normalize_balance_holder(raw)
