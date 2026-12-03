# снимок каталога магазина -> core.card + core.card_identifier
# Карточка ищется по действующим идентификаторам в порядке ref.card_id_type.match_priority.
# Нашлась — та же карточка (card_id не меняется), изменившиеся ID закрываются и открываются новые.
# Не нашлась — новая карточка.
import os, sys
from common import ROOT

sys.path.insert(0, ROOT)
from listings import parse_ozon, parse_wb, parse_ym, ozon_categories  # noqa: E402

MP_PARSE = {'ozon.catalog': 'ozon', 'wb.catalog': 'wb', 'ym.catalog': 'ym'}


def identifiers(mp, r):
    """все внешние ID карточки из строки разбора listings.parse_*"""
    s = lambda v: str(v) if v not in (None, '') else None
    if mp == 'ozon':
        ids = {'ozon_product_id': s(r['product_id']), 'ozon_sku': s(r['mp_id']), 'ozon_offer_id': r['code']}
    elif mp == 'wb':
        ids = {'wb_nm_id': s(r['mp_id']), 'wb_imt_id': s(r['product_id']), 'wb_vendor_code': r['code']}
    else:
        ids = {'ym_market_sku': s(r['mp_id']), 'ym_offer_id': r['code']}
    return {k: v for k, v in ids.items() if v}


def parse_snapshot(source, payload, shop_name, cat):
    mp = MP_PARSE[source]
    if mp == 'ozon':
        return mp, parse_ozon(payload, shop_name, cat)
    if mp == 'wb':
        return mp, parse_wb(payload, shop_name)
    return mp, parse_ym(payload, shop_name)


def latest_category_tree(conn, before=None):
    row = conn.execute("select payload from raw.api_response where source = 'ozon.category_tree'"
                       " and (%s::timestamptz is null or fetched_at <= %s) order by fetched_at desc limit 1",
                       (before, before)).fetchone()
    if row is None:
        row = conn.execute("select payload from raw.api_response where source = 'ozon.category_tree'"
                           " order by fetched_at limit 1").fetchone()
    return ozon_categories(row[0])


def apply_snapshot(conn, run_id, shop_id, mp, rows, ts):
    """Записать один снимок каталога магазина на момент ts. Возвращает счётчики."""
    types = conn.execute("select id_type, match_priority, is_unique from ref.card_id_type where marketplace_code = %s",
                         (mp,)).fetchall()
    prio = [t for t, p, _ in sorted((x for x in types if x[1] is not None), key=lambda x: x[1])]
    unique = {t for t, _, u in types if u}
    active = {}  # (id_type, value) -> card_id; для неуникальных ID значение, общее у нескольких карточек, -> None
    for cid, t, v in conn.execute("select card_id, id_type, value from core.card_identifier"
                                  " where shop_id = %s and valid_to is null", (shop_id,)):
        active[(t, v)] = cid if (t, v) not in active or active[(t, v)] == cid else None
    current = {}  # card_id -> {id_type: value} действующих
    for cid, t, v in conn.execute("select card_id, id_type, value from core.card_identifier"
                                  " where shop_id = %s and valid_to is null", (shop_id,)):
        current.setdefault(cid, {})[t] = v

    stat = dict(cards=len(rows), new=0, changed_ids=0, conflicts=0, by_name=0)
    closes, opens = [], []
    main = prio[0]
    snap_ids = [identifiers(mp, r) for r in rows]
    in_snapshot = {i.get(main) for i in snap_ids} - {None}
    # неуникальный ID, который в снимке встречается у нескольких строк, для поиска не годится
    seen, ambiguous = set(), set()
    for i in snap_ids:
        for t, v in i.items():
            if t not in unique:
                (ambiguous if (t, v) in seen else seen).add((t, v))

    # проход 1: по идентификаторам в порядке приоритета
    match, taken = [], set()
    for ids in snap_ids:
        cid = None
        for t in prio:
            if not ids.get(t) or (t, ids[t]) in ambiguous:
                continue
            hit = active.get((t, ids[t]))
            if hit is None:
                continue
            # запасной ID не должен перетянуть чужую карточку: если главный (уникальный) ID найденной
            # карточки другой и он по-прежнему есть в этом снимке — это другая, живая карточка
            old_main = current.get(hit, {}).get(main)
            if main in unique and t != main and old_main and old_main != ids.get(main) and old_main in in_snapshot:
                continue
            cid = hit
            break
        if cid is not None and cid in taken:  # две строки снимка нашли одну карточку — вторая считается новой
            stat['conflicts'] += 1
            cid = None
        taken.add(cid)
        match.append(cid)

    # проход 2: строки с общим неуникальным ID (несколько артикулов ЯМ на одном marketSku, все переименованы сразу) —
    # среди карточек с тем же ID, которых нет в этом снимке, берём единственную с тем же названием и штрихкодами
    left = [k for k, cid in enumerate(match) if cid is None]
    if left:
        info = {cid: (n, sorted(b or [])) for cid, n, b in
                conn.execute("select card_id, name, barcodes from core.card where shop_id = %s", (shop_id,))}
        for k in left:
            r, ids = rows[k], snap_ids[k]
            cands = {cid for (t, v), cid in [((t, v), c) for c, d in current.items() for t, v in d.items()]
                     if t not in unique and t in prio and ids.get(t) == v and (t, v) in ambiguous and cid not in taken}
            for test in (lambda c: info[c] == (r['name'], sorted(r['barcodes'])),
                         lambda c: info[c][0] == r['name'],
                         lambda c: info[c][1] == sorted(r['barcodes'])):
                ok = [c for c in cands if c in info and test(c)]
                if len(ok) == 1:
                    match[k] = ok[0]
                    taken.add(ok[0])
                    stat['by_name'] += 1
                    break

    # проход 3: у карточки сменились сразу все ID (ЯМ 03.12: новый артикул и новый marketSku) — берём карточку
    # этого магазина, которой больше нет в снимке, с тем же названием и теми же непустыми штрихкодами, если она одна
    left = [k for k, cid in enumerate(match) if cid is None]
    if left:
        gone = {cid for cid, d in current.items() if d.get(main) not in in_snapshot and cid not in taken}
        info = {cid: (n, sorted(b or [])) for cid, n, b in
                conn.execute("select card_id, name, barcodes from core.card where shop_id = %s and card_id = any(%s)",
                             (shop_id, list(gone)))}
        for k in left:
            r = rows[k]
            if not r['barcodes']:
                continue
            ok = [c for c in gone - taken if c in info and info[c] == (r['name'], sorted(r['barcodes']))]
            if len(ok) == 1:
                match[k] = ok[0]
                taken.add(ok[0])
                stat['by_name'] += 1

    for r, ids, cid in zip(rows, snap_ids, match):
        vals =(r['code'], str(r['mp_id']) if r['mp_id'] else None, str(r['product_id']) if r['product_id'] else None,
                r['name'], r['category'], r['brand'] or None, r['archived'], r['hidden'], r['status'] or None, r['barcodes'])
        if cid is None:
            cid = conn.execute("""insert into core.card (shop_id, offer_id, mp_sku, mp_product_id, name, category, brand,
                                    is_archived, is_hidden, mp_status, barcodes, first_seen_at, last_seen_at)
                                  values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning card_id""",
                               (shop_id, *vals, ts, ts)).fetchone()[0]
            stat['new'] += 1
        else:
            conn.execute("""update core.card set offer_id = %s, mp_sku = %s, mp_product_id = %s, name = %s, category = %s,
                                brand = %s, is_archived = %s, is_hidden = %s, mp_status = %s, barcodes = %s,
                                last_seen_at = greatest(last_seen_at, %s),
                                updated_at = case when (offer_id, mp_sku, mp_product_id, name, category, brand, is_archived,
                                                        is_hidden, mp_status, barcodes)
                                                   is distinct from (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::text[])
                                                  then now() else updated_at end
                            where card_id = %s""", (*vals, ts, *vals, cid))
        have = current.get(cid, {})
        for t, v in ids.items():
            if have.get(t) == v:
                continue
            if t in have:
                closes.append((ts, cid, t))
                stat['changed_ids'] += 1
            opens.append((cid, shop_id, t, v, ts, run_id))
    # сначала закрыть все сменившиеся ID, потом открыть новые: значение может перейти от одной карточки к другой
    for ts_, cid, t in closes:
        conn.execute("update core.card_identifier set valid_to = %s where card_id = %s and id_type = %s and valid_to is null",
                     (ts_, cid, t))
    for o in opens:
        # уникальное значение ещё числится за другой карточкой (её уже нет в снимке) — закрыть у неё
        if o[2] in unique:
            conn.execute("update core.card_identifier set valid_to = %s where shop_id = %s and id_type = %s and value = %s"
                         " and valid_to is null and card_id <> %s", (o[4], o[1], o[2], o[3], o[0]))
        conn.execute("insert into core.card_identifier (card_id, shop_id, id_type, value, valid_from, load_run_id)"
                     " values (%s, %s, %s, %s, %s, %s)", o)
    return stat
