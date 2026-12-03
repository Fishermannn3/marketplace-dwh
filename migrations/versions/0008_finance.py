"""Этап 3: финансы — начисления и удержания площадок по строкам

ref.fin_article  — статьи ПнЛ (продажи, комиссия, логистика, хранение, реклама, штрафы…);
ref.fin_type     — тип операции площадки -> статья (правится файлом ref_data/fin_types.csv, etl/load_fin_types.py);
core.fin_line    — одна денежная строка: магазин, дата, тип операции, сумма со знаком (+ продавцу, − удержание),
                   отправление / позиция заказа / карточка, если площадка их называет;
mart.v_fin_line, v_fin_daily, v_fin_month, v_fin_quality — отчёты и проверка качества.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-27
"""
from alembic import op

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    create table ref.fin_article (
        article text primary key,
        sort_order int not null,
        in_pnl boolean not null default true,
        description text not null
    );
    comment on table ref.fin_article is 'Статьи ПнЛ, по которым разносятся денежные строки площадок';
    comment on column ref.fin_article.article is 'Статья (по-русски, как в отчётах)';
    comment on column ref.fin_article.sort_order is 'Порядок в ПнЛ';
    comment on column ref.fin_article.in_pnl is 'Входит в ПнЛ. false — движение денег без дохода/расхода (выплаты, взаимозачёты актов)';
    comment on column ref.fin_article.description is 'Что входит в статью';

    insert into ref.fin_article values
     ('Продажи', 10, true, 'Выкупы по цене продавца после его скидок (Ozon sale_amount, WB цена со скидкой продавца, ЯМ платёж покупателя)'),
     ('Возвраты', 20, true, 'Возвраты выкупленного, со знаком минус'),
     ('Комиссия', 30, true, 'Вознаграждение площадки за продажу (с возвратом комиссии при возврате)'),
     ('Эквайринг', 40, true, 'Эквайринг и перевод платежа'),
     ('Логистика', 50, true, 'Доставка до покупателя: магистраль, последняя миля, сборка, обработка отправления'),
     ('Обратная логистика', 60, true, 'Возвраты и невыкупы: обратная доставка и обработка'),
     ('Хранение', 70, true, 'Размещение и хранение на складах площадки'),
     ('Приёмка и обработка', 80, true, 'Приёмка поставок, кросс-докинг, перемещения, упаковка, маркировка'),
     ('Реклама и продвижение', 90, true, 'Оплата за клик, продвижение, бонусы продавца, отзывы'),
     ('Баллы площадки', 100, true, 'ЯМ: баллы Маркета/Плюса, начисленные продавцу, минус списанные за участие в акциях'),
     ('Штрафы', 110, true, 'Штрафы и удержания за нарушения'),
     ('Компенсации', 120, true, 'Компенсации площадки за потерю, порчу, претензии (плюс)'),
     ('Прочие услуги', 130, true, 'Подписки, аналитика, утилизация и прочее'),
     ('Вне ПнЛ', 900, false, 'Выплаты, взаимозачёты, оплата актов (услуги уже разнесены по строкам)'),
     ('Не разнесено', 999, true, 'Новый тип операции, ещё не отнесённый к статье: дописать в ref_data/fin_types.csv');

    create table ref.fin_type (
        marketplace_code text not null references ref.marketplace (marketplace_code),
        type_code text not null,
        name text not null,
        article text not null default 'Не разнесено' references ref.fin_article (article),
        note text,
        primary key (marketplace_code, type_code)
    );
    comment on table ref.fin_type is 'Тип денежной операции площадки и статья ПнЛ. Источник — ref_data/fin_types.csv (etl/load_fin_types.py); новые типы загрузчик добавляет сам со статьёй «Не разнесено»';
    comment on column ref.fin_type.marketplace_code is 'Площадка';
    comment on column ref.fin_type.type_code is 'Код операции: Ozon — type_id начисления или часть отправления (sale_amount, commission); WB — «Обоснование для оплаты | поле суммы»; ЯМ — источник транзакции или тип комиссии';
    comment on column ref.fin_type.name is 'Название операции у площадки';
    comment on column ref.fin_type.article is 'Статья ПнЛ';
    comment on column ref.fin_type.note is 'Пояснение к разнесению';

    create table core.fin_line (
        fin_line_id bigint generated always as identity primary key,
        shop_id int not null references ref.shop (shop_id),
        line_key text not null,
        op_date date not null,
        type_code text not null,
        amount numeric(14,2) not null,
        qty int,
        posting_number text,
        order_item_id bigint references core.order_item (order_item_id),
        card_id bigint references core.card (card_id),
        ext_sku text,
        scheme text,
        doc_id text,
        source_response_id bigint not null,
        load_run_id bigint not null references etl.load_run (load_run_id),
        updated_at timestamptz not null default now(),
        unique (shop_id, line_key)
    );
    create index on core.fin_line (shop_id, op_date);
    create index on core.fin_line (order_item_id);
    create index on core.fin_line (card_id);
    create index on core.fin_line (shop_id, posting_number);
    comment on table core.fin_line is 'Денежная строка площадки: начисление продавцу (+) или удержание (−). Ozon — начисления по дням, WB — детальный финотчёт, ЯМ — отчёт о взаиморасчётах и комиссии заказов';
    comment on column core.fin_line.fin_line_id is 'Номер строки в базе';
    comment on column core.fin_line.shop_id is 'Магазин';
    comment on column core.fin_line.line_key is 'Ключ строки у площадки: Ozon accrual_id|sku|часть, WB rrdId|поле, ЯМ хэш строки отчёта или заказ|тип комиссии';
    comment on column core.fin_line.op_date is 'Дата начисления (Ozon date, WB rrDate, ЯМ дата транзакции; комиссии ЯМ — дата смены статуса заказа)';
    comment on column core.fin_line.type_code is 'Тип операции -> ref.fin_type (вместе с площадкой магазина)';
    comment on column core.fin_line.amount is 'Сумма, ₽: плюс — продавцу, минус — удержание';
    comment on column core.fin_line.qty is 'Штуки: +1 выкуп, −1 возврат (только у строк продаж), иначе пусто или как у площадки';
    comment on column core.fin_line.posting_number is 'Отправление Ozon / srid WB / номер заказа ЯМ, если строка к нему относится';
    comment on column core.fin_line.order_item_id is 'Позиция заказа (core.order_item), если нашлась';
    comment on column core.fin_line.card_id is 'Карточка, если площадка назвала товар (SKU, nmID, артикул) и он нашёлся на дату';
    comment on column core.fin_line.ext_sku is 'Внешний ID товара из строки: Ozon SKU, WB nmID, ЯМ артикул продавца';
    comment on column core.fin_line.scheme is 'Схема FBS / FBO, если площадка её указала';
    comment on column core.fin_line.doc_id is 'Документ: WB номер отчёта о реализации, ЯМ номер акта / платёжки';
    comment on column core.fin_line.source_response_id is 'Запись raw.api_response, из которой строка';
    comment on column core.fin_line.load_run_id is 'Запуск загрузчика, который последним записал строку';
    comment on column core.fin_line.updated_at is 'Когда строка последний раз менялась';

    create view mart.v_fin_line as
    select l.fin_line_id, s.short_name as shop, s.marketplace_code, l.op_date, date_trunc('month', l.op_date)::date as month,
           t.article, a.in_pnl, a.sort_order, l.type_code, t.name as type_name, l.amount, l.qty, l.posting_number,
           l.order_item_id, l.card_id, p.product_id, p.internal_code, p.product_group, l.ext_sku, l.scheme, l.doc_id, l.shop_id
      from core.fin_line l
      join ref.shop s using (shop_id)
      left join ref.fin_type t on t.marketplace_code = s.marketplace_code and t.type_code = l.type_code
      left join ref.fin_article a on a.article = coalesce(t.article, 'Не разнесено')
      left join core.card c on c.card_id = l.card_id
      left join core.product p on p.product_id = c.product_id;
    comment on view mart.v_fin_line is 'Денежные строки со статьёй ПнЛ, магазином и товаром';

    create view mart.v_fin_daily as
    select shop, shop_id, op_date, article, in_pnl, sort_order, sum(amount) as amount, sum(qty) as qty, count(*) as lines
      from mart.v_fin_line group by 1, 2, 3, 4, 5, 6;
    comment on view mart.v_fin_daily is 'Суммы по магазину, дню и статье';

    create view mart.v_fin_month as
    select shop, shop_id, month, article, in_pnl, sort_order, sum(amount) as amount, sum(qty) as qty, count(*) as lines
      from mart.v_fin_line group by 1, 2, 3, 4, 5, 6;
    comment on view mart.v_fin_month is 'Суммы по магазину, месяцу и статье (основа ПнЛ)';

    create view mart.v_fin_quality as
    select shop, count(*) as lines,
           count(*) filter (where article = 'Не разнесено') as unmapped_lines,
           coalesce(sum(amount) filter (where article = 'Не разнесено'), 0) as unmapped_amount,
           count(*) filter (where ext_sku is not null and card_id is null) as sku_without_card,
           coalesce(sum(amount) filter (where in_pnl and card_id is null), 0) as pnl_amount_without_card,
           min(op_date) as first_date, max(op_date) as last_date
      from mart.v_fin_line group by 1;
    comment on view mart.v_fin_quality is 'Качество финансов: неразнесённые типы, строки с SKU без карточки, сумма ПнЛ без товара, период';

    grant select on all tables in schema ref, core, mart to dwh_reader;
    """)


def downgrade():
    op.execute("""
    drop view mart.v_fin_quality; drop view mart.v_fin_month; drop view mart.v_fin_daily; drop view mart.v_fin_line;
    drop table core.fin_line; drop table ref.fin_type; drop table ref.fin_article;
    """)
