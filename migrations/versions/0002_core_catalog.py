"""Справочник номенклатуры: товары, карточки маркетплейсов, история артикулов

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-16
"""
from alembic import op

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    create table core.product (
        product_id     integer generated always as identity primary key,
        internal_code  text not null unique,
        mp_code        text,
        product_group  text not null,
        line           text,
        height_cm      numeric(6, 1),
        width_cm       numeric(6, 1),
        color          text,
        is_active      boolean not null,
        status_all_mp  text,
        check_note     text,
        is_retired     boolean not null default false,
        first_seen_at  timestamptz not null default now(),
        last_seen_at   timestamptz not null default now(),
        updated_at     timestamptz not null default now()
    );
    comment on table  core.product is 'Внутренний товар. product_id выдаётся базой один раз и больше не меняется; связь с прошлыми загрузками — по internal_code';
    comment on column core.product.internal_code is 'Внутренний артикул, уникальный: NAS-170x70-BL-I, SETA13 …';
    comment on column core.product.mp_code       is 'Артикул, под которым товар живёт на площадках (если есть общий)';
    comment on column core.product.product_group is 'Группа: Зеркала, Пледы и покрывала, Двери-купе, Вакуумные пакеты …';
    comment on column core.product.line          is 'Линейка зеркал: NAS — настенное, NAP — напольное, LED-FR, KR …';
    comment on column core.product.color         is 'Цвет рамы: BL, WT, GL, SL, SH, DUB, KOR, VENGE; для LED — рама x подсветка';
    comment on column core.product.is_active     is 'Есть хотя бы одна карточка не в архиве / не в корзине';
    comment on column core.product.status_all_mp is 'Статус по всем площадкам: продаётся / скрыт / архив';
    comment on column core.product.check_note    is 'Что проверить в сопоставлении (из справочника номенклатуры)';
    comment on column core.product.is_retired    is 'Товара больше нет в справочнике номенклатуры. Строка не удаляется, чтобы не терять историю продаж';

    create table core.listing (
        listing_id      bigint generated always as identity primary key,
        shop_id         smallint not null references ref.shop,
        mp_key          text not null,
        mp_sku          text,
        offer_id        text not null,
        mp_product_id   text,
        name            text,
        category        text,
        brand           text,
        is_archived     boolean not null,
        is_hidden       boolean not null default false,
        mp_status       text,
        barcodes        text[] not null default '{}',
        product_id      integer references core.product,
        link_basis      text,
        link_confidence text,
        link_note       text,
        first_seen_at   timestamptz not null default now(),
        last_seen_at    timestamptz not null default now(),
        updated_at      timestamptz not null default now(),
        unique (shop_id, mp_key)
    );
    create index on core.listing (product_id);
    create index on core.listing (offer_id);
    comment on table  core.listing is 'Карточка товара в магазине. Одна строка на карточку; при переименовании артикула строка та же (ключ mp_key)';
    comment on column core.listing.mp_key          is 'Постоянный ключ карточки в магазине: Ozon — SKU, WB — nmID, ЯМ — артикул продавца (marketSku бывает пустым)';
    comment on column core.listing.mp_sku          is 'SKU площадки: Ozon SKU, WB nmID, ЯМ marketSku';
    comment on column core.listing.offer_id        is 'Артикул продавца в магазине на сегодня (может меняться — история в core.listing_offer_history)';
    comment on column core.listing.mp_product_id   is 'Внутренний ID товара площадки: Ozon product_id, WB imtID';
    comment on column core.listing.is_archived     is 'В архиве Ozon / в корзине WB / в архиве ЯМ';
    comment on column core.listing.is_hidden       is 'Не архив, но скрыта: Ozon «Убран из продажи», ЯМ все кампании отключены автоматически';
    comment on column core.listing.product_id      is 'Какой это внутренний товар; пусто — карточка не сопоставлена';
    comment on column core.listing.link_basis      is 'Основание связи с товаром: размер+цвет+линейка, артикул/штрихкод';
    comment on column core.listing.link_confidence is 'Уверенность разбора артикула: точно / из названия / проверить / не разобран';
    comment on column core.listing.last_seen_at    is 'Когда карточка последний раз была в выгрузке магазина';

    create table core.listing_offer_history (
        listing_id bigint not null references core.listing,
        offer_id   text not null,
        valid_from timestamptz not null,
        valid_to   timestamptz,
        primary key (listing_id, valid_from)
    );
    comment on table core.listing_offer_history is 'Какой артикул продавца был у карточки и когда. Нужен, чтобы старые заказы и начисления со старым артикулом попадали на тот же товар';

    create view core.v_listing as
    select l.listing_id, s.short_name as shop, s.marketplace_code as marketplace, l.offer_id, l.mp_sku,
           l.name, l.category, l.is_archived, l.is_hidden, l.mp_status,
           p.product_id, p.internal_code, p.product_group, p.line, p.height_cm, p.width_cm, p.color,
           l.link_basis, l.link_confidence, l.link_note, l.last_seen_at
    from core.listing l
    join ref.shop s using (shop_id)
    left join core.product p using (product_id);
    comment on view core.v_listing is 'Карточки с названием магазина и внутренним товаром — для просмотра в DBeaver и Power BI';

    create view core.v_product_shops as
    select p.product_id, p.internal_code, p.product_group, p.is_active, p.status_all_mp,
           count(l.listing_id) as listings,
           count(l.listing_id) filter (where not l.is_archived) as active_listings,
           count(distinct s.marketplace_code) filter (where not l.is_archived) as active_marketplaces,
           string_agg(distinct s.short_name, ', ' order by s.short_name) filter (where not l.is_archived) as active_shops
    from core.product p
    left join core.listing l using (product_id)
    left join ref.shop s using (shop_id)
    where not p.is_retired
    group by p.product_id;
    comment on view core.v_product_shops is 'Товар и в каких магазинах у него есть живые карточки';
    """)


def downgrade():
    op.execute("""
    drop view core.v_product_shops;
    drop view core.v_listing;
    drop table core.listing_offer_history;
    drop table core.listing;
    drop table core.product;
    """)
