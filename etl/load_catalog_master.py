# справочник номенклатуры в базу:
#   1) последний снимок каталога каждого магазина из raw.api_response -> core.card, core.card_identifier
#   2) листы «Товары», «Карточки», «Убрано вручную» справочника -> core.product, core.product_code_history,
#      связь core.card.product_id, пометки «исключён»
# Товар узнаётся по своим карточкам: если внутренний артикул в справочнике сменился (площадка переименовала
# карточки), product_id остаётся прежним, а смена пишется в core.product_code_history.
# Сначала загрузите файлы каталогов: python etl/load_raw_catalogs.py
# python etl/load_catalog_master.py [путь к справочнику]
import re, sys, collections
import openpyxl
from common import connect, load_run
from cards import parse_snapshot, apply_snapshot, latest_category_tree

MASTER = sys.argv[1] if len(sys.argv) > 1 else r'data/product_master.xlsx'
ST_MANUAL = 'добавлен вручную, на МП нет'


def num(v):
    return v if isinstance(v, (int, float)) else None


def rows_of(ws):
    it = ws.iter_rows(values_only=True)
    hdr = [str(h or '') for h in next(it)]
    return [dict(zip(hdr, r)) for r in it if any(r)]


def read_master(wb):
    """-> entries {код: атрибуты}, card_map {(магазин, артикул, sku): код}, excluded_cards {(магазин, артикул, sku): причина}"""
    entries, card_map, excluded_cards = {}, {}, {}
    for p in rows_of(wb['Товары']):
        code = p['Внутренний артикул (черновик)']
        entries[code] = dict(mp_code=p['Внутренний артикул на МП'], group=p['Группа'], line=p['Линейка'],
                             h=num(p['Высота, см']), w=num(p['Ширина, см']), color=p['Цвет'], active=p['Активен'] == 'да',
                             status=p['Статус по всем МП'], note=p['Что проверить'],
                             source='вручную' if p['Статус по всем МП'] == ST_MANUAL else 'мп', excluded=None)
    for c in rows_of(wb['Карточки']):
        card_map[(c['Магазин'], str(c['Артикул']), str(c['SKU / nmID'] or ''))] = c['Внутренний артикул']
    if 'Убрано вручную' in wb.sheetnames:
        for x in rows_of(wb['Убрано вручную']):
            key = (x['Магазин'], str(x['Артикул в магазине']), str(x['SKU / nmID'] or ''))
            if x['Что'] == 'товар':
                entries[x['Внутренний артикул']] = dict(group=x['Группа'], excluded=x['Причина'] or 'убран вручную', partial=True)
            elif x['Что'] == 'карточка товара':
                card_map[key] = x['Внутренний артикул']
            else:
                excluded_cards[key] = x['Причина'] or 'убрана вручную'
    return entries, card_map, excluded_cards


def live_cards(conn):
    """карточки из последних снимков: (магазин, артикул, sku) -> (card_id, product_id); запасной ключ без sku"""
    full, by_code = {}, collections.defaultdict(list)
    for card_id, shop, offer, sku, pid in conn.execute(
            "select c.card_id, s.master_name, c.offer_id, coalesce(c.mp_sku, ''), c.product_id from core.card c"
            " join ref.shop s using (shop_id)"
            " where c.last_seen_at = (select max(last_seen_at) from core.card c2 where c2.shop_id = c.shop_id)"):
        full[(shop, offer, sku)] = (card_id, pid)
        by_code[(shop, offer)].append((card_id, pid))
    return full, by_code


def find_card(full, by_code, key):
    """18-значные SKU ЯМ Excel хранит числом с потерей точности — запасной поиск по магазину и артикулу"""
    if key in full:
        return full[key]
    alt = by_code.get(key[:2], [])
    return alt[0] if len(alt) == 1 else None


def sync_master(conn, wb, run_id, now):
    entries, card_map, excluded_cards = read_master(wb)
    full, by_code = live_cards(conn)

    # карточки каждого товара справочника и их нынешние товары в базе
    cards_of = collections.defaultdict(list)
    for key, code in card_map.items():
        hit = find_card(full, by_code, key)
        if hit:
            cards_of[code].append(hit)
    by_code_db = dict(conn.execute("select internal_code, product_id from core.product").fetchall())

    # 1. какому product_id соответствует каждый товар справочника: по большинству его карточек, иначе по артикулу
    claimed, pid_of, merged = set(), {}, []
    for code in sorted(entries, key=lambda k: -len(cards_of[k])):
        votes = collections.Counter(pid for _, pid in cards_of[code] if pid)
        pick = next((pid for pid, _ in votes.most_common() if pid not in claimed), None)
        if pick is None and by_code_db.get(code) and by_code_db[code] not in claimed:
            pick = by_code_db[code]
        if pick:
            claimed.add(pick)
            if len(votes) > 1:
                merged.append(code)
        pid_of[code] = pick

    # 2. смена артикула: сначала освободить коды (временные), затем выставить новые — коды могут меняться местами
    cur = dict(conn.execute("select product_id, internal_code from core.product").fetchall())
    renames = {pid: code for code, pid in pid_of.items() if pid and cur[pid] != code}
    blockers = {by_code_db[c] for c in renames.values() if c in by_code_db and by_code_db[c] not in renames}
    for pid in set(renames) | blockers:
        conn.execute("update core.product set internal_code = internal_code || '#' || product_id where product_id = %s", (pid,))
    for pid in blockers:  # товар, чей код теперь у другого, выбывает и хранит код с пометкой
        conn.execute("update core.product_code_history set valid_to = %s where product_id = %s and valid_to is null", (now, pid))
    for pid, code in renames.items():
        conn.execute("update core.product set internal_code = %s where product_id = %s", (code, pid))
        conn.execute("update core.product_code_history set valid_to = %s where product_id = %s and valid_to is null", (now, pid))
        conn.execute("insert into core.product_code_history values (%s, %s, %s, null, %s)", (pid, code, now, run_id))

    # 3. атрибуты; новые товары
    changed = new = 0
    for code, e in entries.items():
        pid = pid_of[code]
        if e.get('partial'):  # убранный вручную товар: в справочнике только группа и причина
            if pid is None:
                continue
            n = conn.execute("update core.product set is_excluded = true, exclude_reason = %s, last_seen_at = %s,"
                             " is_retired = false, updated_at = now() where product_id = %s and (not is_excluded or"
                             " exclude_reason is distinct from %s)", (e['excluded'], now, pid, e['excluded'])).rowcount
            conn.execute("update core.product set last_seen_at = %s where product_id = %s", (now, pid))
            changed += n
            continue
        vals = (e['mp_code'], e['group'], e['line'], e['h'], e['w'], e['color'], e['active'], e['status'], e['note'], e['source'])
        if pid is None:
            pid = conn.execute("""insert into core.product (internal_code, mp_code, product_group, line, height_cm, width_cm,
                                      color, is_active, status_all_mp, check_note, source, first_seen_at, last_seen_at)
                                  values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning product_id""",
                               (code, *vals, now, now)).fetchone()[0]
            conn.execute("insert into core.product_code_history values (%s, %s, %s, null, %s)", (pid, code, now, run_id))
            pid_of[code] = pid
            new += 1
            continue
        n = conn.execute("""update core.product set mp_code = %s, product_group = %s, line = %s, height_cm = %s, width_cm = %s,
                                color = %s, is_active = %s, status_all_mp = %s, check_note = %s, source = %s,
                                is_excluded = false, exclude_reason = null, is_retired = false, updated_at = now()
                            where product_id = %s and (mp_code, product_group, line, height_cm, width_cm, color, is_active,
                                  status_all_mp, check_note, source, is_excluded, is_retired)
                                  is distinct from (%s, %s, %s, %s::numeric, %s::numeric, %s, %s, %s, %s, %s, false, false)""",
                         (*vals, pid, *vals)).rowcount
        conn.execute("update core.product set last_seen_at = %s where product_id = %s", (now, pid))
        changed += n
    retired = conn.execute("update core.product set is_retired = true, updated_at = now()"
                           " where last_seen_at < %s and not is_retired", (now,)).rowcount
    conn.execute("update core.product_code_history h set valid_to = %s from core.product p"
                 " where p.product_id = h.product_id and p.is_retired and h.valid_to is null"
                 " and h.internal_code <> p.internal_code", (now,))

    # 4. связь карточка -> товар, исключённые карточки
    linked = unlinked = 0
    for (shop, offer, sku), (card_id, _) in full.items():
        key = (shop, offer, sku)
        code = card_map.get(key)
        why = excluded_cards.get(key)
        if code is None and why is None and len(by_code.get((shop, offer), [])) == 1:
            alt = [k for k in card_map if k[:2] == (shop, offer)]
            alt_x = [k for k in excluded_cards if k[:2] == (shop, offer)]
            code = card_map[alt[0]] if len(alt) == 1 else None
            why = excluded_cards[alt_x[0]] if len(alt_x) == 1 else None
        pid = pid_of.get(code) if code else None
        unlinked += pid is None and why is None
        linked += conn.execute(
            "update core.card set product_id = %s, is_excluded = %s, exclude_reason = %s, updated_at = now()"
            " where card_id = %s and (product_id, is_excluded, exclude_reason) is distinct from (%s, %s, %s)",
            (pid, why is not None, why, card_id, pid, why is not None, why)).rowcount
    # связь с товаром из листа «Карточки» берётся и для полей разбора
    for c in rows_of(wb['Карточки']):
        hit = find_card(full, by_code, (c['Магазин'], str(c['Артикул']), str(c['SKU / nmID'] or '')))
        if hit:
            conn.execute("update core.card set link_basis = %s, link_confidence = %s, link_note = %s where card_id = %s"
                         " and (link_basis, link_confidence, link_note) is distinct from (%s, %s, %s)",
                         (c['Основание связи'], c['Уверенность'], c['Примечание'], hit[0],
                          c['Основание связи'], c['Уверенность'], c['Примечание']))
    gone = link_gone_cards(conn, set(c for c, _ in full.values()))
    excluded = sum(1 for e in entries.values() if e.get('excluded'))
    return dict(products=len(entries), new=new, changed=changed, renamed=len(renames), retired=retired, merged=len(merged),
                excluded_products=excluded, excluded_cards=len(excluded_cards), linked=linked, unlinked=unlinked,
                gone_linked=gone)


TAIL = re.compile(r'(-2|-OLD|-old|_old)$')


def link_gone_cards(conn, live_ids):
    """карточки, которые площадка убрала до того, как попали в справочник (ЯМ 27.10, архив WB «…-OLD»), остаются
    без товара — а заказы по ним есть. Связываем по артикулу: любой прежний артикул карточки (или он же без хвоста
    -2 / -OLD) = внутренний артикул товара или артикул живой карточки с товаром на той же площадке.
    Только если товар находится однозначно. Связи уже связанных карточек не трогаются"""
    codes = {}
    for pid, code in conn.execute("select product_id, internal_code from core.product where not is_retired and not is_excluded"):
        codes.setdefault(code, set()).add(pid)
    by_offer = {}
    for mp, offer, pid in conn.execute("""select s.marketplace_code, c.offer_id, c.product_id from core.card c
            join ref.shop s using (shop_id) where c.product_id is not null and not c.is_excluded"""):
        by_offer.setdefault((mp, offer), set()).add(pid)
    n = 0
    for card_id, mp, offers in conn.execute("""
            select c.card_id, s.marketplace_code, array_agg(distinct i.value)
              from core.card c join ref.shop s using (shop_id)
              join core.card_identifier i on i.card_id = c.card_id and i.id_type in ('ozon_offer_id', 'wb_vendor_code', 'ym_offer_id')
             where c.product_id is null and not c.is_excluded group by 1, 2""").fetchall():
        if card_id in live_ids:
            continue
        hits, why, exact = set(), None, True
        for o in offers:
            for cand, ex in ((o, True), (TAIL.sub('', o), False)):
                found = codes.get(cand, set()) | by_offer.get((mp, cand), set())
                if found:
                    hits |= found
                    if why is None or (ex and not exact):
                        why, exact = f'ушедшая карточка: артикул {o}' + ('' if ex else f' без хвоста = {cand}'), ex
        if len(hits) == 1:
            n += conn.execute("update core.card set product_id = %s, link_basis = %s, link_confidence = %s, updated_at = now()"
                              " where card_id = %s", (hits.pop(), why, 'точно' if exact else 'проверить', card_id)).rowcount
    return n


def load_latest_cards(conn, run_id):
    """последний снимок каждого магазина, если он новее того, что уже в core.card"""
    shops = conn.execute("select shop_id, master_name from ref.shop where api_status = 'подключён'").fetchall()
    out = []
    for shop_id, name in shops:
        snap = conn.execute("select source, fetched_at, payload from raw.api_response where shop_id = %s"
                            " and source like '%%.catalog' order by fetched_at desc limit 1", (shop_id,)).fetchone()
        if not snap:
            continue
        seen = conn.execute("select max(last_seen_at) from core.card where shop_id = %s", (shop_id,)).fetchone()[0]
        if seen and seen >= snap[1]:
            continue
        mp, rows = parse_snapshot(snap[0], snap[2], name, latest_category_tree(conn, snap[1]))
        st = apply_snapshot(conn, run_id, shop_id, mp, rows, snap[1])
        out.append(f"{name}: {st['cards']} карточек, новых {st['new']}, смен ID {st['changed_ids']}"
                   + (f", конфликтов {st['conflicts']}" if st['conflicts'] else ''))
    return out


def describe(s):
    return (f"товаров {s['products']} (новых {s['new']}, изменено {s['changed']}, сменили внутренний артикул {s['renamed']}, "
            f"выбыло {s['retired']}, склеено из нескольких {s['merged']}, исключено вручную {s['excluded_products']}); "
            f"карточек исключено вручную {s['excluded_cards']}; связей карточка-товар изменено {s['linked']}, без товара {s['unlinked']}; "
            f"ушедших карточек связано по артикулу {s.get('gone_linked', 0)}")


if __name__ == '__main__':
    wb = openpyxl.load_workbook(MASTER, read_only=True, data_only=True)
    with connect() as conn:
        with load_run(conn, 'catalog_master', {'master': MASTER}) as st:
            now = conn.execute("select now()").fetchone()[0]
            shops = load_latest_cards(conn, st['run_id'])
            s = sync_master(conn, wb, st['run_id'], now)
            st['rows_in'] = s['products']
            st['rows_changed'] = s['new'] + s['changed'] + s['renamed'] + s['linked']
            st['message'] = '; '.join(shops + [describe(s)])
            print(st['message'].replace('; ', '\n'))
