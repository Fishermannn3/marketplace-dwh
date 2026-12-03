# каталоги магазинов (файлы collect_catalogs.py) -> raw.api_response
# python etl/load_raw_catalogs.py            — текущие файлы raw/*.json
# python etl/load_raw_catalogs.py --history  — плюс все бэкапы raw/backup_*/ (история с 26.10)
import os, re, sys, glob, json, hashlib, datetime
from common import ROOT, connect, load_run

RAW = os.path.join(ROOT, 'raw')
files = glob.glob(os.path.join(RAW, '*.json'))
if '--history' in sys.argv:
    files += glob.glob(os.path.join(RAW, 'backup_*', '*.json'))

with connect() as conn:
    shops = conn.execute("select shop_id, marketplace_code, mp_account_id, key_name from ref.shop").fetchall()
    ozon = {acc: sid for sid, mp, acc, _ in shops if mp == 'ozon'}
    wb = {key.removeprefix('WB_'): sid for sid, mp, _, key in shops if mp == 'wb'}
    ym = {acc: sid for sid, mp, acc, _ in shops if mp == 'ym'}

    def classify(name):
        if name == 'ozon_category_tree':
            return 'ozon.category_tree', None
        if m := re.fullmatch(r'ozon_(\d+)', name):
            return 'ozon.catalog', ozon[m[1]]
        if m := re.fullmatch(r'wb_(.+)', name):
            return 'wb.catalog', wb[m[1]]
        if m := re.fullmatch(r'ym_(\d+)', name):
            return 'ym.catalog', ym[m[1]]
        return None, None

    with load_run(conn, 'raw_catalogs', {'files': len(files), 'history': '--history' in sys.argv}) as st:
        for f in sorted(files, key=os.path.getmtime):
            source, shop_id = classify(os.path.splitext(os.path.basename(f))[0])
            if not source:
                continue
            data = open(f, 'rb').read()
            sha = hashlib.sha256(data).hexdigest()
            st['rows_in'] += 1
            fetched = datetime.datetime.fromtimestamp(os.path.getmtime(f)).astimezone()
            cur = conn.execute(
                "insert into raw.api_response (load_run_id, shop_id, source, fetched_at, file_name, content_sha256,"
                " size_bytes, payload) values (%s, %s, %s, %s, %s, %s, %s, %s) on conflict (content_sha256) do nothing",
                (st['run_id'], shop_id, source, fetched, os.path.relpath(f, ROOT), sha, len(data),
                 json.dumps(json.loads(data), ensure_ascii=False)))
            st['rows_changed'] += cur.rowcount
            conn.commit()
        st['message'] = f"новых ответов {st['rows_changed']} из {st['rows_in']} файлов"
        print(st['message'])
