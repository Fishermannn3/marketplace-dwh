"""Название магазина в Excel-справочнике номенклатуры отдельно от названия в базе

0006 переименовала магазин ЯМ в «ЯМ Бренд ООО» (юрлицо — ООО), а в справочнике и файле ручных правок он
«ЯМ 1». Загрузчик справочника сопоставлял карточки по short_name и отвязал 1 254 карточки ЯМ от товаров.
Теперь загрузчики, работающие с Excel, берут ref.shop.master_name.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-17
"""
from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    alter table ref.shop add column master_name text;
    update ref.shop set master_name = short_name;
    update ref.shop set master_name = 'ЯМ 1' where shop_id = 8;
    alter table ref.shop alter column master_name set not null, add unique (master_name);
    comment on column ref.shop.master_name is 'Как магазин назван в Excel-справочнике номенклатуры и файле ручных правок (колонка «Магазин»). По нему загрузчик справочника находит карточки';
    """)


def downgrade():
    op.execute("alter table ref.shop drop column master_name")
