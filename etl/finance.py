"""Разбор финансовых записей raw.api_response в денежные строки core.fin_line (без обращений к базе).

Каждый parse_* возвращает список строк — словарей: line_key, op_date, type_code, amount, qty, posting_number,
ext_sku, scheme, doc_id, link_by. Знак суммы: плюс — продавцу, минус — удержание.
Статью ПнЛ даёт ref.fin_type по (площадка, type_code) — здесь только тип операции.
"""
import hashlib
from datetime import date, datetime


def n(x):
    if x is None or x == '':
        return 0.0
    if isinstance(x, dict):
        x = x.get('amount')
    return round(float(str(x).replace(',', '.').replace('\xa0', '').replace(' ', '')), 2)


def line(key, d, code, amount, **kw):
    return dict(line_key=key, op_date=d, type_code=code, amount=round(amount, 2), qty=kw.get('qty'),
                posting_number=kw.get('posting'), ext_sku=kw.get('sku'), scheme=kw.get('scheme'),
                doc_id=kw.get('doc'))


# --- Ozon: /v1/finance/accrual/by-day

def parse_ozon(a):
    """одно начисление -> строки. POSTING: по товарам — продажа/возврат (sale_amount), комиссия, услуги доставки
    по type_id; ITEM: услуги по товару (type_id); NON_ITEM: услуга вне товара. Сумма строк = total_amount"""
    d = date.fromisoformat(a['date'])
    aid, unit = a['accrual_id'], a.get('unit_number')
    out = []
    if a.get('posting'):
        scheme = (a['posting'].get('delivery_schema') or '').upper() or None
        for i, p in enumerate(a['posting'].get('products') or []):
            sku, q = str(p['sku']), int(p.get('quantity') or 0)
            kw = dict(posting=unit, sku=sku, scheme=scheme)
            cm = p.get('commission') or {}
            sale = n(cm.get('sale_amount'))
            if sale:
                out.append(line(f'{aid}|{i}|sale', d, 'sale' if sale > 0 else 'return', sale,
                                qty=q if sale > 0 else -q, **kw))
            if n(cm.get('commission')):
                out.append(line(f'{aid}|{i}|commission', d, '69', n(cm['commission']), **kw))
            for blk, v in p.items():
                if isinstance(v, dict) and 'total_accrued' in v:
                    rest = n(v['total_accrued'])
                    for s in v.get('services') or []:
                        out.append(line(f'{aid}|{i}|{blk}|{s["type_id"]}', d, str(s['type_id']), n(s['accrued']), **kw))
                        rest -= n(s['accrued'])
                    if abs(rest) > 0.005:  # итог блока без расшифровки по услугам
                        out.append(line(f'{aid}|{i}|{blk}|rest', d, f'{blk}:без расшифровки', rest, **kw))
    for i, f in enumerate((a.get('item_fees') or {}).get('fees') or []):
        for x in f['fees']:
            out.append(line(f'{aid}|item{i}|{x["type_id"]}', d, str(x['type_id']), n(x['accrued']),
                            posting=unit, sku=str(f['sku']) if f.get('sku') else None))
    if a.get('non_item_fee'):
        x = a['non_item_fee']
        out.append(line(f'{aid}|non', d, str(x['type_id']), n(x['accrued']), posting=unit))
    # как в балансе Ozon: минус по продаже вместе с услугами доставки в том же начислении — отмена продажи
    # (невыкуп после отгрузки, уменьшает продажи), без других услуг — возврат покупателем
    if any(x['type_code'] not in ('sale', 'return', '69') for x in out):
        for x in out:
            if x['type_code'] == 'return':
                x['type_code'] = 'sale_cancel'
    rest = n(a['total_amount']) - sum(x['amount'] for x in out)
    if abs(rest) > 0.005:  # container_fees и всё, что не разобрано, — одной строкой, чтобы итог дня сходился
        out.append(line(f'{aid}|rest', d, f'{a.get("accrued_category")}:прочее', rest, posting=unit))
    return out


# --- WB: детальный финотчёт (finance-api sales-reports/detailed)

def wb_deduction_kind(b):
    """вид удержания по тексту обоснования — как в прежней ПнЛ WB (wb/wb_pnl.py, dedkind)"""
    b = b or ''
    lo = b.lower()
    if 'WB Продвижение' in b or 'WB Медиа' in b or 'Оказание услуг по Договору' in b:
        return 'продвижение'
    if 'транзитных поставок' in b:
        return 'транзит'
    if 'программе лояльности' in b:
        return 'программа лояльности'
    if 'Джем' in b or 'одписк' in b:
        return 'подписка'
    if 'утилиз' in lo:
        return 'утилизация'
    if 'отзыв' in lo or 'Баллы' in b or 'бренд' in lo:
        return 'отзывы и баллы'
    return 'прочее'


SALE_OPS = ('Продажа', 'Возврат')
COST_FIELDS = [  # поле суммы -> подпись в коде типа; деньги уходят продавцу со знаком минус
    ('deliveryService', None), ('rebillLogisticCost', 'возмещение перевозки'), ('paidStorage', 'хранение'),
    ('paidAcceptance', 'приёмка'), ('penalty', 'штраф'), ('deduction', None), ('cashbackAmount', 'баллы'),
]


def parse_wb(x):
    """строка финотчёта -> денежные строки. Продажа/возврат: выручка по цене продавца, комиссия, эквайринг
    (выручка + комиссия + эквайринг = forPay). Прочие операции — по полям сумм"""
    rid, op, doc, b = x['rrdId'], x.get('sellerOperName') or '', x.get('docTypeName') or '', x.get('bonusTypeName') or ''
    d = date.fromisoformat(x['rrDate'][:10])
    kw = dict(posting=x.get('srid') or None, sku=str(x['nmId']) if x.get('nmId') else None,
              doc=str(x['reportId']) if x.get('reportId') else None)
    out = []
    if op == doc and op in SALE_OPS:
        s = 1 if op == 'Продажа' else -1
        q = int(x.get('quantity') or 0)
        seller = n(x.get('retailPriceWithDisc')) * q
        acq = n(x.get('acquiringFee'))
        fp = n(x.get('forPay'))
        out.append(line(f'{rid}|выручка', d, f'{op}|выручка', s * seller, qty=s * q, **kw))
        out.append(line(f'{rid}|комиссия', d, f'{op}|комиссия', s * (fp + acq - seller), **kw))
        if acq:
            out.append(line(f'{rid}|эквайринг', d, f'{op}|эквайринг', -s * acq, **kw))
    elif n(x.get('forPay')):
        out.append(line(f'{rid}|к перечислению', d, f'{op}|к перечислению', (-1 if doc == 'Возврат' else 1) * n(x['forPay']), **kw))
    for field, label in COST_FIELDS:
        v = n(x.get(field))
        if not v:
            continue
        if field == 'deliveryService':
            label = ('логистика' if op.startswith('Коррекция') else
                     'к клиенту' if 'К клиенту при продаже' in b else 'возврат и отмена')
        elif field == 'deduction':
            label = wb_deduction_kind(b)
        out.append(line(f'{rid}|{field}', d, f'{op}|{label}', -v, **kw))
    if op == 'Корректировка' and n(x.get('additionalPayment')):
        # в API с плюсом, но это удержание (итог недели отрицательный) — см. docs/decisions.md
        label = 'программа сотрудничества' if 'Программе сотрудничества' in b else 'прочее'
        out.append(line(f'{rid}|additionalPayment', d, f'Корректировка|{label}', -n(x['additionalPayment']), **kw))
    return out


# --- ЯМ: отчёт «Взаиморасчёты» и комиссии в заказах

NETTING_KEY = ('TRANSACTION_DATE', 'ORDER_ID', 'SHOP_SKU', 'COUNT', 'TRANSACTION_SUM', 'TRANSACTION_TYPE',
               'TRANSACTION_SOURCE', 'CLAIM_NUMBER', 'BONUS_ACCOUNT_YEAR_MONTH', 'OFFER_OR_SERVICE_NAME')


def ym_clean(r):
    """часть файлов ЯМ пересохранена через pandas: «62450842816.0», «1.0», «4939.0» — приводим к виду отчёта ЯМ"""
    return {k: (v[:-2] if isinstance(v, str) and v.endswith('.0') and v[:-2].lstrip('-').isdigit() else v)
            for k, v in r.items()}


def netting_key(r):
    """устойчивый ключ строки взаиморасчётов: без полей, которые ЯМ меняет со временем (статус выплаты, платёжка,
    модель FBS/FBY). У оплаты актов — номер акта"""
    r = ym_clean(r)
    if r.get('ACT_ID') and r.get('TRANSACTION_SOURCE') == 'Оплата услуг Маркета':
        return f"act:{r['ACT_ID']}:{r.get('TRANSACTION_SUM')}"
    return hashlib.sha256('|'.join(r.get(k) or '' for k in NETTING_KEY).encode()).hexdigest()[:24]


def ym_date(s):
    return datetime.strptime(s[:10], '%d.%m.%Y').date()


YM_PAY = ('Платёж покупателя', 'Баллы за скидку Маркета', 'Баллы за скидку Яндекс Плюс', 'Уступка задолженности покупателя')
YM_REFUND = ('Возврат платежа покупателя', 'Возврат баллов за скидку Маркета', 'Возврат баллов за скидку Яндекс Плюс')
YM_NOT_DELIVERED = ': заказ не доставлен'


def parse_ym_netting(r, key):
    """ЯМ берёт деньги с покупателя при заказе и возвращает при отмене. В ПнЛ деньги и баллы покупателя идут датой
    доставки заказа (как прежняя ПнЛ ЯМ), возврат после доставки — датой возврата. Пока заказ не доставлен
    (или отменён до доставки), его платёж и возврат платежа — тип «…: заказ не доставлен» (статья «Вне ПнЛ»):
    когда ЯМ проставит дату доставки, новая версия строки заменит эту"""
    r = ym_clean(r)
    amt = n(r.get('TRANSACTION_SUM'))
    if not amt:
        return []
    src = r.get('TRANSACTION_SOURCE') or r.get('TRANSACTION_TYPE') or '?'
    d = ym_date(r['TRANSACTION_DATE'])
    if src in YM_PAY + YM_REFUND:
        dlv = ym_date(r['ORDER_DELIVERY_DATE']) if r.get('ORDER_DELIVERY_DATE') else None
        if dlv is None:
            src += YM_NOT_DELIVERED
        elif src in YM_PAY or d < dlv:
            d = dlv
    q = int(n(r.get('COUNT'))) or None
    if src in ('Платёж покупателя', 'Возврат платежа покупателя') and q:
        q = q if amt > 0 else -q
    else:
        q = None
    return [line(key, d, src, amt, qty=q, posting=r.get('ORDER_ID') or None,
                 sku=r.get('SHOP_SKU') or None, scheme=r.get('MODEL') or None,
                 doc=r.get('ACT_ID') or r.get('BANK_ORDER_ID') or None)]


YM_FINAL = {'DELIVERED', 'PARTIALLY_DELIVERED', 'RETURNED', 'PARTIALLY_RETURNED', 'CANCELLED_BEFORE_PROCESSING',
            'CANCELLED_IN_PROCESSING', 'CANCELLED_IN_DELIVERY', 'LOST'}


def parse_ym_order(o, scheme):
    """услуги Маркета по заказу (commissions[].actual) — расшифровка того, что ЯМ удерживает актами.
    Дата — смена статуса на итоговый (доставлен, отменён, возвращён), пока заказ в пути — дата создания"""
    st = o.get('statusUpdateDate')
    d = date.fromisoformat(st[:10]) if st and o.get('status') in YM_FINAL else date.fromisoformat(o['creationDate'][:10])
    sku = (o.get('items') or [{}])[0].get('shopSku') if len(o.get('items') or []) == 1 else None
    return [line(f"order:{o['id']}:{c['type']}", d, f"услуга:{c['type']}", -n(c.get('actual')),
                 posting=str(o['id']), sku=sku, scheme=scheme)
            for c in o.get('commissions') or [] if n(c.get('actual'))]
