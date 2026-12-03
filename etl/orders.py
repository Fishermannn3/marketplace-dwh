"""Разбор записей заказов из raw.api_response в позиции (без обращений к базе) и поиск карточки по внешним ID.

Каждый parse_* возвращает список позиций — словарей с полями core.order_item (кроме служебных).
"""
from datetime import datetime, timedelta, timezone

MSK = timezone(timedelta(hours=3))


def ts(s, msk_naive=False):
    """строка времени API -> datetime с поясом. WB отдаёт время МСК без пояса"""
    if not s or s.startswith('0001-01-01') or s.startswith('1970-01-01'):
        return None
    if len(s) == 10:  # только дата (ЯМ creationDate) — начало дня по Москве
        return datetime.fromisoformat(s).replace(tzinfo=MSK)
    d = datetime.fromisoformat(s.replace('Z', '+00:00'))
    if d.tzinfo is None:
        d = d.replace(tzinfo=MSK if msk_naive else timezone.utc)
    return d


def num(x):
    if x is None or x == '':
        return None
    if isinstance(x, dict):
        x = x.get('amount')
    return round(float(x), 2)


def parse_ozon(p, scheme):
    fin = {str(f.get('product_id')): f for f in (p.get('financial_data') or {}).get('products') or []}
    an = p.get('analytics_data') or {}
    canc = p.get('cancellation') or {}
    at = ts(p.get('in_process_at')) or ts(p.get('created_at'))
    seen = {}
    out = []
    for i in p.get('products') or []:
        sku = str(i['sku'])
        k = seen[sku] = seen.get(sku, 0) + 1
        f = fin.get(sku, {})
        out.append(dict(
            scheme=scheme.upper(), order_number=p.get('order_number') or p['posting_number'],
            posting_number=p['posting_number'], item_key=sku if k == 1 else f'{sku}#{k}',
            ext_sku=sku, ext_offer_id=i.get('offer_id'), name=i.get('name'),
            ordered_at=at, qty=int(i.get('quantity') or 0),
            price=num(i.get('price')), buyer_price=num(f.get('customer_price')),
            price_before_disc=num(f.get('old_price')),
            status_code=p['status'], status_at=None,
            cancel_reason=canc.get('cancel_reason') or None,
            cancelled_after_ship=bool(canc.get('cancelled_after_ship')),
            delivered_at=None, returned_at=None,
            warehouse=an.get('warehouse') or (p.get('delivery_method') or {}).get('warehouse'),
            region=an.get('region') or an.get('city') or None))
    return out


def parse_ym(o, scheme):
    out, seen = [], {}
    st_at = ts(o.get('statusUpdateDate'))
    status = o['status']
    for i in o.get('items') or []:
        offer = i.get('shopSku') or str(i.get('marketSku'))
        k = seen[offer] = seen.get(offer, 0) + 1
        pr = {x['type']: x for x in i.get('prices') or []}
        out.append(dict(
            scheme=scheme, order_number=str(o['id']), posting_number=str(o['id']),
            item_key=offer if k == 1 else f'{offer}#{k}',
            ext_sku=str(i['marketSku']) if i.get('marketSku') else None, ext_offer_id=i.get('shopSku'),
            name=i.get('offerName'), ordered_at=ts(o['creationDate']), qty=int(i.get('count') or 0),
            price=num((pr.get('MARKETPLACE') or {}).get('costPerItem')),
            buyer_price=num((pr.get('BUYER') or {}).get('costPerItem')), price_before_disc=None,
            status_code=status, status_at=st_at, cancel_reason=o.get('substatus'),
            cancelled_after_ship=status == 'CANCELLED_IN_DELIVERY',
            delivered_at=st_at if status in ('DELIVERED', 'PARTIALLY_DELIVERED') else None,
            returned_at=st_at if status in ('RETURNED', 'PARTIALLY_RETURNED') else None,
            warehouse=(i.get('warehouse') or {}).get('name'),
            region=(o.get('deliveryRegion') or {}).get('name')))
    return out


def wb_scheme(x):
    return 'FBS' if x.get('warehouseType') == 'Склад продавца' else 'FBO'


def parse_wb_order(x):
    cancelled = bool(x.get('isCancel'))
    return [dict(
        scheme=wb_scheme(x), order_number=x.get('gNumber') or x['srid'], posting_number=x['srid'], item_key='1',
        ext_sku=str(x['nmId']), ext_offer_id=x.get('supplierArticle'), name=x.get('subject'),
        ordered_at=ts(x['date'], msk_naive=True), qty=1,
        price=num(x.get('priceWithDisc')), buyer_price=num(x.get('finishedPrice')),
        price_before_disc=num(x.get('totalPrice')),
        status_code='cancelled' if cancelled else 'ordered',
        status_at=ts(x.get('cancelDate'), True) if cancelled else ts(x.get('lastChangeDate'), True),
        cancel_reason=None, cancelled_after_ship=False, delivered_at=None, returned_at=None,
        warehouse=x.get('warehouseName'), region=x.get('regionName'))]


def parse_wb_sale(x):
    sid = x['saleID']
    kind = 'возврат' if sid.startswith('R') else 'выкуп'
    sign = -1 if kind == 'возврат' else 1
    at = ts(x['date'], msk_naive=True)

    def sgn(v):
        v = num(v)
        return None if v is None else round(sign * abs(v), 2)
    return dict(event_key=sid, event_type=kind, posting_number=x['srid'], ext_sku=str(x['nmId']),
                ext_offer_id=x.get('supplierArticle'), event_at=at, event_date=at.astimezone(MSK).date(),
                qty=sign, price=sgn(x.get('priceWithDisc')), buyer_price=sgn(x.get('finishedPrice')),
                for_pay=sgn(x.get('forPay')), warehouse=x.get('warehouseName'), region=x.get('regionName'))


# --- поиск карточки по внешним ID на дату заказа

ORDER_KEYS = {  # какие ID позиции проверять, по порядку
    'ozon': [('ozon_sku', 'ext_sku'), ('ozon_offer_id', 'ext_offer_id')],
    'wb': [('wb_nm_id', 'ext_sku'), ('wb_vendor_code', 'ext_offer_id')],
    'ym': [('ym_market_sku', 'ext_sku'), ('ym_offer_id', 'ext_offer_id')],
}
FAR = datetime(9999, 1, 1, tzinfo=timezone.utc)


class CardIndex:
    """все внешние ID карточек: (магазин, тип, значение) -> [(с, по, card_id)]"""

    def __init__(self, conn):
        self.ix = {}
        for shop_id, id_type, value, vf, vt, card_id in conn.execute(
                "select shop_id, id_type, value, valid_from, valid_to, card_id from core.card_identifier"
                " order by valid_from"):
            self.ix.setdefault((shop_id, id_type, value), []).append((vf, vt or FAR, card_id))

    def at(self, shop_id, id_type, value, when):
        """карточка с этим ID на дату. До первого снимка каталога (27.10) — та, что была первой.
        Если на дату ID у нескольких карточек (marketSku ЯМ) — None: неоднозначно"""
        periods = self.ix.get((shop_id, id_type, value))
        if not periods:
            return None
        live = {c for vf, vt, c in periods if vf <= when < vt}
        if not live:
            if when < periods[0][0]:
                first = periods[0][0]
                live = {c for vf, vt, c in periods if vf == first}
            else:  # после закрытия — последняя по времени
                last = max(vt for _, vt, _ in periods if vt <= when)
                live = {c for vf, vt, c in periods if vt == last}
        return live.pop() if len(live) == 1 else None

    def find(self, shop_id, mp, item):
        when = item.get('ordered_at') or item.get('event_at')
        for id_type, field in ORDER_KEYS[mp]:
            v = item.get(field)
            if v and (c := self.at(shop_id, id_type, str(v), when)):
                return c
        return None
