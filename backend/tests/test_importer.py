"""
Тесты импортёра Excel-выгрузок: что нормализаторы применяются,
дубликаты по technical_id отсеиваются, грязные данные приводятся к канонике.
"""
import io
import pytest
import pandas as pd


pytestmark = pytest.mark.integration


def make_excel_bytes(rows: list[dict]) -> bytes:
    """Создаёт Excel-байты с заданными строками для импорта."""
    df = pd.DataFrame(rows)
    buf = io.BytesIO()
    df.to_excel(buf, index=False, engine='openpyxl')
    return buf.getvalue()


class TestImporterNormalization:
    """Проверка что импортёр прогоняет данные через нормализаторы."""

    def test_balance_holder_normalized_on_import(self, db_with_districts):
        """6 разных написаний → 1 каноническая форма в БД."""
        from app.services.importer import import_dataframe

        rows = [
            {
                'Координаты GPS': '55.77, 37.62',
                'Статус': 'На устранении',
                'Балансодержатель': bh,
                'Технический ID': f'test-{i}',
            }
            for i, bh in enumerate([
                'ГБУ "Жилищник района Тверской"',
                'ГБУ «Жилищник района Тверской»',
                'ГБУ  "Жилищник  района  Тверской"',
                'Государственное бюджетное учреждение "Жилищник района Тверской"',
                'гбу жилищник района тверской',
                'ГБУ "Жилищник района Тверской"  ',
            ])
        ]
        df = pd.DataFrame(rows)
        result = import_dataframe(db_with_districts, df)
        # Все 6 должны импортироваться
        assert result['imported'] == 6

        # Но в БД будет одна каноническая форма
        from app.models import Violation
        unique_bh = {v.balance_holder for v in db_with_districts.query(Violation).all()}
        assert len(unique_bh) == 1, \
            f"Ожидалась 1 каноническая форма balance_holder, получили: {unique_bh}"

    def test_violation_type_normalized_on_import(self, db_with_districts):
        """простое/Простое/ПРОСТОЕ → 'Простое' в БД."""
        from app.services.importer import import_dataframe

        rows = [
            {
                'Координаты GPS': '55.77, 37.62',
                'Статус': 'На устранении',
                'Тип нарушения': t,
                'Технический ID': f'test-{i}',
            }
            for i, t in enumerate(['простое', 'ПРОСТОЕ', 'Простое', 'грубое', 'ГРУБОЕ'])
        ]
        df = pd.DataFrame(rows)
        result = import_dataframe(db_with_districts, df)
        assert result['imported'] == 5

        from app.models import Violation
        types = {v.violation_type for v in db_with_districts.query(Violation).all()}
        assert types == {'Простое', 'Грубое'}, \
            f"Ожидались только 'Простое' и 'Грубое', получили: {types}"


class TestImporterSkipping:
    """Тесты на пропуск строк."""

    def test_saves_rows_without_gps(self, db_with_districts):
        """Строки без координат теперь СОХРАНЯЮТСЯ (раньше пропускались).
        Они не появятся на карте, но учтены во всей негеографической статистике."""
        from app.services.importer import import_dataframe

        rows = [
            {'Координаты GPS': '55.77, 37.62', 'Статус': 'На устранении', 'Технический ID': 'has-gps'},
            {'Координаты GPS': '', 'Статус': 'На устранении', 'Технический ID': 'no-gps-1'},
            {'Координаты GPS': None, 'Статус': 'На устранении', 'Технический ID': 'no-gps-2'},
        ]
        df = pd.DataFrame(rows)
        result = import_dataframe(db_with_districts, df)
        # Теперь все 3 импортируются
        assert result['imported'] == 3
        # 2 без координат — счётчик
        assert result['no_gps_count'] == 2
        # skipped только настоящие пропуски (дубли, ошибки)
        assert result['skipped'] == 0

        # Проверим что 2 записи без lat/lon действительно в БД
        from app.models import Violation
        no_gps = db_with_districts.query(Violation).filter(Violation.lat.is_(None)).all()
        assert len(no_gps) == 2

    def test_skips_duplicates_by_technical_id(self, db_with_districts):
        """Строки с уже существующим technical_id пропускаются."""
        from app.services.importer import import_dataframe

        rows = [
            {'Координаты GPS': '55.77, 37.62', 'Статус': 'На устранении', 'Технический ID': 'dup-1'},
            {'Координаты GPS': '55.77, 37.62', 'Статус': 'На устранении', 'Технический ID': 'dup-1'},
            {'Координаты GPS': '55.77, 37.62', 'Статус': 'На устранении', 'Технический ID': 'unique'},
        ]
        df = pd.DataFrame(rows)
        result = import_dataframe(db_with_districts, df)
        # Из 3 строк должно импортироваться 2 (один дубль отсеялся)
        assert result['imported'] == 2
        assert result['skipped'] == 1


class TestImporterGeoAttachment:
    """После импорта точки должны быть привязаны к округам/районам."""

    def test_violation_in_tverskoy_attached_to_district_and_raion(self, db_with_districts):
        from app.services.importer import import_dataframe

        rows = [{
            'Координаты GPS': '55.77, 37.62',  # центр Тверского
            'Статус': 'На устранении',
            'Технический ID': 'geo-test',
        }]
        df = pd.DataFrame(rows)
        result = import_dataframe(db_with_districts, df)
        assert result['imported'] == 1

        from app.models import Violation
        v = db_with_districts.query(Violation).first()
        assert v.district_id == 1  # ЦАО
        assert v.raion_id == 1     # Тверской
