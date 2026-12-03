"""Заказы и продажи: raw.api_response -> core.order_item, core.order_item_status_history, core.sale_event.

python etl/load_orders.py          — разобрать записи, пришедшие после прошлой загрузки (отметка в etl.watermark)
python etl/load_orders.py --all    — пройти все записи заново (строки не удаляются, только обновляются)

Порядок — по response_id, то есть по времени получения: более новая версия заказа перезаписывает старую.
Отметка (etl.watermark) — своя у каждой пары «источник, магазин», поэтому загружать можно и во время сбора.
Карточка ищется по внешним ID на дату заказа (etl/orders.py: CardIndex); не нашлась — card_id пустой, при
следующих загрузках поиск повторяется. Смена статуса пишется в core.order_item_status_history.
WB: статус заказа выводится из «Заказов» (ordered / cancelled) и «Продаж» (sold / returned).
"""
import sys
from collections import Counter
from common import connect, load_run
from orders import MSK, CardIndex, parse_ozon, parse_ym, parse_wb_order, parse_wb_sale

sys.stdout.reconfigure(encoding='utf-8')
SOURCES = ('ozon.posting_fbs', 'ozon.posting_fbo', 'ym.orders', 'wb.orders', 'wb.sales')
FIELDS = ['scheme', 'order_number', 'ext_sku', 'ext_offer_id', 'name', 'ordered_at', 'order_date', 'qty', 'price',
          'buyer_price', 'price_before_disc', 'status_code', 'status_group', 'status_at', 'cancel_reason',
          'cancelled_after_ship', 'delivered_at', 'returned_at', 'warehouse', 'region']
BATCH = 2000


def main():
    full = '--all' in sys.argv
    with connect() as conn, load_run(conn, 'orders_load', {'all': full}) as st:
        run_id = st['run_id']
        mp_of = dict(conn.execute("select shop_id, marketplace_code from ref.shop"))
        groups = {(m, c): g for m, c, g in conn.execute(
            "select marketplace_code, status_code, status_group from ref.order_status")}
        ym_scheme = {}
        for camps, in conn.execute("select payload->'campaigns' from raw.api_response where source = 'ym.catalog'"):
            ym_scheme.update({str(c['id']): c.get('placementType') or 'FBS' for c in camps or []})
        cards = CardIndex(conn)
        items = {(s, p, k): [i, sc, r] for i, s, p, k, sc, r in conn.execute(
            "select order_item_id, shop_id, posting_number, item_key, status_code, source_response_id"
            " from core.order_item")}
        cnt = Counter()
        unknown = Counter()

        def hist(item_id, code, group, at):
            conn.execute("insert into core.order_item_status_history values (%s, %s, %s, %s, %s)"
                         " on conflict do nothing", (item_id, code, group, at, run_id))

        def put_item(shop_id, rid, fetched, it):
            mp = mp_of[shop_id]
            g = groups.get((mp, it['status_code']))
            if g is None:
                unknown[(mp, it['status_code'])] += 1
                g = 'в работе'
            it['status_group'] = g
            it['order_date'] = it['ordered_at'].astimezone(MSK).date()
            key = (shop_id, it['posting_number'], it['item_key'])
            old = items.get(key)
            if old is None:
                card = cards.find(shop_id, mp, it)
                vals = [it[f] for f in FIELDS]
                new_id = conn.execute(
                    f"insert into core.order_item (shop_id, posting_number, item_key, card_id, {', '.join(FIELDS)},"
                    " source_response_id, first_load_run_id, last_load_run_id) values"
                    f" ({', '.join(['%s'] * (len(FIELDS) + 7))}) returning order_item_id",
                    [shop_id, it['posting_number'], it['item_key'], card, *vals, rid, run_id, run_id]).fetchone()[0]
                items[key] = [new_id, it['status_code'], rid]
                hist(new_id, it['status_code'], g, it['status_at'] or fetched)
                cnt['новых позиций'] += 1
                return
            item_id, old_status, old_rid = old
            if rid <= old_rid:
                return
            if mp == 'wb' and old_status in ('sold', 'returned'):  # исход из «Продаж» важнее строки «Заказов»
                for f in ('status_code', 'status_group', 'status_at'):
                    it.pop(f)
                fields = [f for f in FIELDS if f in it]
            else:
                fields = FIELDS
            conn.execute(
                f"update core.order_item set {', '.join(f + ' = %s' for f in fields)}, source_response_id = %s,"
                " last_load_run_id = %s, updated_at = now() where order_item_id = %s",
                [*[it[f] for f in fields], rid, run_id, item_id])
            old[2] = rid
            if 'status_code' in it and it['status_code'] != old_status:
                hist(item_id, it['status_code'], g, it['status_at'] or fetched)
                old[1] = it['status_code']
                cnt['смен статуса'] += 1
            cnt['обновлено позиций'] += 1

        def put_sale(shop_id, rid, ev):
            card = cards.find(shop_id, 'wb', ev)
            cur = conn.execute(
                "insert into core.sale_event (shop_id, event_key, event_type, posting_number, card_id, ext_sku,"
                " ext_offer_id, event_at, event_date, qty, price, buyer_price, for_pay, warehouse, region,"
                " source_response_id, load_run_id) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " %s, %s, %s) on conflict (shop_id, event_key) do update set event_at = excluded.event_at,"
                " event_date = excluded.event_date, price = excluded.price, buyer_price = excluded.buyer_price,"
                " for_pay = excluded.for_pay, source_response_id = excluded.source_response_id,"
                " load_run_id = excluded.load_run_id where core.sale_event.source_response_id < excluded.source_response_id",
                (shop_id, ev['event_key'], ev['event_type'], ev['posting_number'], card, ev['ext_sku'],
                 ev['ext_offer_id'], ev['event_at'], ev['event_date'], ev['qty'], ev['price'], ev['buyer_price'],
                 ev['for_pay'], ev['warehouse'], ev['region'], rid, run_id))
            cnt['событий продаж'] += cur.rowcount

        # отметка своя у каждой пары «источник, магазин»: её пишет один поток сборщика по порядку response_id,
        # поэтому загружать можно и во время сбора — недописанное возьмётся в следующий раз
        wms = {} if full else {(n.split(':', 1)[1], sh): int(v) for sh, n, v in conn.execute(
            "select shop_id, name, value from etl.watermark where job = 'orders_load' and name like 'last_response_id:%'")}
        pairs = conn.execute("select distinct source, shop_id from raw.api_response where source = any(%s)"
                             " order by 1, 2", (list(SOURCES),)).fetchall()
        # заказы раньше продаж: событие продажи сразу находит свою позицию
        pairs.sort(key=lambda x: (x[0] == 'wb.sales', x[0], x[1]))
        for source_, shop_ in pairs:
            pos = wms.get((source_, shop_), 0)
            while True:
                rows = conn.execute(
                    "select response_id, shop_id, source, fetched_at, record_key, payload from raw.api_response"
                    " where source = %s and shop_id = %s and response_id > %s order by response_id limit %s",
                    (source_, shop_, pos, BATCH)).fetchall()
                if not rows:
                    break
                for rid, shop_id, source, fetched, rkey, p in rows:
                    st['rows_in'] += 1
                    if source == 'wb.sales':
                        put_sale(shop_id, rid, parse_wb_sale(p))
                        continue
                    if source.startswith('ozon.'):
                        its = parse_ozon(p, source.rsplit('_', 1)[1])
                    elif source == 'ym.orders':
                        its = parse_ym(p, ym_scheme.get(rkey.split(':')[0], 'FBS'))
                    else:
                        its = parse_wb_order(p)
                    for it in its:
                        put_item(shop_id, rid, fetched, it)
                pos = rows[-1][0]
                conn.execute("insert into etl.watermark (job, shop_id, name, value) values ('orders_load', %s, %s, %s)"
                             " on conflict (job, shop_id, name) do update set value = excluded.value, updated_at = now()",
                             (shop_, f'last_response_id:{source_}', str(pos)))
                conn.commit()
                print(f'  {source_} магазин {shop_}: до response_id {pos}, {dict(cnt)}', flush=True)

        # WB: исход заказа по «Продажам» (возврат важнее выкупа), привязка события к позиции
        conn.execute("""
            update core.sale_event e set order_item_id = oi.order_item_id
              from core.order_item oi
             where e.order_item_id is null and oi.shop_id = e.shop_id and oi.posting_number = e.posting_number
        """)
        changed = conn.execute("""
            with ev as (
                select order_item_id,
                       max(event_at) filter (where event_type = 'выкуп') as sold_at,
                       max(event_at) filter (where event_type = 'возврат') as ret_at
                  from core.sale_event where order_item_id is not null group by 1
            ), upd as (
                update core.order_item oi
                   set status_code = case when ev.ret_at is not null then 'returned' else 'sold' end,
                       status_group = case when ev.ret_at is not null then 'возврат' else 'выкуплен' end,
                       status_at = coalesce(ev.ret_at, ev.sold_at), delivered_at = ev.sold_at, returned_at = ev.ret_at,
                       last_load_run_id = %(run)s, updated_at = now()
                  from ev
                 where oi.order_item_id = ev.order_item_id
                   and (oi.status_code, oi.delivered_at, oi.returned_at) is distinct from
                       (case when ev.ret_at is not null then 'returned' else 'sold' end, ev.sold_at, ev.ret_at)
             returning oi.order_item_id, oi.status_code, oi.status_group, oi.status_at
            )
            insert into core.order_item_status_history
            select order_item_id, status_code, status_group, status_at, %(run)s from upd
            on conflict do nothing
        """, {'run': run_id}).rowcount
        cnt['WB исход по продажам'] = changed

        # повторный поиск карточки у позиций и событий без неё
        found = 0
        for table, key in (('core.order_item', 'order_item_id'), ('core.sale_event', 'sale_event_id')):
            date_col = 'ordered_at' if table == 'core.order_item' else 'event_at'
            for rid_, shop_id, sku, offer, at in conn.execute(
                    f"select {key}, shop_id, ext_sku, ext_offer_id, {date_col} from {table} where card_id is null"
                    ).fetchall():
                c = cards.find(shop_id, mp_of[shop_id], {'ext_sku': sku, 'ext_offer_id': offer, 'ordered_at': at})
                if c:
                    conn.execute(f"update {table} set card_id = %s where {key} = %s", (c, rid_))
                    found += 1
        cnt['найдено карточек повторно'] = found

        st['rows_changed'] = cnt['новых позиций'] + cnt['обновлено позиций'] + cnt['событий продаж']
        st['message'] = ', '.join(f'{k} {v}' for k, v in cnt.items()) + (
            '; неизвестные статусы: ' + ', '.join(f'{m}:{c} ({n})' for (m, c), n in unknown.items()) if unknown else '')
        print(st['message'])


if __name__ == '__main__':
    main()
