# Проверки заказов и продаж: разбор записей API (без базы) и инварианты core.order_item / core.sale_event (чтение базы)
import os, sys
from datetime import datetime, timedelta, timezone
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etl'))
from common import connect  # noqa: E402
from orders import MSK, ts, parse_ozon, parse_ym, parse_wb_order, parse_wb_sale, CardIndex  # noqa: E402


@pytest.fixture(scope='module')
def db():
    with connect() as c:
        yield c


def one(db, sql, *a):
    return db.execute(sql, a or None).fetchone()[0]


# --- разбор записей

def test_wb_time_is_moscow():
    """WB отдаёт время МСК без пояса; Ozon — UTC с Z"""
    assert ts('2026-11-16T23:30:00', msk_naive=True).astimezone(MSK).date().isoformat() == '2026-11-16'
    assert ts('2026-11-16T22:30:00Z').astimezone(MSK).date().isoformat() == '2026-11-17'
    assert ts('0001-01-01T00:00:00', True) is None


def test_ozon_same_sku_twice_in_posting():
    """один SKU дважды в отправлении — две позиции с разными ключами, цена покупателя из financial_data"""
    p = {'posting_number': '1-1-1', 'order_number': '1-1', 'status': 'delivered', 'in_process_at': '2026-11-10T10:00:00Z',
         'products': [{'sku': 5, 'offer_id': 'A', 'quantity': 1, 'price': '100'},
                      {'sku': 5, 'offer_id': 'A', 'quantity': 2, 'price': '90'}],
         'financial_data': {'products': [{'product_id': 5, 'customer_price': {'amount': '80'}, 'old_price': 200}]}}
    its = parse_ozon(p, 'fbs')
    assert [i['item_key'] for i in its] == ['5', '5#2']
    assert its[0]['buyer_price'] == 80 and its[0]['price'] == 100 and its[1]['qty'] == 2 and its[0]['scheme'] == 'FBS'


def test_ym_prices_and_status_dates():
    o = {'id': 7, 'creationDate': '2026-11-15', 'statusUpdateDate': '2026-11-16T13:04:15.211+03:00', 'status': 'DELIVERED',
         'items': [{'shopSku': 'X', 'marketSku': 9, 'count': 1, 'prices': [
             {'type': 'MARKETPLACE', 'costPerItem': 14348.0}, {'type': 'BUYER', 'costPerItem': 8845.0}]}]}
    it = parse_ym(o, 'FBS')[0]
    assert (it['price'], it['buyer_price'], it['ext_sku']) == (14348, 8845, '9')
    assert it['delivered_at'] is not None and it['ordered_at'].astimezone(MSK).date().isoformat() == '2026-11-15'


def test_wb_sale_and_return_signs():
    base = {'srid': 's1', 'nmId': 1, 'date': '2026-11-10T12:00:00', 'priceWithDisc': 500, 'finishedPrice': 400, 'forPay': 300}
    s = parse_wb_sale({**base, 'saleID': 'S1'})
    r = parse_wb_sale({**base, 'saleID': 'R1', 'forPay': -300})
    assert (s['event_type'], s['qty'], s['for_pay']) == ('выкуп', 1, 300)
    assert (r['event_type'], r['qty'], r['for_pay'], r['price']) == ('возврат', -1, -300, -500)
    o = parse_wb_order({**base, 'isCancel': True, 'cancelDate': '2026-11-11T00:00:00', 'warehouseType': 'Склад продавца'})[0]
    assert (o['status_code'], o['scheme'], o['qty']) == ('cancelled', 'FBS', 1)


def test_card_index_before_first_snapshot():
    """заказ раньше первого снимка каталога (27.10) находит карточку по тому ID, что был первым"""
    ci = CardIndex.__new__(CardIndex)
    t = lambda d: datetime.fromisoformat(d).replace(tzinfo=timezone.utc)
    far = datetime(9999, 1, 1, tzinfo=timezone.utc)
    ci.ix = {(1, 'ozon_offer_id', 'OLD'): [(t('2026-10-27'), t('2026-11-05'), 10)],
             (1, 'ozon_offer_id', 'NEW'): [(t('2026-11-05'), far, 10)],
             (8, 'ym_market_sku', '5'): [(t('2026-10-27'), far, 20), (t('2026-10-27'), far, 21)]}
    assert ci.at(1, 'ozon_offer_id', 'OLD', t('2026-03-01')) == 10
    assert ci.at(1, 'ozon_offer_id', 'OLD', t('2026-11-10')) == 10   # после переименования — последняя карточка
    assert ci.at(8, 'ym_market_sku', '5', t('2026-11-10')) is None   # общий marketSku — неоднозначно


# --- инварианты базы

def test_orders_loaded(db):
    assert one(db, "select count(distinct shop_id) from core.order_item") >= 7, 'заказы есть не у всех магазинов'


def test_order_date_is_moscow_date(db):
    assert one(db, "select count(*) from core.order_item where order_date <> (ordered_at at time zone 'Europe/Moscow')::date") == 0


def test_statuses_known(db):
    """каждый статус есть в ref.order_status, группа совпадает"""
    bad = db.execute("""select s.marketplace_code, oi.status_code, count(*) from core.order_item oi join ref.shop s using (shop_id)
        left join ref.order_status st on st.marketplace_code = s.marketplace_code and st.status_code = oi.status_code
        where st.status_group is distinct from oi.status_group group by 1, 2""").fetchall()
    assert not bad, f'неизвестные статусы: {bad}'


def test_every_item_has_status_history(db):
    assert one(db, """select count(*) from core.order_item oi where not exists
        (select 1 from core.order_item_status_history h where h.order_item_id = oi.order_item_id)""") == 0


def test_items_without_card_or_product_below_half_percent(db):
    """позиции без карточки или без товара — не больше 0,5% в каждом магазине. Без карточки — заказы карточек,
    удалённых площадкой до первого снимка каталога (27.10); без товара — карточки, ушедшие до справочника 16.11"""
    for shop, items, no_card, no_product in db.execute(
            "select shop, items, no_card, no_product from mart.v_orders_quality").fetchall():
        assert no_card <= max(5, items * 0.005), f'{shop}: без карточки {no_card} из {items}'
        assert no_product <= max(30, items * 0.005), f'{shop}: без товара {no_product} из {items}'


def test_wb_outcome_matches_sales(db):
    """WB: у позиции с возвратом — статус returned, с выкупом без возврата — sold"""
    bad = one(db, """select count(*) from core.order_item oi join (
            select order_item_id, bool_or(event_type = 'возврат') r from core.sale_event where order_item_id is not null group by 1
        ) e using (order_item_id)
        where oi.status_code <> case when e.r then 'returned' else 'sold' end""")
    assert bad == 0


def test_sale_event_sign(db):
    assert one(db, """select count(*) from core.sale_event where (event_type = 'выкуп') <> (qty > 0)
        or (event_type = 'выкуп') <> (event_key like 'S%')""") == 0


def test_daily_mart_matches_items(db):
    """витрина по дням сходится с позициями до штуки и рубля"""
    a = db.execute("select sum(qty), sum(qty * price) from core.order_item").fetchone()
    b = db.execute("select sum(orders_qty), sum(orders_amount) from mart.v_orders_daily").fetchone()
    assert a == b
