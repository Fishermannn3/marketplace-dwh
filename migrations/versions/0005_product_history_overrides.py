"""Товар узнаётся по карточкам, история внутреннего артикула; ручное добавление и исключение

17.11 Ozon переименовал пледы (1.5П1ВАФ/бирюз -> ВафляПок-135*200-бирюз), и у ~130 товаров сменился
внутренний артикул в справочнике. Раньше товар в базе узнавался только по internal_code — получили бы новые
product_id и разрыв истории. Теперь загрузчик узнаёт товар по его карточкам (core.card.product_id), а смену
артикула пишет в core.product_code_history.

Плюс ручные правки справочника (файл «Ручные правки справочника.xlsx»):
- core.product.source — откуда товар: с маркетплейсов или добавлен вручную;
- core.product.is_excluded / core.card.is_excluded — исключён из рабочего справочника вручную.
  Строки не удаляются, чтобы не терять историю продаж.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-17
"""
from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    alter table core.product
        add column source text not null default 'мп' check (source in ('мп', 'вручную')),
        add column is_excluded boolean not null default false,
        add column exclude_reason text;
    comment on column core.product.source         is 'мп — собран из карточек маркетплейсов; вручную — добавлен на листе «Добавить товары» файла ручных правок';
    comment on column core.product.is_excluded    is 'Исключён из рабочего справочника вручную (лист «Убрать товары»). Строка остаётся ради истории';
    comment on column core.product.exclude_reason is 'Причина исключения из файла ручных правок';

    alter table core.card
        add column is_excluded boolean not null default false,
        add column exclude_reason text;
    comment on column core.card.is_excluded    is 'Исключена из справочника вручную (лист «Убрать карточки»): не привязывается к товару';
    comment on column core.card.exclude_reason is 'Причина исключения из файла ручных правок';

    create table core.product_code_history (
        product_id    integer not null references core.product,
        internal_code text not null,
        valid_from    timestamptz not null,
        valid_to      timestamptz,
        load_run_id   bigint references etl.load_run,
        primary key (product_id, valid_from),
        check (valid_to is null or valid_to > valid_from)
    );
    create index on core.product_code_history (internal_code);
    comment on table  core.product_code_history is 'Какой внутренний артикул был у товара и когда. Товар узнаётся по карточкам, поэтому смена артикула в справочнике не создаёт новый товар';
    comment on column core.product_code_history.product_id    is 'Товар';
    comment on column core.product_code_history.internal_code is 'Внутренний артикул в этот период';
    comment on column core.product_code_history.valid_from    is 'С какой загрузки';
    comment on column core.product_code_history.valid_to      is 'До какой загрузки; пусто — действует сейчас';
    comment on column core.product_code_history.load_run_id   is 'Запуск загрузки, записавший строку';

    insert into core.product_code_history (product_id, internal_code, valid_from)
    select product_id, internal_code, first_seen_at from core.product;

    drop view core.v_product_shops;
    create view core.v_product_shops as
    select p.product_id, p.internal_code, p.product_group, p.is_active, p.status_all_mp, p.source,
           count(c.card_id) as cards,
           count(c.card_id) filter (where not c.is_archived) as active_cards,
           count(distinct s.marketplace_code) filter (where not c.is_archived) as active_marketplaces,
           string_agg(distinct s.short_name, ', ' order by s.short_name) filter (where not c.is_archived) as active_shops
    from core.product p
    left join core.card c on c.product_id = p.product_id and not c.is_excluded
    left join ref.shop s using (shop_id)
    where not p.is_retired and not p.is_excluded
    group by p.product_id;
    comment on view core.v_product_shops is 'Товар рабочего справочника и в каких магазинах у него есть живые карточки';

    drop view core.v_card;
    create view core.v_card as
    select c.card_id, s.short_name as shop, s.marketplace_code as marketplace, c.offer_id, c.mp_sku, c.mp_product_id,
           c.name, c.category, c.is_archived, c.is_hidden, c.mp_status, c.is_excluded, c.exclude_reason,
           p.product_id, p.internal_code, p.product_group, p.line, p.height_cm, p.width_cm, p.color, p.is_excluded as product_excluded,
           c.link_basis, c.link_confidence, c.link_note, c.first_seen_at, c.last_seen_at,
           (select count(*) from core.card_identifier i where i.card_id = c.card_id and i.valid_to is not null) as id_changes
    from core.card c
    join ref.shop s using (shop_id)
    left join core.product p using (product_id);
    comment on view core.v_card is 'Карточки с магазином, внутренним товаром и числом смен ID — для DBeaver и Power BI';
    """)


def downgrade():
    op.execute("""
    drop view core.v_card;
    drop view core.v_product_shops;
    drop table core.product_code_history;
    alter table core.card drop column exclude_reason, drop column is_excluded;
    alter table core.product drop column exclude_reason, drop column is_excluded, drop column source;

    create view core.v_card as
    select c.card_id, s.short_name as shop, s.marketplace_code as marketplace, c.offer_id, c.mp_sku, c.mp_product_id,
           c.name, c.category, c.is_archived, c.is_hidden, c.mp_status,
           p.product_id, p.internal_code, p.product_group, p.line, p.height_cm, p.width_cm, p.color,
           c.link_basis, c.link_confidence, c.link_note, c.first_seen_at, c.last_seen_at,
           (select count(*) from core.card_identifier i where i.card_id = c.card_id and i.valid_to is not null) as id_changes
    from core.card c
    join ref.shop s using (shop_id)
    left join core.product p using (product_id);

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
    """)
