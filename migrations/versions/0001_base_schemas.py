"""Схемы базы, справочники площадок, юрлиц и магазинов, журнал загрузок, сырые ответы API

Revision ID: 0001
Revises:
Create Date: 2026-11-16
"""
from alembic import op

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    create schema if not exists ref;
    create schema if not exists raw;
    create schema if not exists core;
    create schema if not exists mart;
    comment on schema ref  is 'Справочники, которые ведутся вручную: площадки, юрлица, магазины, параметры';
    comment on schema raw  is 'Сырые ответы API маркетплейсов как есть (jsonb). Не изменяются, только добавляются';
    comment on schema core is 'Нормализованные данные: товары, карточки, заказы, финансы. Строятся из raw и ref';
    comment on schema mart is 'Витрины для отчётов Power BI: юнитка, ПнЛ, качество данных';
    comment on schema etl  is 'Служебное: журнал загрузок и версии схемы (alembic_version)';

    -- журнал загрузок ---------------------------------------------------------------
    create table etl.load_run (
        load_run_id  bigint generated always as identity primary key,
        job          text not null,
        started_at   timestamptz not null default now(),
        finished_at  timestamptz,
        status       text not null default 'running' check (status in ('running', 'ok', 'error')),
        rows_in      integer,
        rows_changed integer,
        message      text,
        params       jsonb not null default '{}'
    );
    comment on table  etl.load_run is 'Каждый запуск загрузчика: когда, что, сколько строк, чем закончился. Источник для отчёта «Качество данных» (дата последнего обновления)';
    comment on column etl.load_run.job          is 'Имя загрузчика, например raw_catalogs, catalog_master';
    comment on column etl.load_run.status       is 'running — идёт, ok — успешно, error — упал (текст ошибки в message)';
    comment on column etl.load_run.rows_in      is 'Сколько записей прочитано из источника';
    comment on column etl.load_run.rows_changed is 'Сколько записей добавлено или изменено в базе';
    comment on column etl.load_run.params       is 'Параметры запуска: файлы, период и т.п.';

    -- справочники -------------------------------------------------------------------
    create table ref.marketplace (
        marketplace_code text primary key,
        name             text not null unique
    );
    comment on table ref.marketplace is 'Площадки';
    insert into ref.marketplace values
        ('ozon', 'Ozon'), ('wb', 'Wildberries'), ('ym', 'Яндекс Маркет'), ('lemana', 'Лемана ПРО');

    create table ref.legal_entity (
        legal_entity_id smallint primary key,
        name            text not null unique,
        legal_form      text not null check (legal_form in ('ИП', 'ООО')),
        tax_regime      text not null default 'ОСНО',
        note            text
    );
    comment on table  ref.legal_entity is 'Юрлица. Налог считается по юрлицу нарастающим итогом, поэтому магазины привязаны к юрлицу';
    comment on column ref.legal_entity.tax_regime is 'Система налогообложения; ставки по месяцам будут в ref.param';
    insert into ref.legal_entity values
        (1, 'ИП А', 'ИП', 'ОСНО', null),
        (2, 'ИП Б', 'ИП', 'ОСНО', 'Два магазина Ozon (Ozon 2 и Бренд): налог и ИУ Ozon — по сумме'),
        (3, 'ООО «Бренд»', 'ООО', 'ОСНО', 'Ставка налога на прибыль не согласована: в Ozon-юнитке 25%, в WB-юнитке 22%');

    create table ref.shop (
        shop_id          smallint primary key,
        marketplace_code text not null references ref.marketplace,
        short_name       text not null unique,
        name             text not null,
        legal_entity_id  smallint not null references ref.legal_entity,
        brand            text,
        mp_account_id    text,
        key_name         text,
        api_status       text not null default 'подключён' check (api_status in ('подключён', 'нет ключа', 'отключён')),
        is_active        boolean not null default true,
        note             text
    );
    comment on table  ref.shop is 'Магазины (кабинеты) на площадках. shop_id постоянный, задаётся вручную';
    comment on column ref.shop.short_name    is 'Короткое имя для отчётов, как в справочнике номенклатуры: «Ozon 1», «WB 2»';
    comment on column ref.shop.name          is 'Название магазина в кабинете площадки';
    comment on column ref.shop.mp_account_id is 'ID кабинета на площадке: Client-Id Ozon, business_id ЯМ, ID продавца Леманы';
    comment on column ref.shop.key_name      is 'Имя строки с ключом в файле keys.txt (сам ключ в базе не хранится)';
    comment on column ref.shop.api_status    is 'подключён — данные грузятся; нет ключа — магазин заведён, данных пока нет';
    insert into ref.shop values
        (1, 'ozon', 'Ozon 1',            'Магазин 1', 1, 'Бренд', null, 'OZON_1', 'подключён', true, null),
        (2, 'ozon', 'Ozon 2',            'Магазин 2',    2, 'Магазин 2', null, 'OZON_2', 'подключён', true, null),
        (3, 'ozon', 'Ozon 3',      'Бренд',      2, 'Бренд', null,  'OZON_3', 'подключён', true, null),
        (4, 'ozon', 'Ozon 4',  'Бренд',      3, 'Бренд', null,  'OZON_4', 'подключён', true, null),
        (5, 'wb',   'WB 1',  'ИП А',     1, 'Бренд Б',     null, 'WB_1',   'подключён', true, null),
        (6, 'wb',   'WB 2',        'ИП Б',   2, 'Бренд', null, 'WB_2',  'подключён', true, null),
        (7, 'wb',   'WB 3',    'ООО',  3, 'Бренд', null, 'WB_3', 'подключён', true, null),
        (8, 'ym',   'ЯМ 1',          'Бренд',      1, 'Бренд', null, 'YM_1', 'подключён', true,
            'Кампании: FBS <id>, FBY <id> (продаж нет)'),
        (9, 'lemana', 'Лемана 1',  'ИП Б',   2, 'Бренд', null, 'LM_KEY', 'нет ключа', true,
            'Склад FBS <id>. Ключ API запрошен у поддержки');

    -- сырые ответы API ----------------------------------------------------------------
    create table raw.api_response (
        response_id    bigint generated always as identity primary key,
        load_run_id    bigint not null references etl.load_run,
        shop_id        smallint references ref.shop,
        source         text not null,
        fetched_at     timestamptz not null,
        file_name      text,
        content_sha256 text not null unique,
        size_bytes     integer not null,
        payload        jsonb not null
    );
    create index on raw.api_response (source, shop_id, fetched_at desc);
    comment on table  raw.api_response is 'Ответ API (или файл сборщика) целиком. Одинаковый ответ хранится один раз (по sha256). Отсюда всегда можно пересобрать core';
    comment on column raw.api_response.source         is 'Что за данные: ozon.catalog, wb.catalog, ym.catalog, ozon.category_tree …';
    comment on column raw.api_response.shop_id        is 'Магазин; пусто для общих справочников площадки (дерево категорий)';
    comment on column raw.api_response.fetched_at     is 'Когда данные получены из API (для старых файлов — время изменения файла)';
    comment on column raw.api_response.file_name      is 'Откуда загружено: путь к файлу сборщика';
    comment on column raw.api_response.content_sha256 is 'Хэш содержимого — защита от повторной загрузки того же ответа';
    """)


def downgrade():
    op.execute("""
    drop table raw.api_response;
    drop table ref.shop;
    drop table ref.legal_entity;
    drop table ref.marketplace;
    drop table etl.load_run;
    drop schema mart;
    drop schema core;
    drop schema raw;
    drop schema ref;
    """)
