"""initial schema

Базовая схема: districts, raions, violations, photos.
Эта миграция используется как стартовая точка — соответствует state
платформы на момент перехода на Alembic.

Создаваемые таблицы:
- districts (12 округов Москвы)
- raions (132+ районов)
- violations (главная таблица — нарушения ОАТИ)
- photos (загруженные пользователем фото к нарушениям)

После applying на пустой БД эквивалентна Base.metadata.create_all().

Revision ID: 0001_initial
Revises:
Create Date: 2026-05-27

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0001_initial'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # === Districts ===
    op.create_table(
        'districts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=10), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('full_name', sa.String(length=255), nullable=False),
        sa.Column('polygon_json', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code'),
    )
    op.create_index('ix_districts_code', 'districts', ['code'])

    # === Raions ===
    op.create_table(
        'raions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('osm_id', sa.String(length=50), nullable=True),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('district_id', sa.Integer(), nullable=True),
        sa.Column('polygon_json', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['district_id'], ['districts.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('osm_id'),
    )
    op.create_index('ix_raions_osm_id', 'raions', ['osm_id'])
    op.create_index('ix_raions_name', 'raions', ['name'])
    op.create_index('ix_raions_district_id', 'raions', ['district_id'])

    # === Violations ===
    op.create_table(
        'violations',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),

        # Идентификация
        sa.Column('violation_number', sa.String(length=50), nullable=True),
        sa.Column('cafap_number', sa.String(length=50), nullable=True),
        sa.Column('technical_id', sa.String(length=50), nullable=True),

        # Что произошло
        sa.Column('survey_result', sa.String(length=100), nullable=True),
        sa.Column('violation_name_ekn', sa.String(length=500), nullable=True),
        sa.Column('violation_name_other', sa.String(length=500), nullable=True),
        sa.Column('violation_kind', sa.String(length=100), nullable=True),
        sa.Column('violation_type', sa.String(length=50), nullable=True),
        sa.Column('criticality', sa.String(length=20), nullable=True),
        sa.Column('koap_article', sa.String(length=50), nullable=True),
        sa.Column('additional_feature', sa.String(length=255), nullable=True),
        sa.Column('by_camera_eczcd', sa.String(length=10), nullable=True),

        # Статус и сроки
        sa.Column('status', sa.String(length=100), nullable=False),
        sa.Column('survey_date', sa.DateTime(), nullable=True),
        sa.Column('fix_deadline', sa.Date(), nullable=True),
        sa.Column('control_deadline', sa.Date(), nullable=True),
        sa.Column('last_control_date', sa.Date(), nullable=True),
        sa.Column('last_fix_mark_date', sa.Date(), nullable=True),
        sa.Column('control_count', sa.Integer(), nullable=True),

        # Кто и где
        sa.Column('department', sa.String(length=255), nullable=True),
        sa.Column('responsible_person', sa.String(length=255), nullable=True),
        sa.Column('object_name', sa.String(length=500), nullable=True),
        sa.Column('object_kind', sa.String(length=255), nullable=True),
        sa.Column('object_element', sa.String(length=255), nullable=True),
        sa.Column('address', sa.String(length=500), nullable=True),
        sa.Column('raion', sa.String(length=255), nullable=True),
        sa.Column('okrug_text', sa.String(length=255), nullable=True),
        sa.Column('object_external_id', sa.String(length=50), nullable=True),
        sa.Column('unom', sa.String(length=50), nullable=True),
        sa.Column('balance_holder', sa.String(length=500), nullable=True),
        sa.Column('customer', sa.String(length=500), nullable=True),
        sa.Column('contractor', sa.String(length=500), nullable=True),
        sa.Column('grbs', sa.String(length=500), nullable=True),
        sa.Column('data_source', sa.String(length=100), nullable=True),

        # Геопозиция — NULL допустим (строки без GPS сохраняются)
        sa.Column('lat', sa.Float(), nullable=True),
        sa.Column('lon', sa.Float(), nullable=True),
        sa.Column('district_id', sa.Integer(), nullable=True),

        # Тексты
        sa.Column('violator_comment', sa.Text(), nullable=True),
        sa.Column('report_text', sa.Text(), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('comment', sa.Text(), nullable=True),

        # Фото-URL
        sa.Column('photo_violation_url', sa.String(length=500), nullable=True),
        sa.Column('photo_fix_url', sa.String(length=500), nullable=True),
        sa.Column('photo_control_url', sa.String(length=500), nullable=True),

        # Системное
        sa.Column('norm_status', sa.String(length=20), nullable=False, server_default='violation'),
        sa.Column('h3_8', sa.String(length=20), nullable=True),
        sa.Column('h3_9', sa.String(length=20), nullable=True),
        sa.Column('h3_10', sa.String(length=20), nullable=True),
        sa.Column('inferred_cluster_id', sa.Integer(), nullable=True),
        sa.Column('street_norm', sa.String(length=255), nullable=True),
        sa.Column('raion_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),

        sa.ForeignKeyConstraint(['district_id'], ['districts.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['raion_id'], ['raions.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('technical_id'),
    )

    # Индексы — все поля для быстрых WHERE/GROUP BY
    op.create_index('ix_violations_violation_number', 'violations', ['violation_number'])
    op.create_index('ix_violations_violation_name_ekn', 'violations', ['violation_name_ekn'])
    op.create_index('ix_violations_violation_kind', 'violations', ['violation_kind'])
    op.create_index('ix_violations_criticality', 'violations', ['criticality'])
    op.create_index('ix_violations_status', 'violations', ['status'])
    op.create_index('ix_violations_survey_date', 'violations', ['survey_date'])
    op.create_index('ix_violations_fix_deadline', 'violations', ['fix_deadline'])
    op.create_index('ix_violations_department', 'violations', ['department'])
    op.create_index('ix_violations_responsible_person', 'violations', ['responsible_person'])
    op.create_index('ix_violations_object_kind', 'violations', ['object_kind'])
    op.create_index('ix_violations_object_element', 'violations', ['object_element'])
    op.create_index('ix_violations_raion', 'violations', ['raion'])
    op.create_index('ix_violations_balance_holder', 'violations', ['balance_holder'])
    op.create_index('ix_violations_contractor', 'violations', ['contractor'])
    op.create_index('ix_violations_data_source', 'violations', ['data_source'])
    op.create_index('ix_violations_lat', 'violations', ['lat'])
    op.create_index('ix_violations_lon', 'violations', ['lon'])
    op.create_index('ix_violations_district_id', 'violations', ['district_id'])
    op.create_index('ix_violations_norm_status', 'violations', ['norm_status'])
    op.create_index('ix_violations_h3_8', 'violations', ['h3_8'])
    op.create_index('ix_violations_h3_9', 'violations', ['h3_9'])
    op.create_index('ix_violations_h3_10', 'violations', ['h3_10'])
    op.create_index('ix_violations_inferred_cluster_id', 'violations', ['inferred_cluster_id'])
    op.create_index('ix_violations_street_norm', 'violations', ['street_norm'])
    op.create_index('ix_violations_raion_id', 'violations', ['raion_id'])

    # Композитные индексы для частых запросов
    op.create_index('idx_violations_okrug_status', 'violations', ['raion', 'status'])
    op.create_index('idx_violations_kind_dept', 'violations', ['object_kind', 'department'])

    # === Photos ===
    op.create_table(
        'photos',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('violation_id', sa.Integer(), nullable=False),
        sa.Column('filename', sa.String(length=255), nullable=False),
        sa.Column('original_name', sa.String(length=500), nullable=True),
        sa.Column('mime_type', sa.String(length=100), nullable=True),
        sa.Column('size_bytes', sa.Integer(), nullable=True),
        sa.Column('category', sa.String(length=50), nullable=True),
        sa.Column('uploaded_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['violation_id'], ['violations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_photos_violation_id', 'photos', ['violation_id'])


def downgrade() -> None:
    """Полный откат до пустой БД. Используется только при сбросе."""
    op.drop_table('photos')
    op.drop_table('violations')
    op.drop_table('raions')
    op.drop_table('districts')
