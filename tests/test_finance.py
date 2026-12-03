# Проверки финансов: разбор записей площадок (без базы) и инварианты core.fin_line (чтение базы)
import os, sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etl'))
from common import connect  # noqa: E402
from finance import parse_ozon, parse_wb, parse_ym_netting, parse_ym_order, netting_key  # noqa: E402


@pytest.fixture(scope='module')
def db():
    with connect() as c:
        yield c


def one(db, sql, *a):
    return db.execute(sql, a or None).fetchone()[0]


def amt(x):
    return {'amount': str(x), 'currency': 'RUB'}


# --- разбор записей

def test_ozon_posting_lines_sum_to_total():
    """отправление: продажа + комиссия + услуги доставки = total_amount; бонусы Ozon и соинвест — не деньги продавца"""
    a = {'accrual_id': 1, 'date': '2026-11-10', 'total_amount': amt(8127.36), 'unit_number': '1-1-1',
         'accrued_category': 'POSTING',
         'posting': {'delivery_schema': 'Fbs', 'products': [{
             'sku': 5, 'quantity': 1,
             'delivery': {'total_accrued': amt(-630), 'services': [{'type_id': 32, 'accrued': amt(-595)},
                                                                   {'type_id': 16, 'accrued': amt(-35)}]},
             'commission': {'sale_amount': amt(12163), 'commission': amt(-3405.64), 'bonus': amt(5632.67),
                            'coinvestment': amt(64.66)}}]}}
    ls = parse_ozon(a)
    assert round(sum(x['amount'] for x in ls), 2) == 8127.36
    assert {x['type_code'] for x in ls} == {'sale', '69', '32', '16'}
    assert next(x for x in ls if x['type_code'] == 'sale')['qty'] == 1 and ls[0]['scheme'] == 'FBS'


def test_ozon_return_and_unknown_block():
    """возврат — sale_amount с минусом и qty −1; неразобранный остаток — отдельной строкой, итог сходится"""
    a = {'accrual_id': 2, 'date': '2026-11-10', 'total_amount': amt(-1100), 'unit_number': '1-1-1',
         'accrued_category': 'POSTING', 'container_fees': [{'x': 1}],
         'posting': {'products': [{'sku': 5, 'quantity': 1, 'commission': {'sale_amount': amt(-1000)}}]}}
    ls = parse_ozon(a)
    assert ls[0]['type_code'] == 'return' and ls[0]['qty'] == -1
    assert ls[-1]['type_code'] == 'POSTING:прочее' and ls[-1]['amount'] == -100
    # минус по продаже вместе с услугой доставки — отмена продажи (невыкуп), как в балансе Ozon
    a.pop('container_fees')
    a['posting']['products'][0]['delivery'] = {'total_accrued': amt(-100), 'services': [{'type_id': 59, 'accrued': amt(-100)}]}
    assert [x['type_code'] for x in parse_ozon(a)] == ['sale_cancel', '59']


def test_wb_sale_split_equals_for_pay():
    x = {'rrdId': 1, 'sellerOperName': 'Продажа', 'docTypeName': 'Продажа', 'rrDate': '2026-11-10', 'quantity': 1,
         'retailPriceWithDisc': 1000, 'forPay': 640, 'acquiringFee': 40, 'nmId': 7, 'srid': 's1', 'reportId': 9}
    ls = parse_wb(x)
    assert round(sum(l['amount'] for l in ls), 2) == 640
    assert [(l['type_code'], l['amount']) for l in ls] == [('Продажа|выручка', 1000), ('Продажа|комиссия', -320),
                                                           ('Продажа|эквайринг', -40)]
    r = parse_wb({**x, 'rrdId': 2, 'sellerOperName': 'Возврат', 'docTypeName': 'Возврат'})
    assert round(sum(l['amount'] for l in r), 2) == -640 and r[0]['qty'] == -1


def test_wb_costs_and_correction_sign():
    d = parse_wb({'rrdId': 3, 'sellerOperName': 'Логистика', 'docTypeName': '', 'rrDate': '2026-08-01',
                  'deliveryService': 150, 'bonusTypeName': 'К клиенту при продаже'})
    assert [(l['type_code'], l['amount']) for l in d] == [('Логистика|к клиенту', -150)]
    k = parse_wb({'rrdId': 4, 'sellerOperName': 'Корректировка', 'docTypeName': '', 'rrDate': '2026-09-16',
                  'additionalPayment': 100, 'bonusTypeName': 'РКВВ.ИУ.Выплата по Программе сотрудничества'})
    assert [(l['type_code'], l['amount']) for l in k] == [('Корректировка|программа сотрудничества', -100)]


def test_ym_netting_key_ignores_payment_status():
    r = {'TRANSACTION_DATE': '23.07.2026 20:25', 'ORDER_ID': '5', 'SHOP_SKU': 'A', 'COUNT': '1', 'TRANSACTION_SUM': '100',
         'TRANSACTION_TYPE': 'Начисление', 'TRANSACTION_SOURCE': 'Платёж покупателя', 'MODEL': 'FBS',
         'PAYMENT_STATUS': 'Будет переведён'}
    assert netting_key(r) == netting_key({**r, 'PAYMENT_STATUS': 'Переведён по графику выплат', 'MODEL': 'FBY'})
    # файл, пересохранённый через pandas, даёт тот же ключ
    assert netting_key(r) == netting_key({**r, 'ORDER_ID': '5.0', 'COUNT': '1.0', 'TRANSACTION_SUM': '100.0'})
    assert parse_ym_netting({**r, 'ORDER_ID': '5.0'}, 'k')[0]['posting_number'] == '5'
    # платёж без даты доставки — «заказ не доставлен»; с датой доставки — датой доставки
    assert parse_ym_netting(r, 'k')[0]['type_code'] == 'Платёж покупателя: заказ не доставлен'
    ln = parse_ym_netting({**r, 'ORDER_DELIVERY_DATE': '01.08.2026 12:19'}, 'k')[0]
    assert (ln['type_code'], ln['amount'], ln['qty'], str(ln['op_date'])) == ('Платёж покупателя', 100, 1, '2026-08-01')
    rt = parse_ym_netting({**r, 'TRANSACTION_SOURCE': 'Возврат платежа покупателя', 'TRANSACTION_SUM': '-100',
                           'TRANSACTION_DATE': '10.08.2026 10:00', 'ORDER_DELIVERY_DATE': '01.08.2026 12:19'}, 'k')[0]
    assert (rt['qty'], str(rt['op_date'])) == (-1, '2026-08-10')


def test_ym_order_services_date():
    o = {'id': 7, 'status': 'DELIVERED', 'creationDate': '2026-11-01', 'statusUpdateDate': '2026-11-07T17:49:13+03:00',
         'items': [{'shopSku': 'A'}], 'commissions': [{'type': 'FEE', 'actual': 997.3}, {'type': 'AGENCY', 'actual': 0}]}
    ls = parse_ym_order(o, 'FBS')
    assert [(l['type_code'], l['amount'], str(l['op_date'])) for l in ls] == [('услуга:FEE', -997.3, '2026-11-07')]


# --- инварианты базы

def test_finance_loaded_for_all_shops(db):
    assert one(db, "select count(distinct shop_id) from core.fin_line") == 8


def test_all_types_mapped(db):
    """каждый тип операции отнесён к статье; новый тип -> дописать в ref_data/fin_types.csv"""
    rows = db.execute("select shop, unmapped_lines, unmapped_amount from mart.v_fin_quality where unmapped_lines > 0").fetchall()
    assert not rows, f'не разнесено: {rows}'


def test_ozon_lines_equal_accrual_totals(db):
    """Ozon: сумма строк = сумма total_amount последних версий начислений, по каждому магазину"""
    bad = db.execute("""
        with raw as (select distinct on (shop_id, record_key) shop_id, (payload->'total_amount'->>'amount')::numeric t
                       from raw.api_response where source = 'ozon.accrual' order by shop_id, record_key, response_id desc),
             r as (select shop_id, sum(t) t from raw group by 1),
             l as (select shop_id, sum(amount) a from core.fin_line join ref.shop using (shop_id)
                    where marketplace_code = 'ozon' group by 1)
        select r.shop_id, r.t, l.a from r join l using (shop_id) where abs(r.t - l.a) > 0.01""").fetchall()
    assert not bad


def test_sales_linked_to_order_items(db):
    """строки продаж с апреля связаны с позициями заказов почти все (раньше — заказы WB до 24.05 не хранятся)"""
    for shop, lines, linked in db.execute("""
            select shop, count(*), count(order_item_id) from mart.v_fin_line l
             where article in ('Продажи', 'Возвраты') and op_date >= '2026-07-01' and marketplace_code <> 'ym'
             group by 1""").fetchall():
        assert linked >= lines * 0.97, f'{shop}: связано {linked} из {lines}'


def test_sale_qty_sign(db):
    assert one(db, """select count(*) from mart.v_fin_line where article in ('Продажи', 'Возвраты') and qty is not null
                        and sign(qty) <> sign(amount)""") == 0
