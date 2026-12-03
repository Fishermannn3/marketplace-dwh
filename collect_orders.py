"""Заказы и продажи из API -> raw.api_response, по одной записи на заказ (только чтение API).

python collect_orders.py                       — обычное обновление: Ozon и ЯМ за 60 дней, WB с прошлой отметки
python collect_orders.py --from 2026-01-01     — история с даты (для WB — только если отметки ещё нет или --force-from)
python collect_orders.py --mp ozon,ym          — только эти площадки (--shop 2,6 — только эти магазины)
python collect_orders.py --from 2026-01-01 --force-from   — WB тоже с этой даты

Что собирается:
  Ozon  /v4/posting/fbs/list, /v3/posting/fbo/list (с financial_data и analytics_data), запись = отправление;
  WB    statistics-api supplier/orders и supplier/sales (flag=0, по lastChangeDate), запись = srid / saleID;
  ЯМ    /v2/campaigns/{id}/stats/orders по всем кампаниям бизнеса, запись = заказ.
Ozon и ЯМ отдают заказы по дате создания, поэтому последние 60 дней перезапрашиваются: так видны смены статусов.
Неизменившаяся запись второй раз не пишется (sha256). После сборщика — python etl/load_orders.py.
"""
import sys, time, argparse, threading
from datetime import date, timedelta

sys.path.insert(0, 'etl')
from common import connect, load_run
from api import log, save, http, add, months, get_wm as _get_wm, set_wm as _set_wm
import apikeys

sys.stdout.reconfigure(encoding='utf-8')


ap = argparse.ArgumentParser()
ap.add_argument('--from', dest='d_from')
ap.add_argument('--to', dest='d_to')
ap.add_argument('--mp', default='ozon,wb,ym')
ap.add_argument('--force-from', action='store_true')
ap.add_argument('--shop', type=lambda v: [int(x) for x in v.split(',')], help='только эти shop_id')
args = ap.parse_args()
TODAY = date.today()
D_TO = date.fromisoformat(args.d_to) if args.d_to else TODAY
D_FROM = date.fromisoformat(args.d_from) if args.d_from else TODAY - timedelta(days=60)
MPS = set(args.mp.split(','))
KEYS = apikeys.load()


def get_wm(conn, shop_id, name):
    return _get_wm(conn, 'orders_collect', shop_id, name)


def set_wm(conn, shop_id, name, value):
    _set_wm(conn, 'orders_collect', shop_id, name, value)


def ozon(shop_id, key_name, st):
    s = KEYS['ozon'][key_name]
    h = {'Client-Id': s['CLIENT_ID'], 'Api-Key': s['API_KEY']}
    with connect() as conn:
        for scheme, path in (('fbs', '/v4/posting/fbs/list'), ('fbo', '/v3/posting/fbo/list')):
            got = new = 0
            for a, b in months(D_FROM, D_TO):
                cursor = ''
                while True:
                    body = {'limit': 100, 'filter': {'since': f'{a}T00:00:00+03:00', 'to': f'{b}T23:59:59+03:00'},
                            'with': {'financial_data': True, 'analytics_data': True}}
                    if cursor:
                        body['cursor'] = cursor
                    j = http('POST', 'https://api-seller.ozon.ru' + path, h, f'ozon {shop_id} {scheme}', json=body).json()
                    ps = j.get('postings') or []
                    got += len(ps)
                    new += save(conn, st['run_id'], shop_id, f'ozon.posting_{scheme}', f'POST {path}',
                                [(p['posting_number'], p) for p in ps])
                    cursor = j.get('cursor') or ''
                    time.sleep(0.4)
                    if not j.get('has_next') or not cursor:
                        break
            log(f'Ozon магазин {shop_id} {scheme.upper()}: отправлений {got}, новых версий {new}')
            add(st, got, new)


WB_LIMIT = 80000  # статистика отдаёт не больше ~80 тыс. строк за запрос


def wb(shop_id, key_name, name, st):
    """«Заказы» и «Продажи» WB — отдельными потоками: лимит у каждого метода свой (до нескольких часов ожидания)"""
    h = {'Authorization': KEYS['wb'][key_name.removeprefix('WB_')]}
    kf = {'orders': 'srid', 'sales': 'saleID'}[name]
    with connect() as conn:
        wm = get_wm(conn, shop_id, f'wb_{name}_from')
        start = wm if wm and not args.force_from else f'{D_FROM}T00:00:00'
        got = new = 0
        while True:
            r = http('GET', f'https://statistics-api.wildberries.ru/api/v1/supplier/{name}', h,
                     f'wb {shop_id} {name}', params={'dateFrom': start, 'flag': 0})
            rows = r.json() or []
            got += len(rows)
            new += save(conn, st['run_id'], shop_id, f'wb.{name}', f'GET supplier/{name} dateFrom={start}',
                        [(x[kf], x) for x in rows])
            if not rows:
                break
            last = max(x['lastChangeDate'] for x in rows)
            set_wm(conn, shop_id, f'wb_{name}_from', last)
            log(f'WB магазин {shop_id} {name}: строк {len(rows)} с {start}, по {last}')
            if len(rows) < WB_LIMIT or last == start:
                break
            start = last
        log(f'WB магазин {shop_id} {name}: всего {got}, новых версий {new}')
        add(st, got, new)


def ym(shop_id, key_name, biz_id, st):
    h = {'Api-Key': KEYS['ym'][key_name.removeprefix('YM_').rstrip('_')]}
    B = 'https://api.partner.market.yandex.ru'
    camps = [c for c in http('GET', B + '/v2/campaigns', h, 'ym campaigns').json()['campaigns']
             if str(c['business']['id']) == str(biz_id)]
    with connect() as conn:
        for c in camps:
            got = new = 0
            path = f"/v2/campaigns/{c['id']}/stats/orders"
            for a, b in months(D_FROM, D_TO):
                tok = None
                while True:
                    q = '?limit=200' + (f'&page_token={tok}' if tok else '')
                    d = http('POST', B + path + q, h, f'ym {c["id"]}',
                             json={'dateFrom': str(a), 'dateTo': str(b)}).json()['result']
                    os_ = d.get('orders') or []
                    got += len(os_)
                    new += save(conn, st['run_id'], shop_id, 'ym.orders', f'POST {path}',
                                [(f"{c['id']}:{o['id']}", o) for o in os_])
                    tok = (d.get('paging') or {}).get('nextPageToken')
                    time.sleep(0.3)
                    if not tok:
                        break
            log(f'ЯМ кампания {c["id"]} ({c.get("placementType", "")}): заказов {got}, новых версий {new}')
            add(st, got, new)


with connect() as conn:
    shops = conn.execute("select shop_id, marketplace_code, key_name, mp_account_id from ref.shop"
                         " where api_status = 'подключён' order by shop_id").fetchall()
    params = {'from': str(D_FROM), 'to': str(D_TO), 'mp': sorted(MPS), 'force_from': args.force_from}
    with load_run(conn, 'orders_collect', params) as st:
        errors = []

        def run(fn, *a):
            try:
                fn(*a, st)
            except Exception as e:
                errors.append(f'{fn.__name__} {a[0]}: {e}'); log('ОШИБКА', fn.__name__, a[0], e)

        threads = []
        for shop_id, mp, key_name, acc in shops:
            if mp not in MPS:
                continue
            if args.shop and shop_id not in args.shop:
                continue
            jobs = {'ozon': [(ozon, shop_id, key_name)],
                    'wb': [(wb, shop_id, key_name, m) for m in ('orders', 'sales')],
                    'ym': [(ym, shop_id, key_name, acc)]}[mp]
            for job in jobs:
                t = threading.Thread(target=run, args=job); t.start(); threads.append(t)
        for t in threads:
            t.join()
        st['message'] = f"записей {st['rows_in']}, новых версий {st['rows_changed']}" + (
            '; ошибки: ' + ' | '.join(errors) if errors else '')
        log(st['message'])
        if errors:
            raise RuntimeError('; '.join(errors))
