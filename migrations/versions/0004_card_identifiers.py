"""Карточка с постоянным card_id и историей внешних идентификаторов

Было: core.listing с ключом (shop_id, mp_key), где для ЯМ mp_key = артикул продавца. Проверка по снимкам
27.10–16.11 показала 1 001 смену артикула ЯМ при том же marketSku — каждая создала бы новую карточку.
Стало: core.card (card_id выдаёт база) + core.card_identifier — все внешние ID и артикулы карточки
с периодами действия; карточка ищется по идентификаторам в порядке ref.card_id_type.match_priority.

Данные карточек не переносятся: они пересобираются из raw.api_response скриптом etl/rebuild_cards.py
(на 16.11 на карточки ещё ничего не ссылается). Товары core.product не затрагиваются.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-16
"""
from alembic import op

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    drop view core.v_product_shops;
    drop view core.v_listing;
    drop table core.listing_offer_history;
    drop table core.listing;

    create table ref.card_id_type (
        id_type          text primary key,
        marketplace_code text not null references ref.marketplace,
        name             text not null,
        match_priority   smallint,
        is_unique        boolean not null,
        note             text
    );
    comment on table  ref.card_id_type is 'Какие идентификаторы бывают у карточки на каждой площадке и по каким из них карточка узнаётся при загрузке';
    comment on column ref.card_id_type.id_type          is 'Код идентификатора';
    comment on column ref.card_id_type.marketplace_code is 'Площадка';
    comment on column ref.card_id_type.name             is 'Что это';
    comment on column ref.card_id_type.match_priority   is 'Порядок поиска карточки: 1 — первым; пусто — только хранится в истории, для поиска не используется';
    comment on column ref.card_id_type.is_unique        is 'Одно значение — одна карточка в магазине. Неуникальный ID узнаёт карточку, только если значение однозначно';
    comment on column ref.card_id_type.note             is 'Почему так';
    insert into ref.card_id_type values
        ('ozon_product_id', 'ozon', 'product_id Ozon', 1, true, 'Не меняется у карточки. Новый product_id — новая карточка, даже с тем же артикулом'),
        ('ozon_sku',        'ozon', 'SKU Ozon',        2, true, 'Запасной: на случай, если product_id не пришёл'),
        ('ozon_offer_id',   'ozon', 'Артикул продавца Ozon', null, true, 'Меняется (155 раз за 27.10–16.11); один и тот же артикул бывал у разных карточек'),
        ('wb_nm_id',        'wb',   'nmID (артикул WB)', 1, true, 'Не меняется у карточки'),
        ('wb_imt_id',       'wb',   'imtID (объединённая карточка WB)', null, false, 'Общий для склеенных карточек — не уникален'),
        ('wb_vendor_code',  'wb',   'Артикул продавца WB', null, true, 'Меняется (279 раз за 27.10–16.11)'),
        ('ym_market_sku',   'ym',   'marketSku (карточка Маркета)', 1, false, 'Сохраняется при смене артикула (1 001 раз за 27.10–16.11), но бывает пустым, переназначается Маркетом (11 раз) и бывает общим у нескольких артикулов (9–17 в снимке)'),
        ('ym_offer_id',     'ym',   'Артикул продавца ЯМ (offerId)', 2, true, 'Запасной: когда marketSku пустой, общий или переназначен Маркетом');

    create table core.card (
        card_id        bigint generated always as identity primary key,
        shop_id        smallint not null references ref.shop,
        offer_id       text not null,
        mp_sku         text,
        mp_product_id  text,
        name           text,
        category       text,
        brand          text,
        is_archived    boolean not null,
        is_hidden      boolean not null default false,
        mp_status      text,
        barcodes       text[] not null default '{}',
        product_id     integer references core.product,
        link_basis      text,
        link_confidence text,
        link_note       text,
        first_seen_at  timestamptz not null,
        last_seen_at   timestamptz not null,
        updated_at     timestamptz not null default now()
    );
    create index on core.card (shop_id);
    create index on core.card (product_id);
    create index on core.card (offer_id);
    comment on table  core.card is 'Карточка товара в магазине. card_id выдаёт база один раз; смена артикула или внешнего ID карточку не меняет — меняется строка в core.card_identifier';
    comment on column core.card.card_id         is 'Постоянный номер карточки внутри компании';
    comment on column core.card.shop_id         is 'Магазин';
    comment on column core.card.offer_id        is 'Артикул продавца на сегодня (история — core.card_identifier)';
    comment on column core.card.mp_sku          is 'SKU площадки на сегодня: Ozon SKU, WB nmID, ЯМ marketSku';
    comment on column core.card.mp_product_id   is 'Ozon product_id / WB imtID на сегодня';
    comment on column core.card.name            is 'Название карточки на площадке';
    comment on column core.card.category        is 'Категория площадки';
    comment on column core.card.brand           is 'Бренд в карточке';
    comment on column core.card.is_archived     is 'В архиве Ozon / в корзине WB / в архиве ЯМ';
    comment on column core.card.is_hidden       is 'Не архив, но скрыта: Ozon «Убран из продажи», ЯМ все кампании отключены автоматически';
    comment on column core.card.mp_status       is 'Статус карточки на площадке как есть';
    comment on column core.card.barcodes        is 'Штрихкоды (у ЯМ «OZN<SKU>» — ссылка на карточку Ozon)';
    comment on column core.card.product_id      is 'Какой это внутренний товар; пусто — не сопоставлена';
    comment on column core.card.link_basis      is 'Основание связи с товаром: размер+цвет+линейка, артикул/штрихкод';
    comment on column core.card.link_confidence is 'Уверенность разбора артикула: точно / из названия / проверить / не разобран';
    comment on column core.card.link_note       is 'Пояснение к разбору артикула';
    comment on column core.card.first_seen_at   is 'Первый снимок каталога, в котором карточка была';
    comment on column core.card.last_seen_at    is 'Последний снимок каталога, в котором карточка была';
    comment on column core.card.updated_at      is 'Когда последний раз менялись поля карточки';

    create table core.card_identifier (
        card_id     bigint not null references core.card,
        shop_id     smallint not null references ref.shop,
        id_type     text not null references ref.card_id_type,
        value       text not null,
        valid_from  timestamptz not null,
        valid_to    timestamptz,
        load_run_id bigint references etl.load_run,
        primary key (card_id, id_type, valid_from),
        check (valid_to is null or valid_to > valid_from)
    );
    create unique index card_identifier_active_uq on core.card_identifier (shop_id, id_type, value)
        where valid_to is null and id_type not in ('wb_imt_id', 'ym_market_sku');
    create index on core.card_identifier (id_type, value);
    comment on table  core.card_identifier is 'История артикулов и внешних ID карточки: что было, с какого и по какой снимок. Старый заказ со старым артикулом находит карточку здесь';
    comment on column core.card_identifier.card_id     is 'Карточка';
    comment on column core.card_identifier.shop_id     is 'Магазин (для уникальности: один действующий ID — одна карточка в магазине)';
    comment on column core.card_identifier.id_type     is 'Вид идентификатора (ref.card_id_type)';
    comment on column core.card_identifier.value       is 'Значение';
    comment on column core.card_identifier.valid_from  is 'Снимок, с которого значение действует';
    comment on column core.card_identifier.valid_to    is 'Снимок, в котором значение сменилось; пусто — действует сейчас';
    comment on column core.card_identifier.load_run_id is 'Запуск загрузки, который записал строку';

    create view core.v_card as
    select c.card_id, s.short_name as shop, s.marketplace_code as marketplace, c.offer_id, c.mp_sku, c.mp_product_id,
           c.name, c.category, c.is_archived, c.is_hidden, c.mp_status,
           p.product_id, p.internal_code, p.product_group, p.line, p.height_cm, p.width_cm, p.color,
           c.link_basis, c.link_confidence, c.link_note, c.first_seen_at, c.last_seen_at,
           (select count(*) from core.card_identifier i where i.card_id = c.card_id and i.valid_to is not null) as id_changes
    from core.card c
    join ref.shop s using (shop_id)
    left join core.product p using (product_id);
    comment on view core.v_card is 'Карточки с магазином, внутренним товаром и числом смен ID — для DBeaver и Power BI';

    create view core.v_card_identifier as
    select i.card_id, s.short_name as shop, i.id_type, t.name as id_name, i.value, i.valid_from, i.valid_to,
           i.valid_to is null as is_current
    from core.card_identifier i
    join ref.shop s using (shop_id)
    join ref.card_id_type t using (id_type);
    comment on view core.v_card_identifier is 'История идентификаторов карточек в читаемом виде';

    create view core.v_product_shops as
    select p.product_id, p.internal_code, p.product_group, p.is_active, p.status_all_mp,
           count(c.card_id) as cards,
           count(c.card_id) filter (where not c.is_archived) as active_cards,
           count(distinct s.marketplace_code) filter (where not c.is_archived) as active_marketplaces,
           string_agg(distinct s.short_name, ', ' order by s.short_name) filter (where not c.is_archived) as active_shops
    from core.product p
    left join core.card c using (product_id)
    left join ref.shop s using (shop_id)
    where not p.is_retired
    group by p.product_id;
    comment on view core.v_product_shops is 'Товар и в каких магазинах у него есть живые карточки';
    """)


def downgrade():
    op.execute("""
    drop view core.v_product_shops;
    drop view core.v_card_identifier;
    drop view core.v_card;
    drop table core.card_identifier;
    drop table core.card;
    drop table ref.card_id_type;
    """)
    # возврат к структуре 0002 (без данных — их пересобирает загрузчик той версии)
    src = open(__file__.replace('0004_card_identifiers', '0002_core_catalog'), encoding='utf-8').read()
    sql = src.split('op.execute("""', 1)[1].split('""")', 1)[0]
    op.execute(sql[sql.index('create table core.listing ('):])
