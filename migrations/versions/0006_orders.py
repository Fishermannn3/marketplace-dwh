"""Этап 2: заказы и продажи

- raw.api_response.record_key — ключ записи, когда в строке не ответ целиком, а одна запись (отправление Ozon,
  заказ ЯМ, строка статистики WB). Заказы хранятся по одной записи: при ежедневной перезагрузке последних
  недель неизменившиеся заказы не копятся (тот же sha256), а изменившиеся ложатся новой версией.
- ref.order_status — статусы площадок и в какую группу они входят (в работе / выкуплен / отменён / возврат).
- core.order_item — позиция заказа: один товар в одном отправлении (Ozon), заказе (ЯМ) или srid (WB).
- core.order_item_status_history — смены статуса, которые видела база.
- core.sale_event — выкупы и возвраты покупателей с датой (пока WB «Продажи»; Ozon и ЯМ — этап 3 из финансов).
- etl.watermark — до какой записи raw уже разобрано, с какой даты просить у API дальше.
- ЯМ: магазин принадлежит ООО «Бренд» (ИНН 5001148070 в отчётах о реализации), а не ИП А.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-17
"""
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None

STATUSES = [
    # Ozon (FBS и FBO)
    ('ozon', 'awaiting_registration', 'ожидает регистрации', 'в работе'),
    ('ozon', 'acceptance_in_progress', 'идёт приёмка', 'в работе'),
    ('ozon', 'awaiting_approve', 'ожидает подтверждения', 'в работе'),
    ('ozon', 'awaiting_packaging', 'ожидает упаковки', 'в работе'),
    ('ozon', 'awaiting_deliver', 'ожидает отгрузки', 'в работе'),
    ('ozon', 'awaiting_verification', 'на проверке', 'в работе'),
    ('ozon', 'sent_by_seller', 'отправлен продавцом', 'в работе'),
    ('ozon', 'driver_pickup', 'у водителя', 'в работе'),
    ('ozon', 'not_accepted', 'не принят на сортировочном центре', 'в работе'),
    ('ozon', 'delivering', 'доставляется', 'в работе'),
    ('ozon', 'arbitration', 'арбитраж', 'в работе'),
    ('ozon', 'client_arbitration', 'клиентский арбитраж', 'в работе'),
    ('ozon', 'delivered', 'доставлен', 'выкуплен'),
    ('ozon', 'cancelled', 'отменён', 'отменён'),
    ('ozon', 'cancelled_from_split_pending', 'отменён при разделении', 'отменён'),
    # ЯМ
    ('ym', 'PLACING', 'оформляется', 'в работе'),
    ('ym', 'RESERVED', 'зарезервирован', 'в работе'),
    ('ym', 'UNPAID', 'не оплачен', 'в работе'),
    ('ym', 'PENDING', 'ожидает подтверждения', 'в работе'),
    ('ym', 'PROCESSING', 'в обработке', 'в работе'),
    ('ym', 'DELIVERY', 'передан в доставку', 'в работе'),
    ('ym', 'PICKUP', 'в пункте выдачи', 'в работе'),
    ('ym', 'DELIVERED', 'получен покупателем', 'выкуплен'),
    ('ym', 'PARTIALLY_DELIVERED', 'получен частично', 'выкуплен'),
    ('ym', 'CANCELLED_BEFORE_PROCESSING', 'отменён до обработки', 'отменён'),
    ('ym', 'CANCELLED_IN_PROCESSING', 'отменён в обработке', 'отменён'),
    ('ym', 'CANCELLED_IN_DELIVERY', 'отменён в доставке', 'отменён'),
    ('ym', 'REJECTED', 'не оформлен', 'отменён'),
    ('ym', 'RETURNED', 'возвращён', 'возврат'),
    ('ym', 'PARTIALLY_RETURNED', 'возвращён частично', 'возврат'),
    ('ym', 'LOST', 'утерян', 'отменён'),
    ('ym', 'UNKNOWN', 'неизвестен', 'в работе'),
    # WB: своих статусов в статистике нет — база выводит их из «Заказов» и «Продаж»
    ('wb', 'ordered', 'заказан', 'в работе'),
    ('wb', 'cancelled', 'отменён (isCancel)', 'отменён'),
    ('wb', 'sold', 'выкуплен', 'выкуплен'),
    ('wb', 'returned', 'возврат покупателя', 'возврат'),
]


def upgrade():
    rows = ',\n        '.join(f"('{m}', '{c}', '{n}', '{g}')" for m, c, n, g in STATUSES)
    op.execute(f"""
    update ref.shop set legal_entity_id = 3, short_name = 'ЯМ Бренд ООО',
           note = 'Кампании: FBS <id>, FBY <id> (продаж нет). Юрлицо — ООО «Бренд» (ИНН 5001148070 в отчётах о реализации); ключ в файле назван YM_1'
     where shop_id = 8;

    alter table raw.api_response add column record_key text;
    comment on column raw.api_response.record_key is 'Ключ записи, если в строке одна запись, а не ответ целиком: номер отправления Ozon, номер заказа ЯМ, srid или saleID WB';
    create index on raw.api_response (source, shop_id, record_key);

    create table etl.watermark (
        job        text not null,
        shop_id    smallint not null default 0,
        name       text not null,
        value      text not null,
        updated_at timestamptz not null default now(),
        primary key (job, shop_id, name)
    );
    comment on table  etl.watermark is 'Отметки загрузчиков: последняя разобранная строка raw, дата, с которой просить API в следующий раз';
    comment on column etl.watermark.job        is 'Загрузчик: orders_collect, orders_load …';
    comment on column etl.watermark.shop_id    is 'Магазин; 0 — общая отметка';
    comment on column etl.watermark.name       is 'Что отмечено: last_response_id, wb_orders_from …';
    comment on column etl.watermark.value      is 'Значение (текстом)';
    comment on column etl.watermark.updated_at is 'Когда обновлена';

    create table ref.order_status (
        marketplace_code text not null references ref.marketplace,
        status_code      text not null,
        name             text not null,
        status_group     text not null check (status_group in ('в работе', 'выкуплен', 'отменён', 'возврат')),
        primary key (marketplace_code, status_code)
    );
    comment on table  ref.order_status is 'Статусы заказа на площадках и их группа. Новый статус, которого нет в таблице, загрузчик ставит в группу «в работе» и пишет в журнал';
    comment on column ref.order_status.marketplace_code is 'Площадка';
    comment on column ref.order_status.status_code      is 'Код статуса, как отдаёт API (для WB — выведен базой)';
    comment on column ref.order_status.name             is 'Название по-русски';
    comment on column ref.order_status.status_group     is 'Группа для отчётов: в работе, выкуплен, отменён, возврат';
    insert into ref.order_status values
        {rows};

    create table core.order_item (
        order_item_id        bigint generated always as identity primary key,
        shop_id              smallint not null references ref.shop,
        scheme               text not null,
        order_number         text not null,
        posting_number       text not null,
        item_key             text not null,
        card_id              bigint references core.card,
        ext_sku              text,
        ext_offer_id         text,
        name                 text,
        ordered_at           timestamptz not null,
        order_date           date not null,
        qty                  integer not null,
        price                numeric(14, 2),
        buyer_price          numeric(14, 2),
        price_before_disc    numeric(14, 2),
        status_code          text not null,
        status_group         text not null,
        status_at            timestamptz,
        cancel_reason        text,
        cancelled_after_ship boolean not null default false,
        delivered_at         timestamptz,
        returned_at          timestamptz,
        warehouse            text,
        region               text,
        source_response_id   bigint not null references raw.api_response,
        first_load_run_id    bigint not null references etl.load_run,
        last_load_run_id     bigint not null references etl.load_run,
        updated_at           timestamptz not null default now(),
        unique (shop_id, posting_number, item_key)
    );
    create index on core.order_item (order_date);
    create index on core.order_item (card_id);
    comment on table  core.order_item is 'Позиция заказа: один товар (SKU) в одном отправлении Ozon / заказе ЯМ / одна единица WB (srid). Одна строка на позицию, статус — текущий';
    comment on column core.order_item.order_item_id        is 'Постоянный ID позиции в базе';
    comment on column core.order_item.shop_id              is 'Магазин';
    comment on column core.order_item.scheme               is 'Схема: FBS, FBO (Ozon, WB), rFBS; для ЯМ — FBS';
    comment on column core.order_item.order_number         is 'Номер заказа покупателя: Ozon order_number, ЯМ id заказа, WB gNumber';
    comment on column core.order_item.posting_number       is 'Номер отправления: Ozon posting_number, ЯМ id заказа, WB srid';
    comment on column core.order_item.item_key             is 'Позиция внутри отправления: Ozon SKU, ЯМ артикул продавца, WB «1» (srid — одна единица)';
    comment on column core.order_item.card_id              is 'Карточка компании (по SKU / nmID / marketSku и артикулу на дату заказа). Пусто — карточка не найдена, см. mart.v_orders_quality';
    comment on column core.order_item.ext_sku              is 'SKU площадки из заказа: Ozon SKU, WB nmID, ЯМ marketSku';
    comment on column core.order_item.ext_offer_id         is 'Артикул продавца в заказе (на момент заказа)';
    comment on column core.order_item.name                 is 'Название товара в заказе (есть у Ozon и ЯМ)';
    comment on column core.order_item.ordered_at           is 'Время заказа: Ozon in_process_at, ЯМ creationDate (только дата), WB date (время МСК)';
    comment on column core.order_item.order_date           is 'Дата заказа по Москве';
    comment on column core.order_item.qty                  is 'Количество, шт.';
    comment on column core.order_item.price                is 'Цена продавца за 1 шт. после его скидок: Ozon price, ЯМ MARKETPLACE, WB priceWithDisc';
    comment on column core.order_item.buyer_price          is 'Сколько заплатил покупатель за 1 шт.: Ozon customer_price (только FBS), ЯМ BUYER, WB finishedPrice';
    comment on column core.order_item.price_before_disc    is 'Цена до скидок за 1 шт.: Ozon old_price, WB totalPrice; у ЯМ нет';
    comment on column core.order_item.status_code          is 'Статус площадки (ref.order_status)';
    comment on column core.order_item.status_group         is 'Группа статуса: в работе, выкуплен, отменён, возврат';
    comment on column core.order_item.status_at            is 'Когда статус последний раз менялся: ЯМ statusUpdateDate, WB lastChangeDate; Ozon — когда база увидела статус';
    comment on column core.order_item.cancel_reason        is 'Причина отмены (Ozon cancel_reason)';
    comment on column core.order_item.cancelled_after_ship is 'Отмена после отгрузки — невыкуп (Ozon cancelled_after_ship)';
    comment on column core.order_item.delivered_at         is 'Выкуп: WB — дата продажи; ЯМ — statusUpdateDate при DELIVERED; Ozon — пусто до этапа 3 (финансы)';
    comment on column core.order_item.returned_at          is 'Возврат покупателем: WB — дата возврата из «Продаж»';
    comment on column core.order_item.warehouse            is 'Склад отгрузки';
    comment on column core.order_item.region               is 'Регион или город доставки';
    comment on column core.order_item.source_response_id   is 'Строка raw.api_response, из которой взято текущее состояние';
    comment on column core.order_item.first_load_run_id    is 'Загрузка, в которой позиция появилась';
    comment on column core.order_item.last_load_run_id     is 'Последняя загрузка, изменившая позицию';
    comment on column core.order_item.updated_at           is 'Когда строка последний раз менялась';

    create table core.order_item_status_history (
        order_item_id bigint not null references core.order_item,
        status_code   text not null,
        status_group  text not null,
        status_at     timestamptz not null,
        load_run_id   bigint not null references etl.load_run,
        primary key (order_item_id, status_at, status_code)
    );
    comment on table  core.order_item_status_history is 'Смены статуса позиции, которые видела база. Первая строка — статус при первой загрузке';
    comment on column core.order_item_status_history.order_item_id is 'Позиция заказа';
    comment on column core.order_item_status_history.status_code   is 'Статус';
    comment on column core.order_item_status_history.status_group  is 'Группа статуса';
    comment on column core.order_item_status_history.status_at     is 'Время смены по данным площадки, иначе — время получения ответа API';
    comment on column core.order_item_status_history.load_run_id   is 'Загрузка, которая записала смену';

    create table core.sale_event (
        sale_event_id      bigint generated always as identity primary key,
        shop_id            smallint not null references ref.shop,
        event_key          text not null,
        event_type         text not null check (event_type in ('выкуп', 'возврат')),
        order_item_id      bigint references core.order_item,
        posting_number     text not null,
        card_id            bigint references core.card,
        ext_sku            text,
        ext_offer_id       text,
        event_at           timestamptz not null,
        event_date         date not null,
        qty                integer not null,
        price              numeric(14, 2),
        buyer_price        numeric(14, 2),
        for_pay            numeric(14, 2),
        warehouse          text,
        region             text,
        source_response_id bigint not null references raw.api_response,
        load_run_id        bigint not null references etl.load_run,
        unique (shop_id, event_key)
    );
    create index on core.sale_event (event_date);
    comment on table  core.sale_event is 'Выкуп или возврат покупателя с датой. Сейчас — WB «Продажи» (оперативные данные, до финотчёта). Ozon и ЯМ добавятся на этапе 3 из начислений';
    comment on column core.sale_event.sale_event_id      is 'ID события в базе';
    comment on column core.sale_event.shop_id            is 'Магазин';
    comment on column core.sale_event.event_key          is 'Ключ события площадки: WB saleID (S… — выкуп, R… — возврат)';
    comment on column core.sale_event.event_type         is 'выкуп или возврат';
    comment on column core.sale_event.order_item_id      is 'Позиция заказа, если найдена (WB — по srid)';
    comment on column core.sale_event.posting_number     is 'Номер отправления / srid';
    comment on column core.sale_event.card_id            is 'Карточка компании';
    comment on column core.sale_event.ext_sku            is 'SKU площадки (WB nmID)';
    comment on column core.sale_event.ext_offer_id       is 'Артикул продавца на момент события';
    comment on column core.sale_event.event_at           is 'Время события (МСК)';
    comment on column core.sale_event.event_date         is 'Дата события по Москве';
    comment on column core.sale_event.qty                is 'Шт.: +1 выкуп, −1 возврат';
    comment on column core.sale_event.price              is 'Цена продавца после его скидок (WB priceWithDisc), со знаком события';
    comment on column core.sale_event.buyer_price        is 'Сколько заплатил покупатель (WB finishedPrice), со знаком события';
    comment on column core.sale_event.for_pay            is 'К перечислению продавцу по оперативным данным (WB forPay), со знаком; точная сумма — финотчёт (этап 3)';
    comment on column core.sale_event.warehouse          is 'Склад';
    comment on column core.sale_event.region             is 'Регион';
    comment on column core.sale_event.source_response_id is 'Строка raw.api_response';
    comment on column core.sale_event.load_run_id        is 'Загрузка, которая записала событие';

    create view mart.v_order_item as
    select oi.order_item_id, oi.shop_id, s.short_name as shop, s.marketplace_code, oi.scheme,
           oi.order_number, oi.posting_number, oi.order_date, oi.ordered_at,
           oi.card_id, c.product_id, p.internal_code, p.product_group,
           oi.ext_sku, oi.ext_offer_id, oi.qty, oi.price, oi.buyer_price, oi.price_before_disc,
           oi.qty * oi.price as amount, oi.qty * oi.buyer_price as buyer_amount,
           oi.status_code, st.name as status_name, oi.status_group, oi.status_at,
           oi.cancelled_after_ship, oi.delivered_at, oi.returned_at, oi.warehouse, oi.region
      from core.order_item oi
      join ref.shop s using (shop_id)
      left join core.card c using (card_id)
      left join core.product p on p.product_id = c.product_id
      left join ref.order_status st on st.marketplace_code = s.marketplace_code and st.status_code = oi.status_code;
    comment on view mart.v_order_item is 'Позиции заказов с магазином, товаром и названием статуса — основа отчётов по заказам';

    create view mart.v_orders_daily as
    select order_date, shop_id, shop, marketplace_code, product_id, internal_code, product_group,
           sum(qty) as orders_qty,
           sum(amount) as orders_amount,
           sum(buyer_amount) as orders_buyer_amount,
           sum(qty) filter (where status_group = 'отменён') as cancelled_qty,
           sum(qty) filter (where status_group = 'отменён' and cancelled_after_ship) as not_bought_qty,
           sum(qty) filter (where status_group = 'выкуплен') as bought_qty,
           sum(amount) filter (where status_group = 'выкуплен') as bought_amount,
           sum(qty) filter (where status_group = 'возврат') as returned_qty,
           sum(qty) filter (where status_group = 'в работе') as in_progress_qty
      from mart.v_order_item
     group by 1, 2, 3, 4, 5, 6, 7;
    comment on view mart.v_orders_daily is 'Заказы по дню заказа (МСК), магазину и товару: сколько заказали и чем закончилось на сегодня. Выкуп здесь — по статусу заказа, а не по дате выкупа';

    create view mart.v_sales_daily as
    select e.event_date, e.shop_id, s.short_name as shop, s.marketplace_code, c.product_id, p.internal_code, p.product_group,
           sum(e.qty) filter (where e.event_type = 'выкуп') as sold_qty,
           -sum(e.qty) filter (where e.event_type = 'возврат') as returned_qty,
           sum(e.qty) as net_qty,
           sum(e.price) as net_amount,
           sum(e.buyer_price) as net_buyer_amount,
           sum(e.for_pay) as net_for_pay
      from core.sale_event e
      join ref.shop s using (shop_id)
      left join core.card c using (card_id)
      left join core.product p on p.product_id = c.product_id
     group by 1, 2, 3, 4, 5, 6, 7;
    comment on view mart.v_sales_daily is 'Выкупы и возвраты по дате события. Пока только WB (оперативная статистика); Ozon и ЯМ — этап 3';

    create view mart.v_orders_quality as
    select s.short_name as shop, count(*) as items,
           count(*) filter (where oi.card_id is null) as no_card,
           count(*) filter (where oi.card_id is not null and c.product_id is null) as no_product,
           count(*) filter (where st.status_code is null) as unknown_status,
           count(*) filter (where oi.price is null) as no_price,
           min(oi.order_date) as first_date, max(oi.order_date) as last_date
      from core.order_item oi
      join ref.shop s using (shop_id)
      left join core.card c using (card_id)
      left join ref.order_status st on st.marketplace_code = s.marketplace_code and st.status_code = oi.status_code
     group by 1;
    comment on view mart.v_orders_quality is 'Качество заказов по магазинам: позиции без карточки, без товара, с неизвестным статусом, без цены';
    """)


def downgrade():
    op.execute("""
    drop view mart.v_orders_quality;
    drop view mart.v_sales_daily;
    drop view mart.v_orders_daily;
    drop view mart.v_order_item;
    drop table core.sale_event;
    drop table core.order_item_status_history;
    drop table core.order_item;
    drop table ref.order_status;
    drop table etl.watermark;
    alter table raw.api_response drop column record_key;
    update ref.shop set legal_entity_id = 1, short_name = 'ЯМ 1',
           note = 'Кампании: FBS <id>, FBY <id> (продаж нет)' where shop_id = 8;
    """)
