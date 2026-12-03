"""Сверка заказов в базе с независимыми выгрузками прежних скриптов (другие методы API, другие даты выгрузки).
python scripts/check_orders_vs_files.py  -> checks/orders_vs_files_ДДММ.json и сводка в консоль

- Ozon: ozon_profit/raw/daily_orders.json (09.10, старые методы v3/v2): отправления, штуки, сумма по цене продавца;
- ЯМ:   ym/raw/orders_fbs_year.json (06.11): заказы и статусы;
- WB:   wb/raw/kut_orders.json, belonog_orders.json (08.10): srid и цена.
Сравниваются только заказы, созданные в периоде выгрузки и до её даты минус 3 дня (позднее статусы ещё менялись).
"""
import os, sys, json
from datetime import date, datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etl'))
from common import ROOT, connect  # noqa: E402

sys.stdout.reconfigure(encoding='utf-8')
PROJ = os.path.dirname(ROOT)
res = {}


def compare(name, file_keys, db_keys, file_qty=None, db_qty=None):
    only_f, only_db = file_keys - db_keys, db_keys - file_keys
    r = {'в файле': len(file_keys), 'в базе': len(db_keys), 'только в файле': len(only_f), 'только в базе': len(only_db),
         'примеры только в файле': sorted(only_f)[:5], 'примеры только в базе': sorted(only_db)[:5]}
    if file_qty is not None:
        r['штук в файле'], r['штук в базе'] = file_qty, db_qty
    res[name] = r
    ok = '✓' if not only_f and not only_db and file_qty == db_qty else '≠'
    print(f'{ok} {name}: файл {len(file_keys)}, база {len(db_keys)}, только в файле {len(only_f)}, только в базе {len(only_db)}'
          + (f'; шт. {file_qty} / {db_qty}' if file_qty is not None else ''))


with connect() as c:
    # --- Ozon
    f = os.path.join(PROJ, 'ozon_profit', 'raw', 'daily_orders.json')
    shop_of = {'Ozon 1': 1, 'Ozon 2': 2, 'Бренд': 3, 'Бренд': 4}
    cut = date.fromtimestamp(os.path.getmtime(f)) - timedelta(days=3)
    d = json.load(open(f, encoding='utf-8'))
    for tag, shop in shop_of.items():
        posts = [p for p in d[tag]['posts'] if p['cr'] and p['cr'][:10] <= str(cut)]
        lo = min(p['cr'] for p in posts)  # точное время начала выгрузки
        fk = {p['n'] for p in posts}
        fq = sum(i[3] for p in posts for i in p['items'])
        rows = c.execute("""select posting_number, qty from core.order_item where shop_id = %s
                            and ordered_at >= %s and (ordered_at at time zone 'UTC')::date <= %s""", (shop, lo, str(cut))).fetchall()
        lo = lo[:16]
        dk = {r[0] for r in rows}
        compare(f'Ozon {tag} {lo}…{cut}', fk, dk, fq, sum(r[1] for r in rows))
        # статусы общих отправлений: в базе статус свежее, поэтому сравниваем только «доставлен в файле -> не в работе в базе»
        st = dict(c.execute("select posting_number, status_code from core.order_item where shop_id = %s and posting_number = any(%s)",
                            (shop, [p['n'] for p in posts if p['st'] == 'delivered'])).fetchall())
        bad = [n for n, s in st.items() if s != 'delivered']
        res[f'Ozon {tag}: доставлен в файле, в базе другой статус'] = bad[:10]
        print(f'   доставленные в файле: {len(st)}, в базе другой статус: {len(bad)}')

    # --- ЯМ
    f = os.path.join(PROJ, 'ym', 'raw', 'orders_fbs_year.json')
    cut = date.fromtimestamp(os.path.getmtime(f)) - timedelta(days=3)
    y = json.load(open(f, encoding='utf-8'))
    cut = min(str(cut), max(o['creationDate'] for o in y))  # последний день в файле
    y = [o for o in y if o['creationDate'] <= cut]
    lo = max(min(o['creationDate'] for o in y), '2026-01-01')  # в базе история с 01.01.2026
    y = [o for o in y if o['creationDate'] >= lo]
    db = dict(c.execute("select posting_number, max(status_code) from core.order_item where shop_id = 8 and order_date between %s and %s"
                        " group by 1", (lo, cut)).fetchall())
    compare(f'ЯМ {lo}…{cut}', {str(o['id']) for o in y}, set(db))
    final = {'DELIVERED', 'CANCELLED_BEFORE_PROCESSING', 'CANCELLED_IN_PROCESSING', 'CANCELLED_IN_DELIVERY', 'RETURNED'}
    diff = [(o['id'], o['status'], db.get(str(o['id']))) for o in y if o['status'] in final and db.get(str(o['id'])) not in (o['status'], None)]
    res['ЯМ: финальный статус в файле, в базе другой'] = diff[:10]
    print(f'   финальный статус в файле и другой в базе: {len(diff)} {diff[:3]}')

    # --- WB
    for fn, shop in (('kut_orders.json', 6), ('belonog_orders.json', 5)):
        f = os.path.join(PROJ, 'wb', 'raw', fn)
        w = json.load(open(f, encoding='utf-8'))
        hi = c.execute("select max(order_date) from core.order_item where shop_id = %s", (shop,)).fetchone()[0]
        # файл собран с dateFrom 01.07 по lastChangeDate: заказы до 01.07 в нём неполные; последний день базы может быть недобран
        lo = max(c.execute("select min(order_date) from core.order_item where shop_id = %s", (shop,)).fetchone()[0],
                 date(2026, 7, 1))
        hi = min(hi - timedelta(days=1), date.fromtimestamp(os.path.getmtime(f)) - timedelta(days=1))
        fw = {x['srid']: x for x in w if lo <= date.fromisoformat(x['date'][:10]) <= hi}
        db = dict(c.execute("select posting_number, price from core.order_item where shop_id = %s and order_date between %s and %s",
                            (shop, lo, hi)).fetchall())
        # WB показывает заказ в статистике с задержкой: что появилось позже выгрузки файла, в нём быть не могло
        fmax = max(x['lastChangeDate'] for x in w)
        later = {k for k, in c.execute("""select record_key from raw.api_response where source = 'wb.orders' and shop_id = %s
                    and record_key = any(%s) group by 1 having min(payload->>'lastChangeDate') > %s""",
                    (shop, list(set(db) - set(fw)), fmax))}
        for k in later:
            db.pop(k)
        print(f'   появились в статистике WB позже выгрузки файла (не считаются): {len(later)}')
        compare(f'WB магазин {shop} ({fn}) {lo}…{hi}', set(fw), set(db))
        pr = [k for k in set(fw) & set(db) if round(float(fw[k]['priceWithDisc']), 2) != float(db[k])]
        res[f'WB {shop}: цена отличается'] = pr[:10]
        print(f'   цена продавца отличается: {len(pr)}')

out = os.path.join(ROOT, 'checks', f'orders_vs_files_{datetime.now():%d%m}.json')
json.dump(res, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1, default=str)
print('->', out)
