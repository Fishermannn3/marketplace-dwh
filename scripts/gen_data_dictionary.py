# docs/data_dictionary.md из комментариев в самой базе (comment on table/column) — описание всегда совпадает со схемой
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etl'))
from common import ROOT, connect  # noqa: E402

SCHEMAS = ['ref', 'raw', 'core', 'mart', 'etl']
# колонки представлений, которых нет в исходных таблицах
VIEW_COLS = {'shop': 'Короткое имя магазина (ref.shop.short_name)', 'marketplace': 'Код площадки',
             'cards': 'Всего карточек', 'active_cards': 'Карточек не в архиве',
             'active_marketplaces': 'На скольких площадках есть живые карточки',
             'active_shops': 'Магазины с живыми карточками',
             'id_changes': 'Сколько раз менялись артикул и внешние ID', 'id_name': 'Название вида идентификатора',
             'is_current': 'Действует сейчас', 'product_excluded': 'Товар исключён из справочника вручную',
             # заказы и продажи (этап 2)
             'amount': 'Сумма по цене продавца: qty × price', 'buyer_amount': 'Сколько заплатил покупатель: qty × buyer_price',
             'status_name': 'Название статуса по-русски (ref.order_status)',
             'orders_qty': 'Заказано, шт.', 'orders_amount': 'Заказано, ₽ по цене продавца',
             'orders_buyer_amount': 'Заказано, ₽ по цене покупателя', 'cancelled_qty': 'Из заказанного отменено, шт.',
             'not_bought_qty': 'Из отменённых — после отгрузки (невыкуп), шт.', 'bought_qty': 'Из заказанного выкуплено, шт.',
             'bought_amount': 'Выкуплено, ₽ по цене продавца', 'returned_qty': 'Возвращено покупателем, шт.',
             'in_progress_qty': 'Ещё в работе (не выкуплен и не отменён), шт.',
             'sold_qty': 'Выкуплено за день, шт.', 'net_qty': 'Выкупы минус возвраты, шт.',
             'net_amount': 'Выкупы минус возвраты, ₽ по цене продавца', 'net_buyer_amount': 'Выкупы минус возвраты, ₽ по цене покупателя',
             'net_for_pay': 'К перечислению продавцу (оперативно), ₽', 'items': 'Позиций заказов',
             'no_card': 'Позиций без карточки', 'no_product': 'Позиций с карточкой, но без товара',
             'unknown_status': 'Позиций со статусом не из ref.order_status', 'no_price': 'Позиций без цены',
             'first_date': 'Первая дата', 'last_date': 'Последняя дата',
             # финансы (этап 3)
             'month': 'Месяц (первое число)', 'article': 'Статья ПнЛ (ref.fin_article)', 'in_pnl': 'Входит в ПнЛ',
             'sort_order': 'Порядок статьи в ПнЛ', 'type_name': 'Название операции у площадки', 'lines': 'Строк',
             'marketplace_code': 'Площадка', 'internal_code': 'Внутренний артикул товара', 'product_group': 'Группа товара',
             'unmapped_lines': 'Строк с типом «Не разнесено»', 'unmapped_amount': 'Сумма неразнесённых строк, ₽',
             'sku_without_card': 'Строк с внешним ID товара, но без карточки',
             'pnl_amount_without_card': 'Сумма строк ПнЛ без карточки (общие услуги магазина и ненайденные), ₽'}
out = ['# Словарь данных базы mpdwh', '',
       'Файл собирается автоматически: `python scripts/gen_data_dictionary.py`. Описания берутся из комментариев',
       'в базе (их видно и в DBeaver на вкладке «Свойства»). Чтобы поменять описание — правьте миграцию, а не этот файл.', '']
with connect() as c:
    ver = c.execute("select version_num from etl.alembic_version").fetchone()[0]
    out += [f'Версия схемы (alembic): **{ver}**', '']
    for s in SCHEMAS:
        out += [f'## Схема `{s}`', '', c.execute("select coalesce(obj_description(%s::regnamespace), '')", (s,)).fetchone()[0], '']
        rels = c.execute("""
            select c.oid, c.relname, case c.relkind when 'v' then 'представление' else 'таблица' end,
                   coalesce(obj_description(c.oid), ''), coalesce(s.n_live_tup, 0)
            from pg_class c join pg_namespace n on n.oid = c.relnamespace
            left join pg_stat_user_tables s on s.relid = c.oid
            where n.nspname = %s and c.relkind in ('r', 'v') order by c.relkind, c.relname""", (s,)).fetchall()
        for oid, name, kind, descr, n in rels:
            out += [f'### `{s}.{name}` — {kind}', '', descr, '']
            if kind == 'таблица':
                out += [f'Строк (оценка статистики): {n:,}'.replace(',', ' '), '']
            out += ['| Колонка | Тип | Пусто? | Описание |', '|---|---|---|---|']
            for col, typ, nn, d in c.execute("""
                    select a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, coalesce(col_description(a.attrelid, a.attnum), '')
                    from pg_attribute a where a.attrelid = %s and a.attnum > 0 and not a.attisdropped order by a.attnum""", (oid,)):
                if not d and kind == 'представление':  # у колонок представлений описание берём из исходных таблиц
                    d = c.execute("""
                        select col_description(a.attrelid, a.attnum) from pg_attribute a
                        join pg_class t on t.oid = a.attrelid join pg_namespace n on n.oid = t.relnamespace
                        where t.relkind = 'r' and n.nspname in ('core', 'ref') and a.attname = %s
                          and col_description(a.attrelid, a.attnum) is not null
                        order by n.nspname = %s desc limit 1""", (col, s)).fetchone()
                    d = d[0] if d else VIEW_COLS.get(col, '')
                out.append(f"| `{col}` | {typ} | {'нет' if nn else 'да'} | {d} |")
            out.append('')
path = os.path.join(ROOT, 'docs', 'data_dictionary.md')
open(path, 'w', encoding='utf-8').write('\n'.join(out))
print('->', path)
