# Пересобрать core.card и core.card_identifier с нуля: прогнать ВСЕ снимки каталогов из raw.api_response
# по времени, затем связать карточки с товарами по справочнику. Товары (core.product) не трогаются.
# Нужен после изменения правил узнавания карточек. Безопасно, пока на карточки не ссылаются строки других таблиц
# (новая база до загрузки заказов). Когда заказы загружены, card_id — их ключ, и пересборка запрещена (скрипт проверяет).
# python etl/rebuild_cards.py [путь к справочнику]
import sys
import openpyxl
from common import connect, load_run
from cards import parse_snapshot, apply_snapshot, latest_category_tree
from load_catalog_master import MASTER, sync_master, describe

with connect() as conn:
    # пересобирать можно, только пока на карточки никто не ссылается строками (новая база или до этапа 2)
    refs = [t for t, in conn.execute("""select conrelid::regclass::text from pg_constraint
                where confrelid = 'core.card'::regclass and conrelid <> 'core.card_identifier'::regclass""")]
    used = [t for t in refs if conn.execute(f"select exists (select 1 from {t})").fetchone()[0]]
    if used:
        sys.exit(f"На core.card ссылаются строки в {', '.join(used)} — пересборка сломает связи. Остановлено.")
    with load_run(conn, 'rebuild_cards', {'master': MASTER}) as st:
        conn.execute("truncate core.card_identifier, core.card restart identity")
        shops = dict(conn.execute("select shop_id, master_name from ref.shop").fetchall())
        snaps = conn.execute("select response_id, shop_id, source, fetched_at from raw.api_response"
                             " where source like '%.catalog' order by fetched_at, shop_id").fetchall()
        tot = dict(new=0, changed_ids=0, conflicts=0, by_name=0)
        for rid, shop_id, source, ts in snaps:
            payload = conn.execute("select payload from raw.api_response where response_id = %s", (rid,)).fetchone()[0]
            mp, rows = parse_snapshot(source, payload, shops[shop_id], latest_category_tree(conn, ts))
            s = apply_snapshot(conn, st['run_id'], shop_id, mp, rows, ts)
            for k in tot:
                tot[k] += s[k]
            print(f"{ts:%d.%m %H:%M} {shops[shop_id]:22} карточек {s['cards']:5} новых {s['new']:5} "
                  f"смен ID {s['changed_ids']:4} по названию {s['by_name']:3} конфликтов {s['conflicts']}")
        wb = openpyxl.load_workbook(MASTER, read_only=True, data_only=True)
        sm = sync_master(conn, wb, st['run_id'], conn.execute('select now()').fetchone()[0])
        st['rows_in'] = len(snaps)
        st['rows_changed'] = tot['new'] + tot['changed_ids']
        st['message'] = (f"снимков {len(snaps)}, карточек {tot['new']}, смен ID {tot['changed_ids']}, "
                         f"узнано по названию {tot['by_name']}, конфликтов {tot['conflicts']}; " + describe(sm))
        print(st['message'])
