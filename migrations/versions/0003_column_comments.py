"""Описания всех колонок, которые остались без комментария в 0001–0002

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-16
"""
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None

C = {
    'ref.marketplace': {'marketplace_code': 'Код площадки: ozon, wb, ym, lemana', 'name': 'Название площадки'},
    'ref.legal_entity': {'legal_entity_id': 'Постоянный номер юрлица', 'name': 'Название юрлица',
                         'legal_form': 'ИП или ООО', 'note': 'Пояснения'},
    'ref.shop': {'shop_id': 'Постоянный номер магазина', 'marketplace_code': 'Площадка',
                 'legal_entity_id': 'Юрлицо, на котором открыт магазин', 'brand': 'Основной бренд магазина',
                 'is_active': 'Магазин работает', 'note': 'Пояснения'},
    'raw.api_response': {'response_id': 'Номер ответа', 'load_run_id': 'Каким запуском загружено (etl.load_run)',
                         'size_bytes': 'Размер исходного файла, байт', 'payload': 'Сам ответ API (jsonb)'},
    'core.product': {'product_id': 'Постоянный номер товара в базе', 'height_cm': 'Высота, см (для зеркал и дверей)',
                     'width_cm': 'Ширина, см', 'first_seen_at': 'Когда товар впервые появился в справочнике',
                     'last_seen_at': 'Последняя загрузка, в которой товар был в справочнике',
                     'updated_at': 'Когда последний раз менялись поля товара'},
    'core.listing': {'listing_id': 'Постоянный номер карточки в базе', 'shop_id': 'Магазин',
                     'name': 'Название карточки на площадке', 'category': 'Категория площадки',
                     'brand': 'Бренд в карточке', 'mp_status': 'Статус карточки на площадке как есть',
                     'barcodes': 'Штрихкоды карточки (у ЯМ «OZN<SKU>» — ссылка на карточку Ozon)',
                     'link_note': 'Пояснение к разбору артикула', 'first_seen_at': 'Когда карточка впервые попала в базу',
                     'updated_at': 'Когда последний раз менялись поля карточки'},
    'core.listing_offer_history': {'listing_id': 'Карточка', 'offer_id': 'Артикул продавца в этот период',
                                   'valid_from': 'С какого момента', 'valid_to': 'По какой момент; пусто — действует сейчас'},
    'etl.load_run': {'load_run_id': 'Номер запуска', 'started_at': 'Начало', 'finished_at': 'Окончание',
                     'message': 'Итог запуска или текст ошибки'},
}


def upgrade():
    for table, cols in C.items():
        for col, text in cols.items():
            op.execute(f"comment on column {table}.{col} is '{text}'")
    op.execute("comment on table etl.alembic_version is 'Текущая версия схемы (служебная таблица Alembic)'")


def downgrade():
    for table, cols in C.items():
        for col in cols:
            op.execute(f"comment on column {table}.{col} is null")
