# Проверки справочника в базе: python -m pytest tests -v
# Тесты читают рабочую базу (только чтение) и проверяют инварианты карточек и их истории.
import os, sys, json
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etl'))
from common import connect  # noqa: E402
from cards import parse_snapshot, latest_category_tree  # noqa: E402


@pytest.fixture(scope='module')
def db():
    with connect() as c:
        yield c


def one(db, sql, *a):
    return db.execute(sql, a).fetchone()[0]


def test_latest_snapshot_cards_present_once(db):
    """каждая строка последнего снимка магазина = ровно одна карточка, увиденная в этом снимке"""
    for shop_id, name, source, ts, payload in db.execute("""
            select distinct on (r.shop_id) r.shop_id, s.master_name, r.source, r.fetched_at, r.payload
            from raw.api_response r join ref.shop s using (shop_id)
            where r.source like '%.catalog' order by r.shop_id, r.fetched_at desc""").fetchall():
        _, rows = parse_snapshot(source, payload, name, latest_category_tree(db, ts))
        seen = one(db, "select count(*) from core.card where shop_id = %s and last_seen_at = %s", shop_id, ts)
        assert seen == len(rows), f'{name}: в снимке {len(rows)}, в базе {seen}'


def test_each_live_card_has_one_current_offer_id(db):
    """у живой карточки ровно один действующий артикул. У ушедшей может не быть ни одного:
    так бывает, когда площадка слила две карточки и артикул перешёл к оставшейся (ЯМ 29.10, 11 случаев)"""
    bad = one(db, """select count(*) from (
        select c.card_id from core.card c
        left join core.card_identifier i on i.card_id = c.card_id and i.valid_to is null
             and i.id_type in ('ozon_offer_id', 'wb_vendor_code', 'ym_offer_id')
        where c.last_seen_at = (select max(last_seen_at) from core.card c2 where c2.shop_id = c.shop_id)
        group by c.card_id having count(i.value) <> 1) x""")
    assert bad == 0


def test_current_offer_id_matches_card(db):
    assert one(db, """select count(*) from core.card c join core.card_identifier i on i.card_id = c.card_id
        and i.valid_to is null and i.id_type in ('ozon_offer_id', 'wb_vendor_code', 'ym_offer_id')
        where i.value <> c.offer_id""") == 0


def test_history_periods_do_not_overlap(db):
    assert one(db, """select count(*) from core.card_identifier a join core.card_identifier b
        on a.card_id = b.card_id and a.id_type = b.id_type and a.valid_from < b.valid_from
        where a.valid_to is null or a.valid_to > b.valid_from""") == 0


def test_rename_keeps_card(db):
    """ЯМ 27.10 переименовал 10040BL -> NAS-100x40-BL-I при том же marketSku: это одна карточка с двумя артикулами"""
    cards = db.execute("""select distinct card_id from core.card_identifier where shop_id = 8 and id_type = 'ym_offer_id'
                          and value in ('10040BL', 'NAS-100x40-BL-I')""").fetchall()
    assert len(cards) == 1


def test_no_broken_history(db):
    """нет пары «карточка пропала — появилась новая с тем же названием и штрихкодами» в том же магазине"""
    pairs = db.execute("""
        with last as (select shop_id, max(last_seen_at) m from core.card group by 1)
        select g.card_id, g.offer_id, n.card_id, n.offer_id
        from core.card g join last l on l.shop_id = g.shop_id and g.last_seen_at < l.m
        join core.card n on n.shop_id = g.shop_id and n.card_id <> g.card_id and n.first_seen_at > g.last_seen_at
             and n.name = g.name and n.barcodes = g.barcodes and n.barcodes <> '{}'""").fetchall()
    assert not pairs, pairs[:10]


def test_all_live_cards_linked_to_product(db):
    assert one(db, """select count(*) from core.card c where product_id is null and not is_excluded
        and last_seen_at = (select max(last_seen_at) from core.card c2 where c2.shop_id = c.shop_id)""") == 0


def test_microfiber_linked_across_marketplaces(db):
    """микрофибра DAN1–DAN9: карточки Ozon (с 17.11) и WB — один товар в группе «Микрофибра»"""
    rows = db.execute("""select p.internal_code, p.product_group, count(distinct s.marketplace_code)
        from core.product p join core.card c using (product_id) join ref.shop s using (shop_id)
        where p.internal_code ~ '^DAN[1-9]$' group by 1, 2""").fetchall()
    assert len(rows) == 9 and all(g == 'Микрофибра' and n == 2 for _, g, n in rows), rows


def test_renamed_on_one_marketplace_stays_one_product(db):
    """17.11 Ozon переименовал пледы (Коса/белый -> КосыПлед-90*160-белый), WB только 03.12: товар не должен распасться.
    Карточка WB ищется по nmID 43982603 (бывший артикул Коса/белый), а не по артикулу — он меняется"""
    a = db.execute("select product_id from core.v_card where shop = 'Ozon 2' and offer_id = 'КосыПлед-90*160-белый'").fetchone()
    b = db.execute("select product_id from core.v_card where shop = 'WB 2' and mp_sku = '43982603'").fetchall()
    assert a and b and {x[0] for x in b} == {a[0]}


def test_product_rename_keeps_product_id(db):
    """смена внутреннего артикула в справочнике не создаёт новый товар: старый код есть в истории того же product_id"""
    pid = one(db, "select product_id from core.product_code_history where internal_code = 'ВАФ2Х/БЕЖ'")
    assert one(db, "select internal_code from core.product where product_id = %s", pid) != 'ВАФ2Х/БЕЖ'


def test_no_manual_test_rows_left(db):
    assert one(db, "select count(*) from core.product where internal_code like 'TEST-%%'") == 0


def test_old_article_finds_card(db):
    """старый артикул из заказа находит ту же карточку, что и новый (так будут привязываться заказы на этапе 2)"""
    old, new = db.execute("""
        select o.card_id, n.card_id from core.card_identifier o
        join core.card_identifier n on n.shop_id = o.shop_id and n.id_type = o.id_type and n.value = 'NAS-100x40-BL-I'
        where o.shop_id = 8 and o.id_type = 'ym_offer_id' and o.value = '10040BL'""").fetchone()
    assert old == new
