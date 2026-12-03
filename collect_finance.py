"""Финансы из API -> raw.api_response, по одной записи на денежную строку (только чтение API).

python collect_finance.py                    — обычное обновление: Ozon и ЯМ за 30 дней, WB с прошлой отметки
python collect_finance.py --from 2026-01-01  — история с даты (WB — только если отметки нет или --force-from)
python collect_finance.py --mp ozon          — только эти площадки (--shop 2,6 — только эти магазины)

Что собирается:
  Ozon  /v1/finance/accrual/by-day — все начисления дня (отправления, товары, услуги вне товаров), запись = accrual_id;
  WB    finance-api sales-reports/detailed — детальный финотчёт, запись = rrdId. Лимит ~1 запрос в 12 ч на кабинет:
        весь период берётся одним запросом (страницы по 100 тыс. строк), отметка — последняя rrDate;
  ЯМ    отчёт «Взаиморасчёты» (united-netting, CSV в ZIP, окно ≤ 3 мес.), запись = строка отчёта.
История WB до ноября 2026 и ЯМ до 20.11 — из уже скачанных файлов: scripts/import_fin_files.py.
После сборщика — python etl/load_finance.py.
"""
import sys, io, csv, time, zipfile, argparse, threading
from datetime import date, timedelta

sys.path.insert(0, 'etl')
from common import connect, load_run
from api import log, save, http, add, get_wm, set_wm
from finance import netting_key
import apikeys

sys.stdout.reconfigure(encoding='utf-8')
JOB = 'finance_collect'

ap = argparse.ArgumentParser()
ap.add_argument('--from', dest='d_from')
ap.add_argument('--to', dest='d_to')
ap.add_argument('--mp', default='ozon,wb,ym')
ap.add_argument('--force-from', action='store_true')
ap.add_argument('--shop', type=lambda v: [int(x) for x in v.split(',')], help='только эти shop_id')
args = ap.parse_args()
TODAY = date.today()
D_TO = date.fromisoformat(args.d_to) if args.d_to else TODAY
D_FROM = date.fromisoformat(args.d_from) if args.d_from else TODAY - timedelta(days=30)
MPS = set(args.mp.split(','))
KEYS = apikeys.load()


def ozon(shop_id, key_name, st):
    s = KEYS['ozon'][key_name]
    h = {'Client-Id': s['CLIENT_ID'], 'Api-Key': s['API_KEY']}
    url = 'https://api-seller.ozon.ru/v1/finance/accrual/by-day'
    with connect() as conn:
        got = new = 0
        d = D_FROM
        while d <= D_TO:
            last = None
            while True:
                body = {'date': d.isoformat(), 'limit': 1000}
                if last:
                    body['last_id'] = last
                j = http('POST', url, h, f'ozon {shop_id} {d}', json=body).json()
                acc = j.get('accruals') or []
                got += len(acc)
                new += save(conn, st['run_id'], shop_id, 'ozon.accrual', f'POST accrual/by-day {d}',
                            [(a['accrual_id'], a) for a in acc])
                last = j.get('last_id')
                if len(acc) < 1000 or not last:
                    break
            if d.day == 1 or d == D_TO:
                log(f'Ozon магазин {shop_id}: по {d} начислений {got}, новых {new}')
            d += timedelta(days=1)
        add(st, got, new)


WB_PAGE = 100000


def wb(shop_id, key_name, st):
    """один период — один запрос (+ страницы по rrdId): лимит WB ~1 запрос в 12 ч на кабинет"""
    h = {'Authorization': KEYS['wb'][key_name.removeprefix('WB_')]}
    url = 'https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed'
    with connect() as conn:
        wm = get_wm(conn, JOB, shop_id, 'wb_fin_last_date')
        # отчёт за неделю формируется в понедельник: берём с запасом 14 дней до отметки, повторы отсеет sha256
        start = (date.fromisoformat(wm) - timedelta(days=14)) if wm and not args.force_from else D_FROM
        got = new = 0
        rid, last_date = 0, wm
        while True:
            r = http('POST', url, h, f'wb {shop_id} финотчёт', ok=(204,),
                     json={'dateFrom': str(start), 'dateTo': str(D_TO), 'limit': WB_PAGE, 'rrdId': rid})
            rows = [] if r.status_code == 204 else (r.json() or [])
            got += len(rows)
            new += save(conn, st['run_id'], shop_id, 'wb.fin_report', f'POST sales-reports/detailed {start}..{D_TO} rrdId={rid}',
                        [(x['rrdId'], x) for x in rows])
            if rows:
                last_date = max(last_date or '', max(x['rrDate'][:10] for x in rows))
            log(f'WB магазин {shop_id} финотчёт {start}..{D_TO}: строк {len(rows)}')
            if len(rows) < WB_PAGE:
                break
            rid = rows[-1]['rrdId']
        if last_date:
            set_wm(conn, JOB, shop_id, 'wb_fin_last_date', last_date)
        log(f'WB магазин {shop_id} финотчёт: всего {got}, новых {new}, данные по {last_date}')
        add(st, got, new)


def netting_rows(content):
    """отчёт ЯМ «Взаиморасчёты»: ZIP с CSV или сам CSV -> [(ключ, строка-словарь)].
    ID транзакции ЯМ не даёт: ключ = хэш неизменных полей (etl/finance.py: netting_key) + номер повтора такой же
    строки в отчёте. Пересекающиеся окна дают одинаковые ключи, две одинаковые операции не склеиваются,
    а смена статуса выплаты даёт новую версию той же строки. Ключ пишется и в запись (_line)"""
    if content[:2] == b'PK':
        z = zipfile.ZipFile(io.BytesIO(content))
        content = z.read(next(n for n in z.namelist() if n.lower().endswith('.csv')))
    rows = list(csv.DictReader(io.StringIO(content.decode('utf-8-sig'))))
    seen, out = {}, []
    for r in rows:
        k = netting_key(r)
        seen[k] = seen.get(k, 0) + 1
        r['_line'] = f'{k}#{seen[k]}'
        out.append((r['_line'], r))
    return out


def ym(shop_id, key_name, biz_id, st):
    h = {'Api-Key': KEYS['ym'][key_name.removeprefix('YM_').rstrip('_')]}
    B = 'https://api.partner.market.yandex.ru'
    with connect() as conn:
        got = new = 0
        a = D_FROM
        while a <= D_TO:  # окна по 3 месяца не длиннее
            b = min(D_TO, (a.replace(day=1) + timedelta(days=95)).replace(day=1) - timedelta(days=1))
            rid = http('POST', B + '/v2/reports/united-netting/generate?format=CSV', h, 'ym netting',
                       json={'businessId': int(biz_id), 'dateFrom': str(a), 'dateTo': str(b)}).json()['result']['reportId']
            for _ in range(120):
                info = http('GET', f'{B}/v2/reports/info/{rid}', h, 'ym report').json()['result']
                if info['status'] in ('DONE', 'FAILED'):
                    break
                time.sleep(10)
            if info['status'] != 'DONE':
                raise RuntimeError(f'ЯМ отчёт {rid}: {info["status"]} {info.get("subStatus", "")}')
            rows = netting_rows(http('GET', info['file'], {}, 'ym file').content) if info.get('file') else []
            got += len(rows)
            new += save(conn, st['run_id'], shop_id, 'ym.netting', f'united-netting {a}..{b}', rows)
            log(f'ЯМ взаиморасчёты {a}..{b}: строк {len(rows)}')
            a = b + timedelta(days=1)
            time.sleep(125)  # генерация отчётов — 1 раз в 2 мин на бизнес
        add(st, got, new)


if __name__ == '__main__':
    with connect() as conn:
        shops = conn.execute("select shop_id, marketplace_code, key_name, mp_account_id from ref.shop"
                             " where api_status = 'подключён' order by shop_id").fetchall()
        params = {'from': str(D_FROM), 'to': str(D_TO), 'mp': sorted(MPS), 'force_from': args.force_from}
        with load_run(conn, JOB, params) as st:
            errors = []

            def run(fn, *a):
                try:
                    fn(*a, st)
                except Exception as e:
                    errors.append(f'{fn.__name__} {a[0]}: {e}'); log('ОШИБКА', fn.__name__, a[0], e)

            threads = []
            for shop_id, mp, key_name, acc in shops:
                if mp not in MPS or (args.shop and shop_id not in args.shop):
                    continue
                job = {'ozon': (ozon, shop_id, key_name), 'wb': (wb, shop_id, key_name),
                       'ym': (ym, shop_id, key_name, acc)}[mp]
                t = threading.Thread(target=run, args=job); t.start(); threads.append(t)
            for t in threads:
                t.join()
            st['message'] = f"записей {st['rows_in']}, новых {st['rows_changed']}" + (
                '; ошибки: ' + ' | '.join(errors) if errors else '')
            log(st['message'])
            if errors:
                raise RuntimeError('; '.join(errors))
