"""add owner_id to violations (multi-tenancy / личные кабинеты)

Каждое нарушение принадлежит пользователю который его загрузил.
Все запросы фильтруются по owner_id — полная изоляция данных.

Существующие нарушения без владельца удаляются (по решению: каждый
зальёт своё заново). Геоданные (districts/raions) общие, не трогаются.

Revision ID: 0005_owner
Revises: 0004_audit
Create Date: 2026-05-31

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '0005_owner'
down_revision: Union[str, None] = '0004_audit'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Удаляем все нарушения без владельца — переход на изоляцию по кабинетам.
    # Геоданные (districts, raions) НЕ трогаем — они общие для всех.
    op.execute("DELETE FROM violations")

    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    # Колонка владельца + индекс — работает на всех СУБД.
    op.add_column('violations', sa.Column('owner_id', sa.Integer(), nullable=True))
    op.create_index('ix_violations_owner_id', 'violations', ['owner_id'])

    # FK на users. На SQLite FK через ALTER не поддерживается, а сам SQLite
    # его и не применяет без PRAGMA — поэтому на SQLite FK пропускаем (изоляция
    # кабинетов держится на owner_id-фильтрах в коде). На Postgres создаём
    # полноценный FK с каскадным удалением.
    if not is_sqlite:
        op.create_foreign_key(
            'fk_violations_owner', 'violations', 'users',
            ['owner_id'], ['id'], ondelete='CASCADE'
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        op.drop_constraint('fk_violations_owner', 'violations', type_='foreignkey')
    op.drop_index('ix_violations_owner_id', table_name='violations')
    op.drop_column('violations', 'owner_id')
