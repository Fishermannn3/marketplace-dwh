"""Индексы на ссылки в сырьё (source_response_id): без них удаление и проверка строк raw.api_response
перебирает все позиции заказов и события продаж на каждую строку

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-27
"""
from alembic import op

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    create index if not exists order_item_source_response_idx on core.order_item (source_response_id);
    create index if not exists sale_event_source_response_idx on core.sale_event (source_response_id);
    create index if not exists fin_line_source_response_idx on core.fin_line (source_response_id);
    """)


def downgrade():
    op.execute("""
    drop index core.order_item_source_response_idx; drop index core.sale_event_source_response_idx;
    drop index core.fin_line_source_response_idx;
    """)
