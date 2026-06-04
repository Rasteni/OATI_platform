"""add user_layers table (пользовательские гео-слои)

Revision ID: 0006_layers
Revises: 0005_owner
Create Date: 2026-06-03

Таблица для пользовательских слоёв (полигоны/точки из GeoJSON или CSV).
FK на users задаётся внутри create_table — SQLite это поддерживает
(в отличие от ADD CONSTRAINT через ALTER, который ломал миграцию 0005).
"""
from typing import Union

from alembic import op
import sqlalchemy as sa


revision: str = '0006_layers'
down_revision: Union[str, None] = '0005_owner'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'user_layers',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('geometry_type', sa.String(length=20), nullable=False, server_default='polygon'),
        sa.Column('geojson_data', sa.Text(), nullable=False),
        sa.Column('feature_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('color', sa.String(length=20), nullable=True),
        sa.Column('is_visible', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_user_layers_owner_id', 'user_layers', ['owner_id'])


def downgrade() -> None:
    op.drop_index('ix_user_layers_owner_id', table_name='user_layers')
    op.drop_table('user_layers')
