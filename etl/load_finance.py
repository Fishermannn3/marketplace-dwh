"""Финансы: raw.api_response -> core.fin_line.

python etl/load_finance.py          — разобрать записи, пришедшие после прошлой загрузки (отметка в etl.watermark)
python etl/load_finance.py --all    — пройти все записи заново (после правки разбора; строки обновляются)

Источники: ozon.accrual (начисления по дням), wb.fin_report (детальный финотчёт), ym.netting (взаиморасчёты),
ym.orders (услуги Маркета по заказу). Порядок — по response_id: более новая версия строки перезаписывает старую.
После разбора: связь с позицией заказа (core.order_item) и карточкой; типы, которых нет в ref.fin_type,
добавляются со статьёй «Не разнесено» (видно в mart.v_fin_quality).
"""
import sys
from collections import Counter
from datetime import datetime
from common import connect, load_run
from orders import MSK, CardIndex
from finance import parse_ozon, parse_wb, parse_ym_netting, parse_ym_order

sys.stdout.reconfigure(encoding='utf-8')
SOURCES = ('ozon.accrual', 'wb.fin_report', 'ym.netting', 'ym.orders')
BATCH = 5000
COLS = ['shop_id', 'line_key', 'op_date', 'type_code', 'amount', 'qty', 'posting_number', 'card_id', 'ext_sku',
        'scheme', 'doc_id', 'source_response_id', 'load_run_id']
UPSERT = (f"insert into core.fin_line ({', '.join(COLS)}) values ({', '.join(['%s'] * len(COLS))})"
          " on conflict (shop_id, line_key) do update set " +
          ', '.join(f'{c} = excluded.{c}' for c in COLS[2:]) + ", updated_at = now()"
          " where core.fin_line.source_response_id <= excluded.source_response_id")
CARD_FIELD = {'ozon': 'ext_sku', 'wb': 'ext_sku', 'ym': 'ext_offer_id'}  # что в ext_sku строки у площадки


def main():
    full = '--all' in sys.argv
    with connect() as conn, load_run(conn, 'finance_load', {'all': full}) as st:
        run_id = st['run_id']
        mp_of = dict(conn.execute("select shop_id, marketplace_code from ref.shop"))
        ym_scheme = {}
        for camps, in conn.execute("select payload->'campaigns' from raw.api_response where source = 'ym.catalog'"):
            ym_scheme.update({str(c['id']): c.get('placementType') or 'FBS' for c in camps or []})
        cards = CardIndex(conn)
        cnt = Counter()
        card_memo = {}

        def card(shop_id, sku, d):
            if not sku:
                return None
            k = (shop_id, sku, d)
            if k not in card_memo:
                mp = mp_of[shop_id]
                card_memo[k] = cards.find(shop_id, mp, {CARD_FIELD[mp]: sku,
                                                        'ordered_at': datetime(d.year, d.month, d.day, 12, tzinfo=MSK)})
            return card_memo[k]

        wms = {} if full else {(n.split(':', 1)[1], sh): int(v) for sh, n, v in conn.execute(
            "select shop_id, name, value from etl.watermark where job = 'finance_load' and name like 'last_response_id:%'")}
        pairs = conn.execute("select distinct source, shop_id from raw.api_response where source = any(%s) order by 1, 2",
                             (list(SOURCES),)).fetchall()
        for source, shop in pairs:
            pos = wms.get((source, shop), 0)
            while True:
                rows = conn.execute(
                    "select response_id, record_key, payload from raw.api_response where source = %s and shop_id = %s"
                    " and response_id > %s order by response_id limit %s", (source, shop, pos, BATCH)).fetchall()
                if not rows:
                    break
                out = []
                for rid, rkey, p in rows:
                    st['rows_in'] += 1
                    if source == 'ozon.accrual':
                        ls = parse_ozon(p)
                    elif source == 'wb.fin_report':
                        ls = parse_wb(p)
                    elif source == 'ym.netting':
                        ls = parse_ym_netting(p, p.get('_line') or rkey)
                    else:
                        ls = parse_ym_order(p, ym_scheme.get(rkey.split(':')[0], 'FBS'))
                    for x in ls:
                        out.append((shop, x['line_key'], x['op_date'], x['type_code'], x['amount'], x['qty'],
                                    x['posting_number'], card(shop, x['ext_sku'], x['op_date']), x['ext_sku'],
                                    x['scheme'], x['doc_id'], rid, run_id))
                with conn.cursor() as cur:
                    cur.executemany(UPSERT, out)
                cnt[source] += len(out)
                pos = rows[-1][0]
                conn.execute("insert into etl.watermark (job, shop_id, name, value) values ('finance_load', %s, %s, %s)"
                             " on conflict (job, shop_id, name) do update set value = excluded.value, updated_at = now()",
                             (shop, f'last_response_id:{source}', str(pos)))
                conn.commit()
                print(f'  {source} магазин {shop}: до response_id {pos}, строк {cnt[source]}', flush=True)

        # связь с позицией заказа: Ozon — отправление + SKU (у начислений по товару — номер заказа + SKU),
        # WB — srid, ЯМ — заказ + артикул (или заказ из одной позиции)
        # (отдельный простой запрос на каждый случай: соединение по равенству идёт хэшем, с OR — часами)
        link_sql = {
            'Ozon, отправление + SKU': ('ozon', "oi.posting_number = l.posting_number and oi.ext_sku = l.ext_sku", ''),
            'Ozon, заказ + SKU': ('ozon', "oi.order_number = l.posting_number and oi.ext_sku = l.ext_sku", ''),
            'WB, srid': ('wb', "oi.posting_number = l.posting_number", ''),
            'ЯМ, заказ + артикул': ('ym', "oi.posting_number = l.posting_number and oi.ext_offer_id = l.ext_sku", ''),
            # услуга ЯМ на весь заказ — только если в заказе одна позиция
            'ЯМ, заказ из одной позиции': ('ym', "oi.posting_number = l.posting_number and l.ext_sku is null",
                                           'having count(*) = 1'),
        }
        linked = 0
        for name, (mp, cond, having) in link_sql.items():
            n_ = conn.execute(f"""
                with m as (
                    select l.fin_line_id, min(oi.order_item_id) as oid
                      from core.fin_line l join core.order_item oi on oi.shop_id = l.shop_id and {cond}
                     where l.order_item_id is null and l.posting_number is not null
                       and l.shop_id in (select shop_id from ref.shop where marketplace_code = %s)
                     group by 1 {having}
                )
                update core.fin_line l set order_item_id = m.oid from m where l.fin_line_id = m.fin_line_id
            """, (mp,)).rowcount
            print(f'  связь с позицией ({name}): {n_}', flush=True)
            linked += n_
        # карточка позиции надёжнее поиска по SKU на дату (у позиции она найдена на дату заказа)
        cards_from_items = conn.execute("""
            update core.fin_line l set card_id = oi.card_id from core.order_item oi
             where oi.order_item_id = l.order_item_id and oi.card_id is not null and l.card_id is distinct from oi.card_id
        """).rowcount
        # ЯМ: акт приходит одной суммой за месяц (ACT_DATE — последний день месяца услуг), разбивка — только по
        # заказам. Разница «акт месяца минус услуги заказов месяца» — услуги вне заказов (хранение возвратов и т. п.,
        # а в январе–марте ещё и услуги по заказам декабря 2025, которых в базе нет). Строка пересчитывается каждый раз
        conn.execute("delete from core.fin_line where line_key like 'act-gap:%%'")
        gap = conn.execute("""
            with acts as (
                select l.shop_id, date_trunc('month', to_date(left(r.payload->>'ACT_DATE', 10), 'DD.MM.YYYY'))::date m,
                       sum(l.amount) act, max(l.source_response_id) rid
                  from core.fin_line l join raw.api_response r on r.response_id = l.source_response_id
                 where l.type_code = 'Оплата услуг Маркета' and coalesce(r.payload->>'ACT_DATE', '') <> ''
                 group by 1, 2
            ), serv as (
                select shop_id, date_trunc('month', op_date)::date m, sum(amount) s
                  from core.fin_line where type_code like 'услуга:%%' group by 1, 2
            )
            insert into core.fin_line (shop_id, line_key, op_date, type_code, amount, source_response_id, load_run_id)
            select a.shop_id, 'act-gap:' || to_char(a.m, 'YYYY-MM'), (a.m + interval '1 month - 1 day')::date,
                   'услуги вне заказов', a.act - coalesce(s.s, 0), a.rid, %s
              from acts a left join serv s using (shop_id, m)
             where a.m >= '2026-01-01'
        """, (run_id,)).rowcount
        print(f'  ЯМ услуги вне заказов: месяцев {gap}', flush=True)
        new_types = conn.execute("""
            insert into ref.fin_type (marketplace_code, type_code, name)
            select distinct s.marketplace_code, l.type_code, l.type_code
              from core.fin_line l join ref.shop s using (shop_id)
             where not exists (select 1 from ref.fin_type t where t.marketplace_code = s.marketplace_code
                                                             and t.type_code = l.type_code)
            on conflict do nothing
        """).rowcount
        st['rows_changed'] = sum(cnt.values())
        st['message'] = (', '.join(f'{k} {v}' for k, v in cnt.items()) + f'; связано с позициями {linked},'
                         f' карточка из позиции {cards_from_items}, новых типов операций {new_types}')
        print(st['message'])


if __name__ == '__main__':
    main()
